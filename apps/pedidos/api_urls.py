from django.urls import path

from .views import (
    MarcarEntregadoView,
    MarcarListoView,
    RechazarPedidoView,
    RegistrarSenaView,
    ValidarPedidoView,
)

urlpatterns = [
    path("pedidos/<int:pk>/validar/", ValidarPedidoView.as_view(), name="pedido-validar"),
    path("pedidos/<int:pk>/rechazar/", RechazarPedidoView.as_view(), name="pedido-rechazar"),
    path("pedidos/<int:pk>/listo/", MarcarListoView.as_view(), name="pedido-listo"),
    path("pedidos/<int:pk>/entregado/", MarcarEntregadoView.as_view(), name="pedido-entregado"),
    path("pedidos/<int:pk>/sena/", RegistrarSenaView.as_view(), name="pedido-sena"),
]
