"""
Bloqueos de fila del inventario con hilos y conexiones reales a PostgreSQL:
edición de producto contra una venta, y doble confirmación simultánea de precios.
"""

import threading
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TransactionTestCase
from django.urls import reverse

from apps.pedidos.tests_concurrencia import en_paralelo

from . import views
from .forms import ProductoForm
from .models import ActualizacionPrecioMasiva, Categoria, Producto

User = get_user_model()


class ConcurrenciaInventarioTest(TransactionTestCase):
    def setUp(self):
        self.producto = Producto.objects.create(
            nombre="Disputado", marca="M", precio=Decimal("10000"), stock_actual=5,
            categoria=Categoria.objects.create(nombre="Armazones"),
        )
        self.gerencia = User.objects.create_user(
            email="g@test.com", username="g", password="Test@123", rol="gerencia"
        )

    def _sesion(self):
        c = Client()
        c.force_login(self.gerencia)
        return c

    def test_una_venta_durante_el_guardado_no_se_pierde(self):
        sesion = self._sesion()
        guardando = threading.Event()
        venta_terminada = threading.Event()
        clean_original = ProductoForm.clean

        def clean_lento(form):
            datos = clean_original(form)
            guardando.set()
            # Con la fila bloqueada la venta no puede terminar: la espera vence.
            venta_terminada.wait(timeout=2)
            return datos

        def editar():
            return sesion.post(
                reverse("inventario:editar", args=[self.producto.pk]),
                {
                    "nombre": "Disputado", "marca": "M", "precio": "10000",
                    "stock_actual": "5", "stock_inicial": "5", "stock_minimo": "1",
                    "descripcion": "Editado", "activo": "on",
                },
            ).status_code

        def vender():
            guardando.wait(timeout=10)
            Producto.objects.get(pk=self.producto.pk).descontar_stock(1)
            venta_terminada.set()

        with patch.object(ProductoForm, "clean", clean_lento):
            codigo, error = en_paralelo(editar, vender)

        self.assertEqual((codigo, error), (302, None))
        self.producto.refresh_from_db()
        self.assertEqual((self.producto.stock_actual, self.producto.descripcion), (4, "Editado"))

    def test_doble_clic_en_confirmar_aplica_el_porcentaje_una_vez(self):
        url = reverse("inventario:actualizar_precios")
        datos = {"sel": str(self.producto.pk), "tipo_ajuste": "aumento", "porcentaje": "10"}
        sesiones = [self._sesion(), self._sesion()]
        token = sesiones[0].post(url, {**datos, "paso": "previsualizar"}).context["token"]
        barrera = threading.Barrier(2)
        estado_original = views._estado_vista_previa

        def estado_y_esperar_al_otro(*args):
            estado = estado_original(*args)
            try:
                barrera.wait(timeout=2)
            except threading.BrokenBarrierError:
                pass  # el otro está esperando el bloqueo de la fila
            return estado

        with patch.object(views, "_estado_vista_previa", estado_y_esperar_al_otro):
            en_paralelo(
                *[
                    lambda s=s: s.post(url, {**datos, "paso": "confirmar", "token": token}).status_code
                    for s in sesiones
                ]
            )

        self.producto.refresh_from_db()
        self.assertEqual(self.producto.precio, Decimal("11000"))
        self.assertEqual(ActualizacionPrecioMasiva.objects.count(), 1)
