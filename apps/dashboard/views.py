"""
Panel de KPIs gerencial (HU-12, HU-13, HU-14).

Todas las métricas se calculan dinámicamente sobre la base de datos.
El período seleccionable (hoy / semana / mes / todo) filtra las mismas
fuentes para que los KPIs sean coherentes entre sí.

HU-12 Panel de KPIs        → ventas, ticket promedio, clientes nuevos, tasa de rechazo.
HU-13 Métricas VTO         → total de pruebas, usuarios únicos, tasa de conversión VTO→compra.
HU-14 Alertas de stock     → productos cuyo stock_actual ≤ stock_minimo.
"""

import csv
import json
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import Count, F, Q, Sum
from django.db.models.functions import Coalesce, TruncDate, TruncMonth
from django.http import HttpResponse
from django.shortcuts import render
from django.utils.timezone import localdate, localtime

from apps.cuentas.decorators import panel_gerencial
from apps.inventario.models import Producto
from apps.pedidos.models import DetallePedido, Pedido
from apps.vto.models import EventoVTO

User = get_user_model()

# Límites de los listados del dashboard (ajustar aquí si se quiere mostrar más/menos)
_TOP_PRODUCTOS_LIMIT = 8  # productos más vendidos en el chart de barras
_TOP_VTO_LIMIT = 10  # modelos más probados en VTO
_BAJO_MOVIMIENTO_LIMIT = 8  # armazones activos que menos se venden
_STOCK_CRITICO_LIMIT = 10  # alertas de stock en la tabla del dashboard
_PEDIDOS_RECIENTES_LIMIT = 8  # pedidos recientes en la tabla inferior

_PERIODOS = [
    ("hoy", "Hoy"),
    ("semana", "Semana"),
    ("mes", "Mes"),
    ("todo", "Todo"),
]


def _date_range(periodo):
    hoy = localdate()
    if periodo == "hoy":
        return hoy, hoy
    if periodo == "semana":
        return hoy - timedelta(days=6), hoy
    if periodo == "mes":
        return hoy - timedelta(days=29), hoy
    return None, None


def _apply_period(qs, field, fecha_inicio, fecha_fin):
    if fecha_inicio:
        qs = qs.filter(**{f"{field}__date__gte": fecha_inicio, f"{field}__date__lte": fecha_fin})
    return qs


def _safe_json(data) -> str:
    """json.dumps escapando <, > y & para inyección segura en bloque <script>."""
    return json.dumps(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _bajo_movimiento(pedidos_activos):
    """Armazones activos con menos unidades vendidas en el período, incluidos los de 0 (HU-12)."""
    return list(
        Producto.objects.filter(activo=True)
        .annotate(
            vendidas=Coalesce(
                Sum("detalles__cantidad", filter=Q(detalles__pedido__in=pedidos_activos)), 0
            )
        )
        .order_by("vendidas", "-stock_actual", "marca", "nombre")[:_BAJO_MOVIMIENTO_LIMIT]
    )


def _pruebas_vs_ventas(vto_qs, pedidos_activos):
    """Modelos más probados del período con sus unidades vendidas (HU-13), por pruebas."""
    top = list(
        vto_qs.values("producto_id", "producto__nombre", "producto__marca")
        .annotate(pruebas=Count("id"))
        .order_by("-pruebas", "producto__nombre")[:_TOP_VTO_LIMIT]
    )
    ventas = dict(
        DetallePedido.objects.filter(
            pedido__in=pedidos_activos, producto_id__in=[t["producto_id"] for t in top]
        )
        .values_list("producto_id")
        .annotate(unidades=Sum("cantidad"))
    )
    return [
        {
            "nombre": t["producto__nombre"],
            "modelo": f"{t['producto__marca']} {t['producto__nombre']}",
            "pruebas": t["pruebas"],
            "vendidas": ventas.get(t["producto_id"], 0),
            "porcentaje": round(ventas.get(t["producto_id"], 0) / t["pruebas"] * 100, 1),
        }
        for t in top
    ]


@panel_gerencial
def index(request):
    """
    Dashboard gerencial principal (HU-12, HU-13, HU-14).

    Recibe ?periodo= {hoy|semana|mes|todo} para acotar todas las métricas.
    El período se aplica al mismo queryset base (pedidos_activos) para que
    ventas totales, ticket promedio, tasa de rechazo y conversión VTO sean
    siempre comparables entre sí dentro del mismo rango de fechas.
    """
    periodo = request.GET.get("periodo", "mes")
    if periodo not in ("hoy", "semana", "mes", "todo"):
        periodo = "mes"
    fecha_inicio, fecha_fin = _date_range(periodo)

    # Pedidos excl. rechazados, filtrados por período
    pedidos_activos = Pedido.objects.exclude(estado=Pedido.Estado.RECHAZADO)
    pedidos_activos = _apply_period(pedidos_activos, "fecha", fecha_inicio, fecha_fin)

    # ── KPIs ──────────────────────────────────────────────────────────────────
    # Una sola query agrega ventas totales y volumen en el mismo SELECT
    _agg = pedidos_activos.aggregate(t=Sum("total"), n=Count("id"))
    ventas_total = _agg["t"] or Decimal("0")
    volumen_pedidos = _agg["n"] or 0

    # Los rechazados se cuentan por separado (están excluidos de pedidos_activos)
    # para poder calcular tasa_rechazo = rechazados / (activos + rechazados)
    pedidos_rechazados_qs = _apply_period(
        Pedido.objects.filter(estado=Pedido.Estado.RECHAZADO), "fecha", fecha_inicio, fecha_fin
    )
    pedidos_rechazados_count = pedidos_rechazados_qs.count()
    total_pedidos_periodo = volumen_pedidos + pedidos_rechazados_count
    tasa_rechazo = (
        round(pedidos_rechazados_count / total_pedidos_periodo * 100, 1)
        if total_pedidos_periodo
        else 0.0
    )
    ticket_promedio = (
        (ventas_total / volumen_pedidos).quantize(Decimal("1"))
        if volumen_pedidos
        else Decimal("0")
    )

    # Clientes nuevos: registros en el período (no compras, sino altas de cuenta)
    clientes_nuevos = _apply_period(
        User.objects.filter(rol="cliente"), "date_joined", fecha_inicio, fecha_fin
    ).count()

    # ── Métricas VTO (HU-13) ─────────────────────────────────────────────────
    vto_qs = _apply_period(EventoVTO.objects.all(), "timestamp", fecha_inicio, fecha_fin)
    total_pruebas = vto_qs.count()
    # order_by() limpia Meta.ordering; sin eso PostgreSQL incluye timestamp en
    # el SELECT DISTINCT y devuelve una fila por evento en vez de por usuario.
    usuarios_con_vto = list(vto_qs.order_by().values_list("usuario_id", flat=True).distinct())
    usuarios_con_vto_count = len(usuarios_con_vto)
    # Conversión VTO: usuarios que probaron el VTO Y después hicieron un pedido
    # en el mismo período. COUNT DISTINCT para no duplicar si compraron varias veces.
    # Solo cuentan los pedidos web: los cargados en el local no pasaron por el sitio
    # y distorsionarían la conversión. El resto de las métricas cuenta todos.
    conversiones_vto = (
        pedidos_activos.filter(canal=Pedido.Canal.WEB, usuario_id__in=usuarios_con_vto)
        .order_by()
        .values("usuario_id")
        .distinct()
        .count()
    )
    tasa_conversion = (
        round(conversiones_vto / usuarios_con_vto_count * 100, 1)
        if usuarios_con_vto_count
        else 0.0
    )

    # ── Chart: ventas (mensual en "Todo", diario en el resto) ────────────────
    usar_meses = periodo == "todo"
    trunc_fn = TruncMonth if usar_meses else TruncDate
    campo = "mes" if usar_meses else "dia"
    fmt = "%m/%Y" if usar_meses else "%d/%m"
    chart_titulo_ventas = "Ventas por mes" if usar_meses else "Ventas por día"
    ventas_chart_qs = (
        pedidos_activos.annotate(**{campo: trunc_fn("fecha")})
        .values(campo)
        .annotate(monto=Sum("total"), cantidad=Count("id"))
        .order_by(campo)
    )
    chart_ventas = {
        "labels": [v[campo].strftime(fmt) for v in ventas_chart_qs],
        "montos": [float(v["monto"]) for v in ventas_chart_qs],
        "cantidades": [v["cantidad"] for v in ventas_chart_qs],
    }

    # ── Chart: productos más vendidos (HU-12) ────────────────────────────────
    top_prods = (
        DetallePedido.objects.filter(pedido__in=pedidos_activos)
        .values("producto__nombre")
        .annotate(total_qty=Sum("cantidad"))
        .order_by("-total_qty")[:_TOP_PRODUCTOS_LIMIT]
    )
    chart_productos = {
        "labels": [p["producto__nombre"] for p in top_prods],
        "qtys": [p["total_qty"] for p in top_prods],
    }

    # ── Chart: VTO top modelos ────────────────────────────────────────────────
    pruebas_vs_ventas = _pruebas_vs_ventas(vto_qs, pedidos_activos)
    chart_vto = {
        "labels": [m["nombre"] for m in pruebas_vs_ventas],
        "pruebas": [m["pruebas"] for m in pruebas_vs_ventas],
    }

    # ── Stock crítico (HU-14) ─────────────────────────────────────────────────
    # Muestra los 10 productos más urgentes; el count total alimenta el badge de alerta.
    stock_critico_qs = Producto.objects.filter(activo=True, stock_actual__lte=F("stock_minimo"))
    alertas_stock_count = stock_critico_qs.count()
    stock_critico = list(stock_critico_qs.order_by("stock_actual")[:_STOCK_CRITICO_LIMIT])

    # ── Pedidos recientes (sin filtro de período) ─────────────────────────────
    pedidos_recientes = Pedido.objects.select_related("usuario").order_by("-fecha")[
        :_PEDIDOS_RECIENTES_LIMIT
    ]

    context = {
        "periodo": periodo,
        "periodos": _PERIODOS,
        "fecha_inicio": fecha_inicio,
        "fecha_fin": fecha_fin,
        # KPIs
        "ventas_total": ventas_total,
        "volumen_pedidos": volumen_pedidos,
        "ticket_promedio": ticket_promedio,
        "pedidos_rechazados_count": pedidos_rechazados_count,
        "total_pedidos_periodo": total_pedidos_periodo,
        "tasa_rechazo": tasa_rechazo,
        "clientes_nuevos": clientes_nuevos,
        "total_pruebas": total_pruebas,
        "usuarios_con_vto_count": usuarios_con_vto_count,
        "conversiones_vto": conversiones_vto,
        "tasa_conversion": tasa_conversion,
        # Charts
        "chart_titulo_ventas": chart_titulo_ventas,
        "chart_ventas_json": _safe_json(chart_ventas),
        "chart_productos_json": _safe_json(chart_productos),
        "chart_vto_json": _safe_json(chart_vto),
        # Tables
        "stock_critico": stock_critico,
        "alertas_stock_count": alertas_stock_count,
        "pedidos_recientes": pedidos_recientes,
        "bajo_movimiento": _bajo_movimiento(pedidos_activos),
        "pruebas_vs_ventas": pruebas_vs_ventas,
    }
    return render(request, "dashboard/index.html", context)


@panel_gerencial
def export_csv(request):
    """
    Exporta pedidos del período seleccionado como CSV (HU-12).
    Incluye BOM UTF-8 para que Excel lo abra directamente sin configurar codificación.
    """
    periodo = request.GET.get("periodo", "mes")
    if periodo not in ("hoy", "semana", "mes", "todo"):
        periodo = "mes"
    fecha_inicio, fecha_fin = _date_range(periodo)

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="pedidos_{periodo}.csv"'

    # BOM para Excel, una sola vez: con charset utf-8-sig se repetía en cada línea
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow(["N° Pedido", "Fecha", "Cliente", "Email", "Total", "Estado", "Receta", "Lentes por armazón"])

    pedidos = _apply_period(
        Pedido.objects.select_related("usuario")
        .prefetch_related("detalles__producto")
        .order_by("-fecha"),
        "fecha",
        fecha_inicio,
        fecha_fin,
    )
    for p in pedidos:
        tiene_receta = "Sí" if (p.receta or p.receta_imagen) else "No"
        writer.writerow(
            [
                f"#{p.pk:05d}",
                localtime(p.fecha).strftime("%d/%m/%Y %H:%M"),
                p.usuario.get_full_name() or "—",
                p.usuario.email,
                str(p.total),
                p.get_estado_display(),
                tiene_receta,
                p.detalle_lentes,
            ]
        )

    # Segunda sección: pruebas virtuales vs. ventas por modelo (HU-13)
    vto_qs = _apply_period(EventoVTO.objects.all(), "timestamp", fecha_inicio, fecha_fin)
    writer.writerow([])
    writer.writerow(["Modelo", "Pruebas virtuales", "Unidades vendidas", "Ventas / pruebas (%)"])
    for m in _pruebas_vs_ventas(vto_qs, pedidos.exclude(estado=Pedido.Estado.RECHAZADO)):
        writer.writerow([m["modelo"], m["pruebas"], m["vendidas"], m["porcentaje"]])

    return response
