"""
Vistas del módulo de pedidos: carrito, checkout, comprobante, historial y panel operativo.

HU-08 Carrito y checkout   → carrito(), checkout()
HU-09 Pasarela de pago     → checkout() (simulada: no hay cobro real)
HU-10 Auditoría de pedidos → operativo(), pedido_detalle(), ValidarPedidoView,
                              RechazarPedidoView, MarcarListoView, MarcarEntregadoView
HU-11 Orden de trabajo PDF → orden_trabajo_pdf()
HU-15 Historial de compras → historial()
"""

import datetime
import json
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib import messages
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.cuentas.decorators import login_requerido, rol_requerido
from apps.cuentas.forms import AltaClienteLocalForm
from apps.integracion.webhooks import (
    notificar_pedido_listo,
    notificar_pedido_validado,
)
from apps.inventario.models import Producto
from apps.inventario.templatetags.inventario_extras import precio_ar

from .models import Pedido, Receta, sena_porcentaje
from .pdf_utils import generar_orden_trabajo
from .servicios import PreciosCambiaron, crear_pedido, marcar_sena_pagada

User = get_user_model()

# Tipos que se pueden elegir: "descanso" queda solo para el historial
_TIPOS_OFRECIDOS = [
    t for t in Pedido.TipoLente.values if t != Pedido.TipoLente.DESCANSO
]

# Límite de tamaño del archivo de receta adjunto (5 MB)
_RECETA_MAX_BYTES = 5 * 1024 * 1024

_CAMPOS_RECETA = (
    "esfera_od", "cilindro_od", "eje_od", "esfera_oi", "cilindro_oi", "eje_oi",
    "dnp", "fecha_emision",
)


def _leer_graduacion(post):
    """
    Lee y valida la graduación del formulario (checkout o carga de Ventas).
    Devuelve (datos, error): datos es None si no se completó ningún campo.
    Regla "todo o nada": con un solo campo cargado hay que completar los 8
    (OD×3 + OI×3 + DNP + fecha), así no quedan recetas parciales que no se pueden fabricar.
    """
    rx_raw = {campo: post.get(campo, "").strip() for campo in _CAMPOS_RECETA}
    rx_filled = [v for v in rx_raw.values() if v]
    if not rx_filled:
        return None, None
    if len(rx_filled) < len(rx_raw):
        return None, "Completá todos los campos de ambos ojos (OD y OI) o dejálos todos en blanco."
    try:
        eje_od = int(rx_raw["eje_od"])
        if not (0 <= eje_od <= 180):
            raise ValueError("El eje OD debe estar entre 0 y 180.")
        eje_oi = int(rx_raw["eje_oi"])
        if not (0 <= eje_oi <= 180):
            raise ValueError("El eje OI debe estar entre 0 y 180.")
        return {
            "esfera_od": Decimal(rx_raw["esfera_od"]),
            "cilindro_od": Decimal(rx_raw["cilindro_od"]),
            "eje_od": eje_od,
            "esfera_oi": Decimal(rx_raw["esfera_oi"]),
            "cilindro_oi": Decimal(rx_raw["cilindro_oi"]),
            "eje_oi": eje_oi,
            "dnp": Decimal(rx_raw["dnp"]),
            "fecha_emision": datetime.date.fromisoformat(rx_raw["fecha_emision"]),
        }, None
    except (ValueError, InvalidOperation) as exc:
        return None, f"Datos de receta inválidos: {exc}"


def _error_imagen_receta(archivo):
    """Mensaje de error si el archivo de receta no es válido; None si está bien."""
    ext = archivo.name.rsplit(".", 1)[-1].lower() if "." in archivo.name else ""
    if ext not in {"jpg", "jpeg", "png", "pdf"} or archivo.content_type not in {
        "image/jpeg",
        "image/png",
        "application/pdf",
    }:
        return "La receta debe ser un archivo JPG, PNG o PDF."
    if archivo.size > _RECETA_MAX_BYTES:
        return "El archivo de receta no puede superar los 5 MB."
    return None


# ── Vistas HTML ────────────────────────────────────────────────────────────────


@login_requerido
def carrito(request):
    return render(
        request, "pedidos/carrito.html", {"recompra": request.session.pop("recompra", [])}
    )


@login_requerido
def checkout(request):
    """
    GET  /pedidos/checkout/  → formulario de checkout con carrito embebido en JSON.
    POST /pedidos/checkout/  → crea el pedido, descuenta stock y redirige al comprobante.

    El flujo POST hace todo dentro de una transacción atómica: si algo falla
    (producto sin stock, precio inválido) se hace rollback y se muestra el error.
    Las notificaciones de stock crítico van FUERA de la transacción para no
    bloquear el commit del pedido si n8n no responde (HU-08, HU-09).
    """
    if request.user.rol != "cliente":
        messages.error(request, "Solo los clientes pueden realizar pedidos.")
        return redirect("catalogo:index")

    if request.method == "POST":
        carrito_json = request.POST.get("carrito_json", "[]")
        try:
            items = json.loads(carrito_json)
        except (json.JSONDecodeError, ValueError):
            messages.error(request, "Error al procesar el carrito.")
            return redirect("pedidos:checkout")

        if not items:
            messages.error(request, "El carrito está vacío.")
            return redirect("pedidos:checkout")

        # ── Tipo de lente: obligatorio para cada armazón ──────────────────
        try:
            tipos = {
                str(item["id"]): request.POST.get(f"tipo_lente_{item['id']}", "")
                for item in items
            }
        except (KeyError, TypeError):
            messages.error(request, "Error al procesar el carrito.")
            return redirect("pedidos:checkout")
        if not set(tipos.values()) <= set(_TIPOS_OFRECIDOS):
            messages.error(request, "Elegí el tipo de lente de cada armazón para continuar.")
            return redirect("pedidos:checkout")

        # ── Receta: una por pedido, si algún armazón la lleva ─────────────
        con_receta = Pedido.TipoLente.CON_RECETA.value in tipos.values()
        receta_data = None
        has_imagen = "receta_imagen" in request.FILES

        if con_receta:
            # Consentimiento obligatorio: la receta es un dato de salud sensible
            # (esfera, cilindro, eje, DNP) y puede incluir una foto de la receta física.
            if request.POST.get("consentimiento_receta") != "on":
                messages.error(
                    request,
                    "Para continuar con receta, tenés que autorizar el uso de tu receta.",
                )
                return redirect("pedidos:checkout")

            # La graduación y la imagen son opcionales: el cliente puede llevar la
            # receta en papel al local y Ventas la carga después.
            receta_data, error = _leer_graduacion(request.POST)
            if error:
                messages.error(request, error)
                return redirect("pedidos:checkout")

            if has_imagen:
                error = _error_imagen_receta(request.FILES["receta_imagen"])
                if error:
                    messages.error(request, error)
                    return redirect("pedidos:checkout")

        try:
            pedido = crear_pedido(
                usuario=request.user,
                items=items,
                tipos=tipos,
                con_receta=con_receta,
                receta_data=receta_data,
                receta_imagen=request.FILES["receta_imagen"] if has_imagen else None,
            )
        except PreciosCambiaron as exc:
            cambios_de_precio = exc.cambios
            for nombre, antes, ahora in cambios_de_precio.values():
                # Con centavos de por medio, redondear podría mostrar "de $X a $X".
                formato = precio_ar
                if precio_ar(antes) == precio_ar(ahora):
                    formato = "{:.2f}".format
                messages.warning(
                    request,
                    f"El precio de {nombre} cambió de ${formato(antes)} a ${formato(ahora)}.",
                )
            messages.warning(
                request, "El pedido todavía no se creó: revisá el total y confirmá de nuevo."
            )
            # La pantalla actualiza con esto los precios guardados en el carrito.
            request.session["precios_actualizados"] = {
                str(pk): str(ahora) for pk, (_, _, ahora) in cambios_de_precio.items()
            }
            return redirect("pedidos:checkout")
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect("pedidos:checkout")
        except Exception:
            messages.error(request, "No se pudo procesar el pedido. Intentá de nuevo.")
            return redirect("pedidos:checkout")

        request.session["vaciar_carrito"] = pedido.pk
        return redirect("pedidos:comprobante", pedido_id=pedido.pk)

    return render(
        request,
        "pedidos/checkout.html",
        {
            "retencion_meses": settings.RECETAS_RETENCION_MESES,
            "sena_porcentaje": sena_porcentaje(),
            "tipos_lente": [(t, Pedido.TipoLente(t).label) for t in _TIPOS_OFRECIDOS],
            "precios_actualizados": request.session.pop("precios_actualizados", {}),
            # Nombre "Marca Modelo" por producto: el carrito del navegador puede no traer la marca
            "nombres_productos": {
                str(p.pk): p.nombre_completo for p in Producto.objects.filter(activo=True)
            },
        },
    )


@login_requerido
def comprobante(request, pedido_id):
    """
    Pantalla de confirmación post-compra (HU-08).
    Muestra el timeline del pedido en el primer paso (PENDIENTE_VALIDACION)
    y la información de seña si el tipo de lente lo requiere.
    """
    pedido = get_object_or_404(
        Pedido.objects.select_related("receta").prefetch_related("detalles__producto"),
        pk=pedido_id,
        usuario=request.user,
    )
    vaciar = request.session.get("vaciar_carrito") == pedido.pk
    if vaciar:
        del request.session["vaciar_carrito"]
    return render(
        request,
        "pedidos/comprobante.html",
        {
            "pedido": pedido,
            "vaciar_carrito": vaciar,
            "optica_direccion": settings.OPTICA_DIRECCION,
            "optica_horario": settings.OPTICA_HORARIO,
        },
    )


@rol_requerido("cliente")
@require_POST
def volver_a_comprar(request, pedido_id):
    """
    Pone en el carrito los armazones disponibles de un pedido propio (HU-15).

    El carrito vive en localStorage: la vista deja los ítems en la sesión y la
    pantalla del carrito los suma. El precio es el actual del catálogo.
    """
    pedido = get_object_or_404(Pedido, pk=pedido_id, usuario=request.user)
    cantidades = {}
    for detalle in pedido.detalles.select_related("producto"):
        cantidades.setdefault(detalle.producto, 0)
        cantidades[detalle.producto] += detalle.cantidad

    items, afuera = [], []
    for producto, cantidad in cantidades.items():
        if not producto.activo or producto.stock_actual < 1:
            afuera.append(str(producto))
            continue
        items.append(
            {
                "id": producto.pk,
                "nombre": producto.nombre,
                "precio": float(producto.precio),
                "cantidad": min(cantidad, producto.stock_actual),
                "stock": producto.stock_actual,
            }
        )
    if afuera:
        messages.warning(request, f"No están disponibles y quedaron afuera: {', '.join(afuera)}.")
    request.session["recompra"] = items
    return redirect("pedidos:carrito")


@rol_requerido("cliente", "gerencia")
def historial(request):
    """
    Historial de pedidos (HU-15).
    - Cliente: ve solo sus propios pedidos.
    - Gerencia: ve todos; puede filtrar por email con ?q=.
    Ventas no tiene acceso al historial (usa el panel operativo).
    """
    if request.user.rol == "gerencia":
        q = request.GET.get("q", "").strip()
        # Orden explícito: con annotate() Django no aplica el `ordering` del modelo
        pedidos = (
            Pedido.objects.select_related("usuario")
            .prefetch_related("detalles")
            .annotate(num_detalles=Count("detalles"))
            .order_by("-fecha", "-pk")
        )
        if q:
            pedidos = pedidos.filter(usuario__email__icontains=q)
        return render(request, "pedidos/historial.html", {"pedidos": pedidos, "q": q})

    pedidos = (
        Pedido.objects.filter(usuario=request.user)
        .prefetch_related("detalles")
        .annotate(num_detalles=Count("detalles"))
        .order_by("-fecha", "-pk")
    )
    return render(request, "pedidos/historial.html", {"pedidos": pedidos})


@rol_requerido("ventas", "gerencia")
def operativo(request):
    """
    Panel operativo de auditoría de pedidos (HU-10).
    Permite filtrar por estado (pestañas) y buscar por email de cliente.
    Los contadores de cada pestaña se calculan sobre todos los pedidos (sin filtro
    de período) para mostrar siempre el volumen real en cola de trabajo.
    """
    estado_filtro = request.GET.get("estado", "")
    q = request.GET.get("q", "").strip()
    solo_demorados = request.GET.get("demorados") == "1"
    demorados = Pedido.objects.filter(
        estado=Pedido.Estado.PENDIENTE_VALIDACION, fecha__lt=Pedido.limite_demora()
    )

    pedidos = Pedido.objects.select_related("usuario").prefetch_related("detalles__producto")
    if solo_demorados:
        estado_filtro = Pedido.Estado.PENDIENTE_VALIDACION.value
        pedidos = pedidos.filter(pk__in=demorados.values("pk"))
    if estado_filtro:
        pedidos = pedidos.filter(estado=estado_filtro)
    if q:
        pedidos = pedidos.filter(usuario__email__icontains=q)

    # Contadores por estado para las pestañas — 1 query GROUP BY en vez de 5 COUNT separados
    _counts = {
        row["estado"]: row["n"] for row in Pedido.objects.values("estado").annotate(n=Count("id"))
    }
    contadores = {e: _counts.get(e, 0) for e in Pedido.Estado}

    return render(
        request,
        "pedidos/operativo.html",
        {
            "pedidos": pedidos,
            "estado_filtro": estado_filtro,
            "q": q,
            "contadores": contadores,
            "estados": Pedido.Estado,
            "solo_demorados": solo_demorados,
            "cantidad_demorados": demorados.count(),
            "horas_demora": settings.PEDIDO_DEMORADO_HORAS,
        },
    )


def _ojos(valores=None):
    """Campos de graduación por ojo, con los valores ya ingresados (si los hay)."""
    valores = valores or {}
    return [
        {
            "ojo": ojo,
            "nombre": nombre,
            "esfera": valores.get(f"esfera_{ojo}", ""),
            "cilindro": valores.get(f"cilindro_{ojo}", ""),
            "eje": valores.get(f"eje_{ojo}", ""),
        }
        for ojo, nombre in (("od", "Ojo derecho (OD)"), ("oi", "Ojo izquierdo (OI)"))
    ]


def _buscar_clientes(q):
    """Clientes cuyo nombre, apellido o email contienen cada palabra buscada."""
    clientes = User.objects.filter(rol=User.Rol.CLIENTE)
    for palabra in q.split():
        clientes = clientes.filter(
            Q(first_name__icontains=palabra)
            | Q(last_name__icontains=palabra)
            | Q(email__icontains=palabra)
        )
    return clientes.order_by("last_name", "first_name", "email")[:20]


def _render_local(request, cliente=None, valores=None, form_alta=None, q=""):
    valores = valores or {}
    filas = [
        {
            "p": p,
            "cant": valores.get(f"cant_{p.pk}", ""),
            "tipo": valores.get(f"tipo_{p.pk}", ""),
        }
        for p in Producto.objects.filter(activo=True, stock_actual__gt=0).order_by("nombre")
    ]
    return render(
        request,
        "pedidos/pedido_local.html",
        {
            "q": q,
            "resultados": _buscar_clientes(q) if q else [],
            "cliente": cliente,
            "form_alta": form_alta or AltaClienteLocalForm(),
            "filas": filas,
            "tipos_lente": [(t, Pedido.TipoLente(t).label) for t in _TIPOS_OFRECIDOS],
            "ojos": _ojos(valores),
            "valores": valores,
        },
    )


def _cliente_por_pk(pk):
    return User.objects.filter(pk=pk, rol=User.Rol.CLIENTE).first() if str(pk).isdigit() else None


@rol_requerido("ventas", "gerencia")
def pedido_local(request):
    """
    Pedido cargado en el local por Ventas o Gerencia para un cliente que no compró por
    la web. Paso 1: elegir (o dar de alta) al cliente. Paso 2: armazones, cantidad y tipo
    de lente. Paso 3: receta (graduación opcional), consentimiento y seña. El pedido se
    crea con el mismo servicio que el checkout y queda pendiente de validación.
    """
    if request.method != "POST":
        cliente = _cliente_por_pk(request.GET.get("cliente", ""))
        return _render_local(request, cliente, q=request.GET.get("q", "").strip())

    if request.POST.get("accion") == "alta":
        form = AltaClienteLocalForm(request.POST)
        if not form.is_valid():
            return _render_local(request, form_alta=form)
        cliente = form.save()
        messages.success(request, f"Cliente {cliente.get_full_name()} dado de alta.")
        return redirect(f"{reverse('pedidos:pedido_local')}?cliente={cliente.pk}")

    cliente = _cliente_por_pk(request.POST.get("cliente", ""))
    if cliente is None:
        messages.error(request, "Elegí el cliente del pedido.")
        return redirect("pedidos:pedido_local")

    def con_error(mensaje):
        messages.error(request, mensaje)
        return _render_local(request, cliente, valores=request.POST)

    items, tipos = [], {}
    for p in Producto.objects.filter(activo=True, stock_actual__gt=0):
        crudo = request.POST.get(f"cant_{p.pk}", "").strip()
        if not crudo or crudo == "0":
            continue
        if not (crudo.isascii() and crudo.isdigit()):
            return con_error("La cantidad debe ser un número entero.")
        tipo = request.POST.get(f"tipo_{p.pk}", "")
        if tipo not in _TIPOS_OFRECIDOS:
            return con_error("Elegí el tipo de lente de cada armazón.")
        items.append({"id": p.pk, "cantidad": int(crudo)})
        tipos[str(p.pk)] = tipo
    if not items:
        return con_error("Elegí al menos un armazón.")

    con_receta = Pedido.TipoLente.CON_RECETA.value in tipos.values()
    receta_data, imagen = None, request.FILES.get("receta_imagen")
    if con_receta:
        if request.POST.get("consentimiento_receta") != "on":
            return con_error("Marcá que el cliente autorizó el uso de su receta.")
        receta_data, error = _leer_graduacion(request.POST)
        if not error and imagen is not None:
            error = _error_imagen_receta(imagen)
        if error:
            return con_error(error)

    try:
        pedido = crear_pedido(
            usuario=cliente,
            items=items,
            tipos=tipos,
            con_receta=con_receta,
            receta_data=receta_data,
            receta_imagen=imagen if con_receta else None,
            canal=Pedido.Canal.LOCAL,
            sena_pagada=request.POST.get("sena_pagada") == "on",
        )
    except ValueError as exc:
        return con_error(str(exc))
    except Exception:
        return con_error("No se pudo crear el pedido. Intentá de nuevo.")
    messages.success(request, f"Pedido #{pedido.pk:05d} creado para {cliente.get_full_name()}.")
    return redirect("pedidos:pedido_detalle", pedido_id=pedido.pk)


@rol_requerido("ventas", "gerencia")
def pedido_detalle(request, pedido_id):
    pedido = get_object_or_404(
        Pedido.objects.select_related("usuario", "receta").prefetch_related("detalles__producto"),
        pk=pedido_id,
    )
    return _render_detalle(request, pedido)


def _render_detalle(request, pedido, valores=None):
    """
    Detalle del pedido. `valores` son los datos del formulario de graduación que
    fallaron al validar: se vuelven a mostrar para no tener que cargarlos de nuevo.
    """
    valores = valores or {}
    return render(
        request,
        "pedidos/pedido_detalle.html",
        {"pedido": pedido, "ojos": _ojos(valores), "valores": valores},
    )


@rol_requerido("ventas", "gerencia")
@require_POST
def cargar_receta(request, pedido_id):
    """
    POST /pedidos/operativo/<id>/receta/
    Ventas (o Gerencia) carga la graduación de un pedido con receta pendiente: el
    cliente la trajo en papel al local. Mismos campos y validaciones que el checkout;
    la foto de la receta física es opcional.
    """
    destino = redirect("pedidos:pedido_detalle", pedido_id=pedido_id)
    with transaction.atomic():
        pedido = get_object_or_404(
            Pedido.objects.select_for_update().prefetch_related("detalles"), pk=pedido_id
        )
        if not pedido.receta_pendiente:
            messages.error(request, "Este pedido no tiene una receta pendiente de cargar.")
            return destino
        datos, error = _leer_graduacion(request.POST)
        if error is None and datos is None:
            error = "Completá la graduación de la receta."
        archivo = request.FILES.get("receta_imagen")
        if error is None and archivo is not None:
            error = _error_imagen_receta(archivo)
        if error:
            # Se vuelve a mostrar el detalle (no un redirect) para conservar lo cargado.
            # La foto no se puede reponer: el navegador no deja rellenar un archivo.
            messages.error(request, error)
            pedido = get_object_or_404(
                Pedido.objects.select_related("usuario", "receta").prefetch_related(
                    "detalles__producto"
                ),
                pk=pedido_id,
            )
            return _render_detalle(request, pedido, request.POST)
        # La receta queda a nombre del cliente, igual que la cargada en el checkout:
        # la retención la anonimiza por el pedido, sin distinguir quién la cargó.
        pedido.receta = Receta.objects.create(usuario=pedido.usuario, **datos)
        campos = ["receta"]
        if archivo is not None:
            # La imagen anterior es un dato de salud: no puede quedar huérfana en disco,
            # porque la purga solo borra la que está asignada al pedido.
            if pedido.receta_imagen:
                pedido.receta_imagen.delete(save=False)
            pedido.receta_imagen = archivo
            campos.append("receta_imagen")
        pedido.save(update_fields=campos)
    messages.success(request, "Graduación de la receta cargada.")
    return destino


@rol_requerido("gerencia")
def orden_trabajo_pdf(request, pedido_id):
    """
    Genera y sirve el PDF de la Orden de Trabajo Técnica (HU-11).
    Solo accesible para Gerencia porque contiene la prescripción completa del cliente.
    El PDF incluye encabezado, datos del cliente, productos, receta y un QR que abre el pedido en el sistema.
    """
    pedido = get_object_or_404(
        Pedido.objects.select_related("usuario", "receta").prefetch_related("detalles__producto"),
        pk=pedido_id,
    )
    # En un pedido purgado (entregado o rechazado) los datos ya no están y no se piden:
    # la orden se emite con el aviso de anonimización
    # Sin graduación cargada (receta pendiente) no hay datos: todos figuran como faltantes
    faltan = [] if pedido.receta_anonimizada_en else pedido.datos_receta_faltantes
    if faltan:
        messages.error(
            request,
            "No se puede generar la orden de trabajo: faltan datos de la receta "
            f"({', '.join(faltan)}).",
        )
        return redirect("pedidos:pedido_detalle", pedido_id=pedido.pk)
    # Si hay imagen de receta, el PDF enlaza a la vista protegida (login + dueño/ventas/
    # gerencia) en vez de exponer la ruta de /media/ directamente.
    receta_imagen_url = None
    if pedido.receta_imagen:
        receta_imagen_url = request.build_absolute_uri(
            reverse("pedidos:receta_imagen", args=[pedido.pk])
        )
    pdf_bytes = generar_orden_trabajo(
        pedido,
        pedido_url=request.build_absolute_uri(
            reverse("pedidos:pedido_detalle", args=[pedido.pk])
        ),
        receta_imagen_url=receta_imagen_url,
    )
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="orden_trabajo_{pedido.pk}.pdf"'
    return response


@login_requerido
def receta_imagen(request, pedido_id):
    """
    GET /pedidos/<pedido_id>/receta-imagen/

    Sirve el archivo de imagen de receta (dato de salud sensible) solo al cliente
    dueño del pedido, a Ventas o a Gerencia. Reemplaza el acceso directo a
    /media/recetas/, que ya no se expone por URL pública (ver optica/urls.py).
    """
    pedido = get_object_or_404(Pedido, pk=pedido_id)
    es_dueno = pedido.usuario_id == request.user.pk
    if not (es_dueno or request.user.rol in ("ventas", "gerencia")):
        return render(request, "403.html", status=403)
    if not pedido.receta_imagen:
        raise Http404("El pedido no tiene imagen de receta adjunta.")
    nombre_archivo = pedido.receta_imagen.name.rsplit("/", 1)[-1]
    return FileResponse(pedido.receta_imagen.open("rb"), filename=nombre_archivo)


# ── API DRF ────────────────────────────────────────────────────────────────────


class ValidarPedidoView(APIView):
    """
    POST /api/pedidos/<pk>/validar/
    Ventas o Gerencia valida un pedido: PENDIENTE_VALIDACION → EN_PROCESO
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.rol not in ("ventas", "gerencia"):
            return Response(
                {"error": "Acción reservada para ventas o gerencia"},
                status=status.HTTP_403_FORBIDDEN,
            )
        # Bloquea la fila: validar y rechazar a la vez no pueden ganar los dos.
        with transaction.atomic():
            pedido = get_object_or_404(Pedido.objects.select_for_update(), pk=pk)
            if pedido.estado != Pedido.Estado.PENDIENTE_VALIDACION:
                return Response(
                    {"error": "Solo se pueden validar pedidos pendientes"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if pedido.requiere_sena and not pedido.sena_pagada:
                return Response(
                    {"error": "Registrá la seña en efectivo para poder mandar a fabricar."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if pedido.receta_pendiente:
                return Response(
                    {"error": "Cargá la graduación de la receta antes de mandar a fabricar."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            pedido.estado = Pedido.Estado.EN_PROCESO
            pedido.save()
        notificar_pedido_validado(pedido)
        return Response({"estado": pedido.get_estado_display()})


class RechazarPedidoView(APIView):
    """
    POST /api/pedidos/<pk>/rechazar/
    Body: { "motivo": "..." }
    Ventas rechaza un pedido y dispara email simulado al cliente.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.rol not in ("ventas", "gerencia"):
            return Response(
                {"error": "Acción reservada para ventas o gerencia"},
                status=status.HTTP_403_FORBIDDEN,
            )
        motivo = (request.data.get("motivo") or "").strip()
        if not motivo:
            return Response(
                {"error": "El motivo de rechazo es obligatorio"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        with transaction.atomic():
            pedido = get_object_or_404(Pedido.objects.select_for_update(), pk=pk)
            if pedido.estado != Pedido.Estado.PENDIENTE_VALIDACION:
                return Response(
                    {"error": "Solo se pueden rechazar pedidos pendientes"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            for detalle in pedido.detalles.select_related("producto").order_by("producto_id"):
                detalle.producto.reponer_stock(detalle.cantidad)
            pedido.estado = Pedido.Estado.RECHAZADO
            pedido.motivo_rechazo = motivo
            pedido.finalizado_en = timezone.now()
            pedido.save()

        # Email simulado (imprime en stdout del contenedor en entorno dev)
        send_mail(
            subject=f"Pedido #{pedido.pk} rechazado — Óptica Demo",
            message=(
                f"Hola {pedido.usuario.get_full_name() or pedido.usuario.email},\n\n"
                f"Tu pedido #{pedido.pk} fue rechazado por el siguiente motivo:\n"
                f"{motivo}\n\n"
                "Por favor, contactate con nosotros para más información.\n\n"
                "Óptica Demo"
            ),
            from_email=None,
            recipient_list=[pedido.usuario.email],
            fail_silently=True,
        )

        return Response({"estado": pedido.get_estado_display()})


class MarcarListoView(APIView):
    """
    POST /api/pedidos/<pk>/listo/
    Gerencia marca el pedido como listo para retirar: EN_PROCESO → LISTO_RETIRAR
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.rol != "gerencia":
            return Response(
                {"error": "Acción reservada para gerencia"},
                status=status.HTTP_403_FORBIDDEN,
            )
        # Fila bloqueada: dos clics simultáneos no mandan dos correos.
        with transaction.atomic():
            pedido = get_object_or_404(Pedido.objects.select_for_update(), pk=pk)
            if pedido.estado != Pedido.Estado.EN_PROCESO:
                return Response(
                    {"error": "Solo se pueden marcar como listos pedidos en proceso"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            pedido.estado = Pedido.Estado.LISTO_RETIRAR
            pedido.save()
        notificar_pedido_listo(pedido)
        return Response({"estado": pedido.get_estado_display()})


class MarcarEntregadoView(APIView):
    """
    POST /api/pedidos/<pk>/entregado/
    Ventas o Gerencia registra el retiro presencial: LISTO_RETIRAR → ENTREGADO
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.rol not in ("ventas", "gerencia"):
            return Response(
                {"error": "Acción reservada para ventas o gerencia"},
                status=status.HTTP_403_FORBIDDEN,
            )
        pedido = get_object_or_404(Pedido, pk=pk)
        if pedido.estado != Pedido.Estado.LISTO_RETIRAR:
            return Response(
                {"error": "Solo se pueden entregar pedidos listos para retirar"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        pedido.estado = Pedido.Estado.ENTREGADO
        pedido.finalizado_en = timezone.now()
        pedido.save()
        return Response({"estado": pedido.get_estado_display()})


class RegistrarSenaView(APIView):
    """
    POST /api/pedidos/<pk>/sena/
    Ventas o Gerencia registra el cobro de la seña en efectivo (solo para con_receta).
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if request.user.rol not in ("ventas", "gerencia"):
            return Response(
                {"error": "Acción reservada para ventas o gerencia"},
                status=status.HTTP_403_FORBIDDEN,
            )
        pedido = get_object_or_404(Pedido, pk=pk)
        if pedido.estado != Pedido.Estado.PENDIENTE_VALIDACION:
            return Response(
                {"error": "Solo se puede registrar seña en pedidos pendientes de validación."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not pedido.requiere_sena:
            return Response(
                {"error": "Este pedido no requiere seña."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if pedido.sena_pagada:
            return Response(
                {"error": "La seña ya fue registrada."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        marcar_sena_pagada(pedido)
        return Response(
            {
                "ok": True,
                "sena_monto": str(pedido.sena_monto),
                "sena_pagada_en": pedido.sena_pagada_en.strftime("%d/%m/%Y %H:%M"),
            }
        )
