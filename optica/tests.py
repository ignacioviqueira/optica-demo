from django.contrib.auth.models import AnonymousUser
from django.http import HttpResponse
from django.test import RequestFactory, TestCase

from optica.middleware import FriendlyErrorPagesMiddleware


def _middleware(status):
    """Helper: FriendlyErrorPagesMiddleware wrapping a stub that returns the given status."""
    return FriendlyErrorPagesMiddleware(lambda req: HttpResponse(status=status))


def _request(path="/cualquier/"):
    req = RequestFactory().get(path)
    req.user = AnonymousUser()
    return req


class FriendlyErrorPagesTest(TestCase):
    """
    Verifica que las páginas de error personalizadas se muestren correctamente
    tanto con DEBUG=True (middleware) como con DEBUG=False (handler404/403/500).
    """

    # ── 404 ──────────────────────────────────────────────────────────────

    def test_404_debug_true_muestra_plantilla_personalizada(self):
        """Con DEBUG=True, una URL inexistente devuelve la plantilla 404.html."""
        with self.settings(DEBUG=True):
            response = self.client.get("/esta-pagina-no-existe/")
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "Página no encontrada", status_code=404)
        self.assertContains(response, "catálogo", status_code=404)

    def test_404_debug_false_muestra_plantilla_personalizada(self):
        """Con DEBUG=False, Django usa handler404 que renderiza 404.html."""
        response = self.client.get("/esta-pagina-no-existe/")
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "Página no encontrada", status_code=404)

    def test_404_api_no_interceptado_debug_true(self):
        """Las respuestas de /api/ no devuelven la página HTML personalizada."""
        with self.settings(DEBUG=True):
            response = self.client.get("/api/ruta-inexistente-xyzxyz/")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("Página no encontrada", response.content.decode())

    # ── 403 ──────────────────────────────────────────────────────────────

    def test_403_debug_true_muestra_plantilla_personalizada(self):
        """Con DEBUG=True, un 403 devuelve la plantilla 403.html."""
        req = _request()
        with self.settings(DEBUG=True):
            response = _middleware(403)(req)
        self.assertEqual(response.status_code, 403)
        self.assertIn("Acceso denegado", response.content.decode())

    def test_403_api_no_interceptado(self):
        """Un 403 de /api/ no se reemplaza con la página HTML."""
        req = _request(path="/api/protegido/")
        with self.settings(DEBUG=True):
            response = _middleware(403)(req)
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("Acceso denegado", response.content.decode())

    # ── 500 ──────────────────────────────────────────────────────────────

    def test_500_debug_true_muestra_plantilla_personalizada(self):
        """Con DEBUG=True, un 500 devuelve la plantilla 500.html."""
        req = _request()
        with self.settings(DEBUG=True):
            response = _middleware(500)(req)
        self.assertEqual(response.status_code, 500)
        self.assertIn("Error interno", response.content.decode())

    # ── Respuestas OK no alteradas ────────────────────────────────────────

    def test_respuestas_200_no_alteradas(self):
        """El middleware no toca las respuestas exitosas."""
        with self.settings(DEBUG=True):
            response = self.client.get("/cuentas/login/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Página no encontrada", response.content.decode())
        self.assertNotIn("Acceso denegado", response.content.decode())

    def test_debug_false_middleware_no_actua(self):
        """Con DEBUG=False el middleware pasa la respuesta sin modificarla."""
        req = _request()
        inner = HttpResponse(b"original", status=404)
        mw = FriendlyErrorPagesMiddleware(lambda req: inner)
        with self.settings(DEBUG=False):
            response = mw(req)
        self.assertEqual(response.content, b"original")
