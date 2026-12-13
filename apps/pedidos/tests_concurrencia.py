"""
Concurrencia de stock (HU-08, HU-10) con hilos y conexiones reales a PostgreSQL.

Usa TransactionTestCase: cada hilo tiene su propia conexión y transacción, así
que los bloqueos de fila se comportan como en producción. Una barrera obliga a
que los dos pedidos lean el mismo estado antes de que cualquiera escriba.
"""

import json
import threading
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.db import connection
from django.test import Client, TransactionTestCase
from django.urls import reverse

from apps.inventario.models import Categoria, Producto

from .models import DetallePedido, Pedido

User = get_user_model()


def en_paralelo(*funciones):
    """Corre cada función en su hilo y devuelve los resultados en orden."""
    resultados = [None] * len(funciones)

    def correr(i, fn):
        try:
            resultados[i] = fn()
        except Exception as exc:  # se inspecciona en el test
            resultados[i] = exc
        finally:
            connection.close()

    hilos = [threading.Thread(target=correr, args=(i, f)) for i, f in enumerate(funciones)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(timeout=30)
    return resultados


class ConcurrenciaStockTest(TransactionTestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.prod = self._producto("Ultima unidad", stock=1)
        self.clientes = [self._usuario(f"c{i}@test.com", "cliente") for i in (1, 2)]
        self.ventas = self._usuario("v@test.com", "ventas")

    def _usuario(self, email, rol):
        return User.objects.create_user(
            email=email, username=email.split("@")[0], password="Test@123", rol=rol
        )

    def _producto(self, nombre, stock):
        return Producto.objects.create(
            nombre=nombre, marca="M", precio=Decimal("10000"),
            stock_actual=stock, stock_minimo=0, categoria=self.cat,
        )

    def _sesion(self, usuario):
        c = Client()
        c.force_login(usuario)
        return c

    def _comprar(self, cliente_http, *productos):
        items = [{"id": p.pk, "precio": "10000", "cantidad": 1} for p in productos]
        r = cliente_http.post(
            reverse("pedidos:checkout"),
            {"carrito_json": json.dumps(items), **{f"tipo_lente_{p.pk}": "neutro" for p in productos}},
        )
        return r["Location"], [str(m) for m in get_messages(r.wsgi_request)]

    def _pedido_pendiente(self, cantidad=1):
        pedido = Pedido.objects.create(usuario=self.clientes[0], total=Decimal("10000"))
        DetallePedido.objects.create(
            pedido=pedido, producto=self.prod, cantidad=cantidad, precio_unitario=Decimal("10000")
        )
        return pedido

    # ── compra simultánea ────────────────────────────────────────────────────

    def test_dos_clientes_no_pueden_comprar_la_ultima_unidad(self):
        barrera = threading.Barrier(2)
        crear_original = Pedido.objects.create

        def crear_despues_de_que_ambos_validaron(*args, **kwargs):
            barrera.wait(timeout=10)
            return crear_original(*args, **kwargs)

        sesiones = [self._sesion(u) for u in self.clientes]
        with patch.object(Pedido.objects, "create", crear_despues_de_que_ambos_validaron):
            resultados = en_paralelo(*[lambda s=s: self._comprar(s, self.prod) for s in sesiones])

        self.prod.refresh_from_db()
        self.assertEqual(self.prod.stock_actual, 0)
        self.assertEqual(Pedido.objects.count(), 1)
        self.assertEqual(DetallePedido.objects.count(), 1)
        ganadores = [r for r in resultados if "/comprobante/" in r[0]]
        perdedores = [r for r in resultados if "/comprobante/" not in r[0]]
        self.assertEqual((len(ganadores), len(perdedores)), (1, 1), resultados)
        # El que pierde recibe un motivo claro, no un error genérico.
        self.assertIn("Stock insuficiente", perdedores[0][1][0])

    def test_instancia_desactualizada_no_puede_descontar(self):
        vieja_a = Producto.objects.get(pk=self.prod.pk)
        vieja_b = Producto.objects.get(pk=self.prod.pk)
        vieja_a.descontar_stock(1)
        with self.assertRaises(ValueError):
            vieja_b.descontar_stock(1)
        self.prod.refresh_from_db()
        self.assertEqual(self.prod.stock_actual, 0)

    def test_el_mismo_producto_repetido_en_el_carrito_no_sobrevende(self):
        destino, mensajes = self._comprar(self._sesion(self.clientes[0]), self.prod, self.prod)
        self.assertNotIn("/comprobante/", destino)
        self.assertIn("Stock insuficiente", mensajes[0])
        self.prod.refresh_from_db()
        self.assertEqual(self.prod.stock_actual, 1)
        self.assertEqual(Pedido.objects.count(), 0)

    def test_carritos_en_orden_inverso_no_se_bloquean_entre_si(self):
        a = self._producto("A", stock=6)
        b = self._producto("B", stock=6)
        s1, s2 = (self._sesion(u) for u in self.clientes)
        barrera = threading.Barrier(2)
        descontar_original = Producto.descontar_stock
        hilo = threading.local()

        def descontar_y_esperar_al_otro(producto, cantidad):
            descontar_original(producto, cantidad)
            if not getattr(hilo, "ya_espero", False):
                hilo.ya_espero = True
                # Sin orden fijo, cada hilo retiene aquí una fila distinta y al
                # seguir se produce el deadlock. Con orden por pk el segundo
                # queda esperando la primera fila y la barrera simplemente vence.
                try:
                    barrera.wait(timeout=2)
                except threading.BrokenBarrierError:
                    pass

        with patch.object(Producto, "descontar_stock", descontar_y_esperar_al_otro):
            resultados = en_paralelo(lambda: self._comprar(s1, a, b), lambda: self._comprar(s2, b, a))

        for destino, mensajes in resultados:
            self.assertIn("/comprobante/", destino, mensajes)
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual((a.stock_actual, b.stock_actual), (4, 4))

    # ── rechazo ──────────────────────────────────────────────────────────────

    def _api(self, sesion, nombre, pedido, datos=None):
        return sesion.post(
            reverse(nombre, kwargs={"pk": pedido.pk}),
            json.dumps(datos or {}),
            content_type="application/json",
        ).status_code

    def test_dos_rechazos_simultaneos_reponen_una_sola_vez(self):
        self.prod.stock_actual = 0
        self.prod.save()
        pedido = self._pedido_pendiente()
        sesiones = [self._sesion(self.ventas), self._sesion(self.ventas)]
        barrera = threading.Barrier(2)

        def rechazar(s):
            barrera.wait(timeout=10)
            return self._api(s, "pedido-rechazar", pedido, {"motivo": "x"})

        codigos = en_paralelo(*[lambda s=s: rechazar(s) for s in sesiones])
        self.assertEqual(sorted(codigos), [200, 400])
        self.prod.refresh_from_db()
        self.assertEqual(self.prod.stock_actual, 1)

    def test_validar_mientras_se_rechaza_no_revive_el_pedido(self):
        """Mientras la validación tiene la fila bloqueada, el rechazo espera y no la pisa."""
        self.prod.stock_actual = 0
        self.prod.save()
        pedido = self._pedido_pendiente()
        sesion_validar = self._sesion(self.ventas)
        sesion_rechazar = self._sesion(self.ventas)
        validacion_leyo = threading.Event()
        rechazo_termino = threading.Event()
        requiere_sena_original = Pedido.requiere_sena

        def requiere_sena_lenta(p):
            # Se evalúa justo después de que "validar" leyó el estado: pausa ahí.
            if threading.current_thread().name == "validar":
                validacion_leyo.set()
                rechazo_termino.wait(timeout=3)
            return requiere_sena_original.fget(p)

        def validar():
            threading.current_thread().name = "validar"
            return self._api(sesion_validar, "pedido-validar", pedido)

        def rechazar():
            validacion_leyo.wait(timeout=10)
            codigo = self._api(sesion_rechazar, "pedido-rechazar", pedido, {"motivo": "x"})
            rechazo_termino.set()
            return codigo

        with patch.object(Pedido, "requiere_sena", property(requiere_sena_lenta)):
            codigo_validar, codigo_rechazar = en_paralelo(validar, rechazar)

        pedido.refresh_from_db()
        self.prod.refresh_from_db()
        self.assertEqual((codigo_validar, codigo_rechazar), (200, 400))
        self.assertEqual(pedido.estado, Pedido.Estado.EN_PROCESO)
        self.assertEqual(self.prod.stock_actual, 0)
