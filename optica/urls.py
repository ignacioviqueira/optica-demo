from pathlib import Path

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

# Handlers de error para producción (DEBUG=False).
# En desarrollo (DEBUG=True) los intercepta FriendlyErrorPagesMiddleware.
handler403 = "django.views.defaults.permission_denied"
handler404 = "django.views.defaults.page_not_found"
handler500 = "django.views.defaults.server_error"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", RedirectView.as_view(pattern_name="catalogo:index", permanent=False)),
    path("cuentas/", include("apps.cuentas.urls")),
    path("catalogo/", include("apps.catalogo.urls")),
    path("inventario/", include("apps.inventario.urls")),
    path("dashboard/", include("apps.dashboard.urls")),
    path("pedidos/", include("apps.pedidos.urls")),
    # VTO — Prueba Virtual
    path("vto/", include("apps.vto.urls")),
    # API REST (DRF)
    path("api/", include("apps.inventario.api_urls")),
    path("api/vto/", include("apps.vto.api_urls")),
    path("api/", include("apps.pedidos.api_urls")),
    # Tareas programadas que dispara n8n (token compartido, sin sesión)
    path("api/interno/", include("apps.integracion.urls")),
]

# MEDIA_ROOT mezcla dos cosas con privacidad opuesta, por eso NO se registra
# static(settings.MEDIA_URL, ...) completo:
#   - media/recetas/   → dato de salud: solo por la vista protegida
#                        apps.pedidos.views.receta_imagen (login + dueño/ventas/gerencia).
#   - media/productos/ → fotos de catálogo y PNG del VTO: públicas, sin datos personales.
# Solo se expone el subdirectorio de productos (incluye productos/vto/).
if settings.DEBUG:
    urlpatterns += static(
        f"{settings.MEDIA_URL}productos/", document_root=Path(settings.MEDIA_ROOT) / "productos"
    )
