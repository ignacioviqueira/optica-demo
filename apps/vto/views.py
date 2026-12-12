"""
Vistas del módulo de Prueba Virtual (VTO — Virtual Try-On) (HU-06, HU-07, HU-13).

La detección facial y el overlay del armazón se ejecutan 100 % en el navegador
con OpenCV.js (WASM); este módulo solo sirve la pantalla y registra las pruebas
virtuales (un modelo superpuesto sobre una foto) que alimentan las métricas del
dashboard.
"""

from django.shortcuts import get_object_or_404, render
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.cuentas.decorators import login_requerido
from apps.inventario.models import Producto

from .models import EventoVTO

# 4 estilos de armazón disponibles como overlay VTO
FRAMES_VTO = {
    "clasico": {"label": "Clásico", "static_path": "vto/frames/clasico.png"},
    "aviador": {"label": "Aviador", "static_path": "vto/frames/aviador.png"},
    "redondo": {"label": "Redondo", "static_path": "vto/frames/redondo.png"},
    "deportivo": {"label": "Deportivo", "static_path": "vto/frames/deportivo.png"},
}


@login_requerido
def index(request):
    """
    GET /vto/?producto=<id>
    Pantalla de Prueba Virtual. Si se pasa ?producto=<id> pre-carga ese armazón.
    """
    producto_id = request.GET.get("producto")
    producto = None
    producto_frame_url = None
    if producto_id:
        producto = get_object_or_404(
            Producto.objects.select_related("categoria"), pk=producto_id, activo=True
        )
        if producto.imagen_vto_url and producto.categoria.nombre == "Armazones":
            producto_frame_url = producto.imagen_vto_url

    armazones = (
        Producto.objects.filter(activo=True, categoria__nombre="Armazones")
        .select_related("categoria")
        .order_by("marca", "nombre")
    )
    # Sin imagen para superponer no hay nada que probar
    armazones = [a for a in armazones if a.imagen_vto_url]

    return render(
        request,
        "vto/index.html",
        {
            "producto": producto,
            "producto_frame_url": producto_frame_url,
            "armazones": armazones,
            "frames_disponibles": FRAMES_VTO,  # mantenido para compatibilidad con tests
        },
    )


class RegistrarEventoVTOView(APIView):
    """
    POST /api/vto/evento/
    Registra una prueba virtual: el armazón quedó superpuesto sobre una foto con
    rostro detectado (HU-13). El navegador envía una sola por producto y por foto.
    Body JSON: { "producto_id": <int> }

    La foto del usuario nunca llega a esta vista: la detección facial y el
    overlay corren enteramente en el navegador (OpenCV.js/WASM). Solo se lee
    `producto_id`; cualquier otro campo del body se ignora.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        if request.user.rol != "cliente":
            return Response(
                {"error": "Solo los clientes pueden registrar eventos VTO"},
                status=status.HTTP_403_FORBIDDEN,
            )

        producto_id = request.data.get("producto_id")
        if not producto_id:
            return Response(
                {"error": "producto_id requerido"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            producto = Producto.objects.get(pk=producto_id, activo=True)
        except Producto.DoesNotExist:
            return Response(
                {"error": "Producto no encontrado"},
                status=status.HTTP_404_NOT_FOUND,
            )

        evento = EventoVTO.objects.create(usuario=request.user, producto=producto)
        return Response(
            {"id": evento.pk, "timestamp": evento.timestamp.isoformat()},
            status=status.HTTP_201_CREATED,
        )
