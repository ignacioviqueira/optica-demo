"""
Dashboard: bajo movimiento (HU-12), ranking y comparativa de pruebas virtuales
(HU-13) y etiquetas de estado en "Pedidos recientes".
"""

import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.inventario.models import Categoria, Producto
from apps.pedidos.models import DetallePedido, Pedido
from apps.vto.models import EventoVTO

User = get_user_model()


class Base(TestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.cliente = User.objects.create_user(
            email="c@dh.com", username="c", password="Test@123", rol="cliente"
        )
        gerencia = User.objects.create_user(
            email="g@dh.com", username="g", password="Test@123", rol="gerencia"
        )
        self.client.force_login(gerencia)

    def producto(self, nombre, **extra):
        datos = {"marca": "M", "precio": Decimal("1000"), "stock_actual": 5}
        datos.update(extra)
        return Producto.objects.create(nombre=nombre, categoria=self.cat, **datos)

    def venta(self, producto, cantidad, dias=0, estado=Pedido.Estado.ENTREGADO):
        pedido = Pedido.objects.create(
            usuario=self.cliente, total=Decimal("1000"), estado=estado,
            fecha=timezone.now() - datetime.timedelta(days=dias),
        )
        DetallePedido.objects.create(
            pedido=pedido, producto=producto, cantidad=cantidad, precio_unitario=Decimal("1000")
        )

    def pruebas(self, producto, cantidad, dias=0):
        for _ in range(cantidad):
            evento = EventoVTO.objects.create(usuario=self.cliente, producto=producto)
            # timestamp es auto_now_add: se corrige después de crear.
            EventoVTO.objects.filter(pk=evento.pk).update(
                timestamp=timezone.now() - datetime.timedelta(days=dias)
            )

    def contexto(self, periodo="mes"):
        return self.client.get(reverse("dashboard:index"), {"periodo": periodo}).context


class BajoMovimientoTest(Base):
    def _filas(self, periodo="mes"):
        return [(p.nombre, p.vendidas, p.stock_actual) for p in self.contexto(periodo)["bajo_movimiento"]]

    def test_ordena_de_menos_a_mas_vendidos_incluyendo_los_de_cero(self):
        mucho = self.producto("Mucho")
        poco = self.producto("Poco", stock_actual=2)
        self.producto("Nada", stock_actual=7)
        self.producto("Baja", activo=False)
        self.venta(mucho, 4)
        self.venta(poco, 1)
        self.assertEqual(self._filas(), [("Nada", 0, 7), ("Poco", 1, 2), ("Mucho", 4, 5)])

    def test_respeta_el_periodo_y_no_cuenta_rechazados(self):
        p = self.producto("P")
        self.venta(p, 3, dias=60)
        self.venta(p, 2)
        self.venta(p, 9, estado=Pedido.Estado.RECHAZADO)
        self.assertEqual(self._filas("mes"), [("P", 2, 5)])
        self.assertEqual(self._filas("todo"), [("P", 5, 5)])

    def test_muestra_hasta_8_filas(self):
        for i in range(10):
            self.producto(f"P{i}")
        self.assertEqual(len(self._filas()), 8)
        self.assertContains(
            self.client.get(reverse("dashboard:index")), "Armazones con bajo movimiento"
        )


class PruebasVirtualesTest(Base):
    def test_el_ranking_llega_a_10_modelos(self):
        for i in range(12):
            self.pruebas(self.producto(f"P{i:02d}"), i + 1)
        filas = self.contexto()["pruebas_vs_ventas"]
        self.assertEqual(len(filas), 10)
        self.assertEqual([f["pruebas"] for f in filas], list(range(12, 2, -1)))

    def test_compara_pruebas_con_unidades_vendidas_del_periodo(self):
        a, b = self.producto("A"), self.producto("B")
        self.pruebas(a, 3)
        self.pruebas(b, 4)
        self.pruebas(b, 5, dias=60)
        self.venta(a, 1)
        self.venta(a, 7, dias=60)
        self.venta(b, 6, estado=Pedido.Estado.RECHAZADO)
        filas = [
            (f["modelo"], f["pruebas"], f["vendidas"], f["porcentaje"])
            for f in self.contexto("mes")["pruebas_vs_ventas"]
        ]
        self.assertEqual(filas, [("M B", 4, 0, 0.0), ("M A", 3, 1, 33.3)])

    def test_la_tabla_y_el_csv_llevan_las_cuatro_columnas(self):
        a = self.producto("A")
        self.pruebas(a, 2)
        self.venta(a, 1)
        r = self.client.get(reverse("dashboard:index"))
        for titulo in ("Pruebas virtuales", "Unidades vendidas", "Ventas / pruebas"):
            self.assertContains(r, titulo)
        csv = self.client.get(reverse("dashboard:export_csv")).content.decode("utf-8-sig")
        self.assertIn("Modelo,Pruebas virtuales,Unidades vendidas,Ventas / pruebas (%)", csv)
        self.assertIn("M A,2,1,50.0", csv)


class EtiquetasDeEstadoTest(Base):
    ETIQUETAS = {
        "pendiente_validacion": "Pendiente",
        "en_proceso": "En proceso",
        "listo_retirar": "Listo para retirar",
        "entregado": "Entregado",
        "rechazado": "Rechazado",
    }

    def test_pedidos_recientes_etiqueta_todos_los_estados(self):
        self.assertEqual(set(self.ETIQUETAS), set(Pedido.Estado.values))
        for estado, etiqueta in self.ETIQUETAS.items():
            Pedido.objects.all().delete()
            Pedido.objects.create(usuario=self.cliente, total=Decimal("1"), estado=estado)
            pagina = self.client.get(reverse("dashboard:index")).content.decode()
            recientes = pagina.split('id="recientes"')[1]
            self.assertRegex(recientes, rf'class="badge badge-estado[^"]*">{etiqueta}</span>', estado)


class AccesoSinRolGerenciaTest(TestCase):
    """HU-12, criterio 4: Ventas y Cliente vuelven a su inicio con un aviso."""

    AVISO = "No tenés permisos para acceder al panel gerencial."

    def test_redirige_al_inicio_de_cada_rol_con_el_mensaje(self):
        for rol, destino in (("ventas", "pedidos:operativo"), ("cliente", "catalogo:index")):
            user = User.objects.create_user(
                email=f"{rol}@acc.com", username=rol, password="Test@123", rol=rol
            )
            self.client.force_login(user)
            for url in ("dashboard:index", "dashboard:export_csv"):
                r = self.client.get(reverse(url), follow=True)
                self.assertRedirects(r, reverse(destino))
                self.assertContains(r, self.AVISO)

    def test_sin_sesion_va_al_login(self):
        for url in ("dashboard:index", "dashboard:export_csv"):
            r = self.client.get(reverse(url))
            self.assertTrue(r.url.startswith("/cuentas/login/"))
