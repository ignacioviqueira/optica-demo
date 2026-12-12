"""
Endpoints internos para la capa de integración (n8n). No son para usuarios: se
autentican con un token compartido (variable de entorno TOKEN_INTERNO), no con
la sesión.
"""

import hmac

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.pedidos.retencion import purgar_recetas_vencidas


def _token_valido(request):
    esperado = settings.TOKEN_INTERNO
    recibido = request.headers.get("X-Token-Interno", "")
    return bool(esperado) and hmac.compare_digest(recibido.encode(), esperado.encode())


@csrf_exempt
@require_POST
def purgar_recetas(request):
    """POST /api/interno/purgar-recetas/ — lo llama n8n todos los días a las 03:00."""
    if not _token_valido(request):
        return JsonResponse({"error": "No autorizado"}, status=403)
    return JsonResponse({"recetas_purgadas": purgar_recetas_vencidas()})
