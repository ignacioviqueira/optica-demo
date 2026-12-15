from collections import Counter
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core import signing
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, redirect, render

from apps.cuentas.decorators import rol_requerido

from .forms import ProductoForm
from .models import ActualizacionPrecioMasiva, DetalleActualizacionPrecio, Producto
from .precios import calcular_nuevo_precio, porcentaje_de_cambio

# Columnas ordenables del listado (HU-02) → campo real de la DB.
ORDEN_CAMPOS = {"nombre": "nombre", "marca": "marca", "precio": "precio", "stock": "stock_actual"}

_PAGINA_SIZE = 20


def _filtrar_productos(productos, q, marca, forma, material, estado):
    """
    Aplica búsqueda + filtros combinables sobre un queryset de Producto. Lo usan
    tanto `lista` como `actualizar_precios` — mismo vocabulario de filtros en
    las dos pantallas (la óptica solo vende armazones, por eso no hay categoría).
    """
    if q:
        productos = productos.filter(Q(nombre__icontains=q) | Q(marca__icontains=q))
    if marca:
        productos = productos.filter(marca=marca)
    if forma:
        productos = productos.filter(forma=forma)
    if material:
        productos = productos.filter(material=material)
    if estado == "critico":
        productos = productos.filter(activo=True, stock_actual__lte=F("stock_minimo"))
    elif estado == "agotado":
        productos = productos.filter(activo=True, stock_actual=0)
    elif estado == "activos":
        productos = productos.filter(activo=True)
    elif estado == "baja":
        productos = productos.filter(activo=False)
    return productos


def _opciones_filtro():
    """Marcas/formas/materiales que existen hoy en la base, para poblar los selects."""
    marcas = Producto.objects.order_by("marca").values_list("marca", flat=True).distinct()
    formas = [
        f for f in Producto.objects.order_by("forma").values_list("forma", flat=True).distinct() if f
    ]
    materiales = [
        m
        for m in Producto.objects.order_by("material").values_list("material", flat=True).distinct()
        if m
    ]
    return marcas, formas, materiales


def _parse_ids(raw: str) -> set[int]:
    """IDs separados por coma → set de enteros, ignorando basura silenciosamente."""
    ids = set()
    for parte in raw.split(","):
        parte = parte.strip()
        if parte.isdigit():
            ids.add(int(parte))
    return ids


def _resumen_seleccion(productos) -> str:
    """
    "Selección manual: 8 armazones — Ray-Ban (8)" si todos son de una marca,
    o "Selección manual: 12 armazones — 3 marcas" si hay varias.
    """
    total = len(productos)
    sufijo = "armazón" if total == 1 else "armazones"
    marcas = Counter(p.marca for p in productos)
    if len(marcas) == 1:
        marca, cantidad = next(iter(marcas.items()))
        return f"Selección manual: {total} {sufijo} — {marca} ({cantidad})"
    return f"Selección manual: {total} {sufijo} — {len(marcas)} marcas"


@rol_requerido("gerencia")
def lista(request):
    """
    Listado de inventario con buscador + filtros combinables, orden por columna
    y paginación (HU-02): la óptica pidió específicamente poder encontrar
    productos rápido para no perder tiempo cargando/actualizando precios. El
    contador de stock crítico del encabezado siempre se calcula sobre TODO el
    inventario, no sobre lo filtrado/paginado.
    """
    todos = Producto.objects.prefetch_related("imagenes")
    criticos = sum(1 for p in todos if p.activo and p.stock_critico)

    q = request.GET.get("q", "").strip()
    marca = request.GET.get("marca", "").strip()
    forma = request.GET.get("forma", "").strip()
    material = request.GET.get("material", "").strip()
    estado = request.GET.get("estado", "").strip()
    orden = request.GET.get("orden", "").strip()

    productos_qs = _filtrar_productos(todos, q, marca, forma, material, estado)

    campo_orden = orden.lstrip("-")
    if campo_orden in ORDEN_CAMPOS:
        campo_db = ORDEN_CAMPOS[campo_orden]
        if orden.startswith("-"):
            campo_db = f"-{campo_db}"
        productos_qs = productos_qs.order_by(campo_db, "nombre")
    else:
        productos_qs = productos_qs.order_by("activo", "marca", "nombre")

    total_encontrados = productos_qs.count()

    paginator = Paginator(productos_qs, _PAGINA_SIZE)
    pagina = paginator.get_page(request.GET.get("page"))

    # Querystring sin "orden"/"page" — para que los links de columna y de
    # paginación conserven los filtros activos sin acumular valores viejos.
    qs_base = request.GET.copy()
    qs_base.pop("orden", None)
    qs_base.pop("page", None)

    orden_links = {}
    for campo in ORDEN_CAMPOS:
        qs_campo = qs_base.copy()
        qs_campo["orden"] = f"-{campo}" if orden == campo else campo
        orden_links[campo] = f"?{qs_campo.urlencode()}"

    qs_paginacion = qs_base.copy()
    if orden:
        qs_paginacion["orden"] = orden

    marcas, formas, materiales = _opciones_filtro()

    return render(
        request,
        "inventario/lista.html",
        {
            "productos": pagina,
            "criticos": criticos,
            "marcas": marcas,
            "formas": formas,
            "materiales": materiales,
            "q": q,
            "marca_sel": marca,
            "forma_sel": forma,
            "material_sel": material,
            "estado_sel": estado,
            "orden": orden,
            "orden_links": orden_links,
            "qs_paginacion": qs_paginacion.urlencode(),
            "total_encontrados": total_encontrados,
            "hay_filtros": bool(q or marca or forma or material or estado),
        },
    )


@rol_requerido("gerencia")
@transaction.atomic
def nuevo(request):
    form = ProductoForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Producto creado correctamente.")
        return redirect("inventario:lista")
    return render(request, "inventario/form.html", {"form": form, "titulo": "Nuevo producto"})


def _registrar_cambio_de_precio(usuario, producto, precio_anterior):
    """Deja en el historial el cambio de precio hecho al editar (si lo hubo)."""
    precio_nuevo = producto.precio
    if precio_nuevo == precio_anterior:
        return
    aumento = precio_nuevo > precio_anterior
    historial = ActualizacionPrecioMasiva.objects.create(
        usuario=usuario,
        origen=ActualizacionPrecioMasiva.Origen.INDIVIDUAL,
        alcance_descripcion=f"Edición individual: {producto.marca} {producto.nombre}"[:255],
        tipo_ajuste="aumento" if aumento else "descuento",
        porcentaje=porcentaje_de_cambio(precio_anterior, precio_nuevo),
        cantidad_productos=1,
    )
    DetalleActualizacionPrecio.objects.create(
        actualizacion=historial,
        producto=producto,
        producto_nombre=producto.nombre,
        producto_marca=producto.marca,
        precio_anterior=precio_anterior,
        precio_nuevo=precio_nuevo,
    )


@rol_requerido("gerencia")
@transaction.atomic
def editar(request, pk):
    productos = Producto.objects.all()
    if request.method == "POST":
        # La fila queda bloqueada hasta guardar: ninguna venta se cuela en el medio.
        productos = productos.select_for_update()
    producto = get_object_or_404(productos, pk=pk)
    precio_anterior = producto.precio  # antes de que el formulario modifique la instancia
    form = ProductoForm(request.POST or None, request.FILES or None, instance=producto)
    if request.method == "POST" and form.is_valid():
        form.save()
        _registrar_cambio_de_precio(request.user, producto, precio_anterior)
        messages.success(request, f"«{producto}» actualizado correctamente.")
        return redirect("inventario:lista")
    return render(
        request,
        "inventario/form.html",
        {"form": form, "titulo": f"Editar — {producto}", "producto": producto},
    )


@rol_requerido("gerencia")
def toggle_activo(request, pk):
    """Baja lógica / reactivación: POST only."""
    if request.method != "POST":
        return redirect("inventario:lista")
    producto = get_object_or_404(Producto, pk=pk)
    producto.activo = not producto.activo
    producto.save(update_fields=["activo"])
    accion = "activado" if producto.activo else "dado de baja"
    messages.success(request, f"«{producto}» {accion} correctamente.")
    return redirect("inventario:lista")


_SAL_TOKEN = "inventario.vista-previa-precios"


def _estado_vista_previa(productos, tipo_ajuste, porcentaje) -> dict:
    """
    Todo lo que una vista previa da por cierto. Se firma y viaja en el formulario de
    confirmación; si algo cambió (incluida cualquier actualización masiva posterior,
    por ejemplo la que ya hizo esa misma vista previa) deja de coincidir.
    """
    ultima = ActualizacionPrecioMasiva.objects.order_by("-pk").values_list("pk", flat=True).first()
    return {
        "precios": {str(p.pk): f"{p.precio:.2f}" for p in productos},
        "ajuste": [tipo_ajuste, f"{porcentaje:f}"],
        "ultima": ultima or 0,
    }


def _leer_token(token: str):
    try:
        return signing.loads(token, salt=_SAL_TOKEN)
    except signing.BadSignature:
        return None


@rol_requerido("gerencia")
@transaction.atomic
def actualizar_precios(request):
    """
    Actualización masiva de precios (HU-02), con selección manual de armazones.

    No hay más "alcance" por marca/categoría/filtro: Gerencia filtra el listado
    (los mismos filtros que `lista`, menos categoría) y tilda uno por uno —o
    "Seleccionar todos los visibles"— los armazones a actualizar. La selección
    viaja en el parámetro `sel` (IDs separados por coma), que un pequeño script
    en el template mantiene sincronizado en el cliente a medida que se tildan
    casillas o se cambian los filtros; así sobrevive a cambios de filtro sin
    usar localStorage. Paso 1 (vista previa) no toca la base; paso 2
    (confirmar) aplica todo en una transacción atómica y deja el detalle
    completo (qué productos, precio anterior → nuevo) en el historial. Cada
    vista previa se puede confirmar una sola vez.
    """
    origen = request.POST if request.method == "POST" else request.GET

    q = origen.get("q", "").strip()
    marca = origen.get("marca", "").strip()
    forma = origen.get("forma", "").strip()
    material = origen.get("material", "").strip()
    estado = origen.get("estado", "").strip()
    seleccionados_ids = _parse_ids(origen.get("sel", ""))

    tipo_ajuste = origen.get("tipo_ajuste", "").strip()
    porcentaje_raw = origen.get("porcentaje", "").strip()

    productos_qs = _filtrar_productos(
        Producto.objects.prefetch_related("imagenes"), q, marca, forma, material, estado
    ).order_by("marca", "nombre")

    marcas, formas, materiales = _opciones_filtro()

    contexto = {
        "productos": productos_qs,
        "marcas": marcas,
        "formas": formas,
        "materiales": materiales,
        "q": q,
        "marca_sel": marca,
        "forma_sel": forma,
        "material_sel": material,
        "estado_sel": estado,
        "seleccionados": seleccionados_ids,
        "total_seleccionados": len(seleccionados_ids),
        "sel_qs": ",".join(str(i) for i in sorted(seleccionados_ids)),
        "tipo_ajuste": tipo_ajuste,
        "porcentaje_raw": porcentaje_raw,
        "historial": ActualizacionPrecioMasiva.objects.select_related("usuario")[:5],
    }

    paso = origen.get("paso", "").strip()
    if request.method != "POST" or paso not in ("previsualizar", "confirmar"):
        return render(request, "inventario/actualizar_precios.html", contexto)

    # ── Validaciones ─────────────────────────────────────────────────────────
    errores = []

    if not seleccionados_ids:
        errores.append("Seleccioná al menos un armazón.")

    if tipo_ajuste not in ("aumento", "descuento"):
        errores.append("Elegí aumento o descuento.")

    porcentaje = None
    try:
        porcentaje = Decimal(porcentaje_raw.replace(",", "."))
    except (InvalidOperation, ValueError):
        errores.append("Ingresá un porcentaje válido.")
    else:
        # is_finite primero: comparar "NaN" lanza InvalidOperation (error 500).
        if not (porcentaje.is_finite() and Decimal("0.01") <= porcentaje <= Decimal("100")):
            errores.append("El porcentaje debe estar entre 0,01 y 100.")


    if errores:
        contexto["errores"] = errores
        return render(request, "inventario/actualizar_precios.html", contexto)

    seleccion = Producto.objects.filter(pk__in=seleccionados_ids)
    if paso == "confirmar":
        # Bloqueo en orden de pk (como el checkout) antes de leer: un doble clic espera
        # al primero y después ve los precios ya cambiados.
        list(seleccion.select_for_update().order_by("pk"))
    productos_seleccionados = list(
        seleccion.prefetch_related("imagenes").order_by("marca", "nombre")
    )
    ids_encontrados = {p.pk for p in productos_seleccionados}
    ids_faltantes = seleccionados_ids - ids_encontrados
    if ids_faltantes:
        contexto["errores"] = [
            f"{len(ids_faltantes)} de los productos seleccionados ya no existen — "
            f"volvé a revisar la selección."
        ]
        return render(request, "inventario/actualizar_precios.html", contexto)

    # ── Vista previa: calcular, sin guardar nada todavía ────────────────────
    filas = []
    precios_invalidos = 0
    ejemplo_invalido = None
    for p in productos_seleccionados:
        nuevo_precio = calcular_nuevo_precio(p.precio, tipo_ajuste, porcentaje)
        filas.append(
            {
                "producto": p,
                "precio_actual": p.precio,
                "precio_nuevo": nuevo_precio,
                "diferencia": nuevo_precio - p.precio,
            }
        )
        if nuevo_precio <= 0:
            precios_invalidos += 1
            ejemplo_invalido = ejemplo_invalido or p

    if precios_invalidos:
        contexto["errores"] = [
            f"Con este ajuste, {precios_invalidos} producto(s) quedarían en $0 o menos "
            f"(por ejemplo «{ejemplo_invalido}»). Reducí el porcentaje."
        ]
        return render(request, "inventario/actualizar_precios.html", contexto)

    alcance_desc = _resumen_seleccion(productos_seleccionados)
    contexto.update({"filas": filas, "alcance_desc": alcance_desc, "total_afectados": len(filas)})

    estado_actual = _estado_vista_previa(productos_seleccionados, tipo_ajuste, porcentaje)

    if paso == "confirmar":
        if _leer_token(request.POST.get("token", "")) != estado_actual:
            messages.error(
                request,
                "No se modificó ningún precio: esa vista previa ya se confirmó o los "
                "precios cambiaron desde que se generó. Revisá el historial y, si "
                "corresponde, generá una vista previa nueva.",
            )
            return redirect("inventario:actualizar_precios")
        with transaction.atomic():
            for fila in filas:
                fila["producto"].precio = fila["precio_nuevo"]
            Producto.objects.bulk_update([f["producto"] for f in filas], ["precio"])
            historial = ActualizacionPrecioMasiva.objects.create(
                usuario=request.user,
                alcance_descripcion=alcance_desc,
                tipo_ajuste=tipo_ajuste,
                porcentaje=porcentaje,
                cantidad_productos=len(filas),
            )
            DetalleActualizacionPrecio.objects.bulk_create(
                [
                    DetalleActualizacionPrecio(
                        actualizacion=historial,
                        producto=fila["producto"],
                        producto_nombre=fila["producto"].nombre,
                        producto_marca=fila["producto"].marca,
                        precio_anterior=fila["precio_actual"],
                        precio_nuevo=fila["precio_nuevo"],
                    )
                    for fila in filas
                ]
            )
        n = len(filas)
        messages.success(request, "Se actualizó 1 precio." if n == 1 else f"Se actualizaron {n} precios.")
        return redirect("inventario:lista")

    contexto["vista_previa"] = True
    contexto["token"] = signing.dumps(estado_actual, salt=_SAL_TOKEN)
    return render(request, "inventario/actualizar_precios.html", contexto)


@rol_requerido("gerencia")
def historial_detalle(request, pk):
    """Detalle de una actualización masiva: qué armazones cambiaron y a qué precio."""
    actualizacion = get_object_or_404(
        ActualizacionPrecioMasiva.objects.select_related("usuario"), pk=pk
    )
    return render(
        request,
        "inventario/historial_detalle.html",
        {"actualizacion": actualizacion, "detalles": actualizacion.detalles.all()},
    )
