from django.urls import path

from .views import (
    cargar_receta,
    carrito,
    checkout,
    comprobante,
    historial,
    operativo,
    orden_trabajo_pdf,
    pedido_detalle,
    pedido_local,
    receta_imagen,
    volver_a_comprar,
)

app_name = "pedidos"

urlpatterns = [
    path("carrito/", carrito, name="carrito"),
    path("checkout/", checkout, name="checkout"),
    path("comprobante/<int:pedido_id>/", comprobante, name="comprobante"),
    path("historial/", historial, name="historial"),
    path("<int:pedido_id>/volver-a-comprar/", volver_a_comprar, name="volver_a_comprar"),
    path("operativo/", operativo, name="operativo"),
    path("operativo/nuevo/", pedido_local, name="pedido_local"),
    path("operativo/<int:pedido_id>/", pedido_detalle, name="pedido_detalle"),
    path("operativo/<int:pedido_id>/receta/", cargar_receta, name="cargar_receta"),
    path("operativo/<int:pedido_id>/orden-trabajo/", orden_trabajo_pdf, name="orden_trabajo_pdf"),
    path("<int:pedido_id>/receta-imagen/", receta_imagen, name="receta_imagen"),
]
