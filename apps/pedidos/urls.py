from django.urls import path

from .views import (
    carrito,
    checkout,
    comprobante,
    historial,
    operativo,
    orden_trabajo_pdf,
    pedido_detalle,
    receta_imagen,
)

app_name = "pedidos"

urlpatterns = [
    path("carrito/", carrito, name="carrito"),
    path("checkout/", checkout, name="checkout"),
    path("comprobante/<int:pedido_id>/", comprobante, name="comprobante"),
    path("historial/", historial, name="historial"),
    path("operativo/", operativo, name="operativo"),
    path("operativo/<int:pedido_id>/", pedido_detalle, name="pedido_detalle"),
    path("operativo/<int:pedido_id>/orden-trabajo/", orden_trabajo_pdf, name="orden_trabajo_pdf"),
    path("<int:pedido_id>/receta-imagen/", receta_imagen, name="receta_imagen"),
]
