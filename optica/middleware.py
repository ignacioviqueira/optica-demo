"""
Middleware que renderiza las plantillas de error personalizadas (404, 403, 500)
incluso con DEBUG=True, donde Django normalmente muestra la pantalla técnica
amarilla. En producción (DEBUG=False) las mismas plantillas se usan via
handler404/403/500 configurados en urls.py.

Rutas excluidas: /api/, /static/, /media/ — mantienen su comportamiento original
(JSON de DRF o la respuesta HTTP estándar).
"""

from django.conf import settings
from django.http import HttpResponse
from django.template import loader
from django.template.exceptions import TemplateDoesNotExist

_ERROR_TEMPLATES = {
    403: "403.html",
    404: "404.html",
    500: "500.html",
}

_SKIP_PREFIXES = ("/api/", "/static/", "/media/")


class FriendlyErrorPagesMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        # En producción Django usa handler404/403/500 directamente.
        if not settings.DEBUG:
            return response

        status = response.status_code
        if status not in _ERROR_TEMPLATES:
            return response
        if request.path.startswith(_SKIP_PREFIXES):
            return response

        try:
            content = loader.render_to_string(_ERROR_TEMPLATES[status], request=request)
            return HttpResponse(
                content,
                status=status,
                content_type="text/html; charset=utf-8",
            )
        except TemplateDoesNotExist:
            return response
