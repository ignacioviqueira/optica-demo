import datetime
import io
import json
import os
import re
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.test import Client, TestCase, override_settings, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from apps.inventario.models import Categoria, Producto

from .models import DetallePedido, Pedido, Receta

User = get_user_model()


def make_user(email="u@test.com", rol="cliente"):
    return User.objects.create_user(
        email=email, username=email.split("@")[0], password="Test@123", rol=rol
    )


def make_categoria():
    return Categoria.objects.create(nombre="Cat Test")


def make_producto(cat, stock=10):
    return Producto.objects.create(
        nombre="Prod Test",
        marca="Marca Test",
        precio=Decimal("10000.00"),
        stock_actual=stock,
        stock_minimo=3,
        categoria=cat,
    )


def make_png_file(nombre="receta.png"):
    """PNG mínimo válido (1×1 px) para tests que suben receta_imagen."""
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
        b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    return SimpleUploadedFile(nombre, png_bytes, content_type="image/png")


def poner_lente(pedido, tipo):
    """Deja el pedido con un solo renglón, del tipo de lente dado."""
    pedido.detalles.all().delete()
    DetallePedido.objects.create(
        pedido=pedido,
        producto=Producto.objects.first()
        or make_producto(Categoria.objects.first() or make_categoria()),
        cantidad=1,
        precio_unitario=pedido.total,
        tipo_lente=tipo,
    )


def make_pedido(tipo_lente, **campos):
    pedido = Pedido.objects.create(**campos)
    poner_lente(pedido, tipo_lente)
    return pedido


# ── Modelo Receta ─────────────────────────────────────────────────────────────


class RecetaTest(TestCase):
    def test_str_contiene_usuario_y_fecha(self):
        user = make_user()
        receta = Receta.objects.create(
            usuario=user,
            esfera_od=Decimal("-2.50"),
            cilindro_od=Decimal("-0.75"),
            eje_od=170,
            dnp=Decimal("64.00"),
            fecha_emision=datetime.date(2025, 1, 15),
        )
        self.assertIn(str(user), str(receta))
        self.assertIn("2025", str(receta))


# ── Modelo Pedido — máquina de estados ───────────────────────────────────────


class PedidoTest(TestCase):
    def setUp(self):
        self.user = make_user()

    def test_estado_default_es_pendiente_validacion(self):
        pedido = Pedido.objects.create(usuario=self.user, total=Decimal("10000.00"))
        self.assertEqual(pedido.estado, Pedido.Estado.PENDIENTE_VALIDACION)

    def test_transicion_a_en_proceso(self):
        pedido = Pedido.objects.create(usuario=self.user, total=Decimal("10000.00"))
        pedido.estado = Pedido.Estado.EN_PROCESO
        pedido.save()
        pedido.refresh_from_db()
        self.assertEqual(pedido.estado, Pedido.Estado.EN_PROCESO)

    def test_transicion_a_rechazado_guarda_motivo(self):
        pedido = Pedido.objects.create(usuario=self.user, total=Decimal("10000.00"))
        pedido.estado = Pedido.Estado.RECHAZADO
        pedido.motivo_rechazo = "Receta vencida"
        pedido.save()
        pedido.refresh_from_db()
        self.assertEqual(pedido.motivo_rechazo, "Receta vencida")

    def test_transicion_a_listo_retirar(self):
        pedido = Pedido.objects.create(
            usuario=self.user, total=Decimal("10000.00"), estado=Pedido.Estado.EN_PROCESO
        )
        pedido.estado = Pedido.Estado.LISTO_RETIRAR
        pedido.save()
        pedido.refresh_from_db()
        self.assertEqual(pedido.estado, Pedido.Estado.LISTO_RETIRAR)

    def test_transicion_a_entregado(self):
        pedido = Pedido.objects.create(
            usuario=self.user, total=Decimal("10000.00"), estado=Pedido.Estado.LISTO_RETIRAR
        )
        pedido.estado = Pedido.Estado.ENTREGADO
        pedido.save()
        pedido.refresh_from_db()
        self.assertEqual(pedido.estado, Pedido.Estado.ENTREGADO)


# ── Modelo DetallePedido ──────────────────────────────────────────────────────


class DetallePedidoTest(TestCase):
    def setUp(self):
        self.user = make_user("d@test.com")
        cat = make_categoria()
        self.prod = make_producto(cat)
        self.pedido = Pedido.objects.create(usuario=self.user, total=Decimal("20000.00"))

    def test_subtotal_calcula_correctamente(self):
        detalle = DetallePedido.objects.create(
            pedido=self.pedido,
            producto=self.prod,
            cantidad=2,
            precio_unitario=Decimal("10000.00"),
        )
        self.assertEqual(detalle.subtotal, Decimal("20000.00"))

    def test_subtotal_con_cantidad_uno(self):
        detalle = DetallePedido.objects.create(
            pedido=self.pedido,
            producto=self.prod,
            cantidad=1,
            precio_unitario=Decimal("38000.00"),
        )
        self.assertEqual(detalle.subtotal, Decimal("38000.00"))


# ── Checkout view ─────────────────────────────────────────────────────────────


class CheckoutViewTest(TestCase):
    def setUp(self):
        self.cat = make_categoria()
        self.prod = make_producto(self.cat, stock=10)
        self.cliente = make_user("cli@test.com", "cliente")
        self.ventas = make_user("v@test.com", "ventas")
        self.c = Client()

    def _post_checkout(self, user, items, tipo_lente="filtro_azul", extra=None):
        self.c.force_login(user)
        data = {"carrito_json": json.dumps(items)}
        data.update({f"tipo_lente_{item['id']}": tipo_lente for item in items})
        if extra:
            data.update(extra)
        return self.c.post(reverse("pedidos:checkout"), data)

    def test_checkout_get_muestra_retencion_configurada(self):
        """El texto de consentimiento refleja RECETAS_RETENCION_MESES, no un literal fijo."""
        self.c.force_login(self.cliente)
        with override_settings(RECETAS_RETENCION_MESES=7):
            r = self.c.get(reverse("pedidos:checkout"))
        self.assertContains(r, "Se conservará durante 7 meses desde la entrega")

    def test_consentimiento_no_es_obligatorio_en_el_html_oculto(self):
        """
        La casilla vive en un bloque oculto salvo "Con receta": si el HTML la trae con
        `required`, el navegador no envía ningún otro tipo de pedido. Lo activa el JS.
        """
        self.c.force_login(self.cliente)
        html = self.c.get(reverse("pedidos:checkout")).content.decode()
        casilla = re.search(r'<input[^>]*name="consentimiento_receta"[^>]*>', html).group(0)
        self.assertNotIn("required", casilla)
        self.assertIn('getElementById("consentimiento_receta").required', html)

    def test_checkout_crea_pedido_y_detalles(self):
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 2}]
        r = self._post_checkout(self.cliente, items)
        self.assertEqual(r.status_code, 302)
        pedido = Pedido.objects.filter(usuario=self.cliente).first()
        self.assertIsNotNone(pedido)
        self.assertEqual(pedido.total, Decimal("20000.00"))
        self.assertEqual(pedido.detalles.count(), 1)
        self.assertEqual(pedido.detalles.first().cantidad, 2)

    def test_checkout_descuenta_stock(self):
        stock_antes = self.prod.stock_actual
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 3}]
        self._post_checkout(self.cliente, items)
        self.prod.refresh_from_db()
        self.assertEqual(self.prod.stock_actual, stock_antes - 3)

    def test_checkout_stock_insuficiente_redirige_con_error(self):
        prod_sin_stock = make_producto(self.cat, stock=1)
        items = [{"id": prod_sin_stock.pk, "nombre": "X", "precio": "10000", "cantidad": 5}]
        r = self._post_checkout(self.cliente, items)
        self.assertRedirects(r, reverse("pedidos:checkout"))
        self.assertEqual(Pedido.objects.filter(usuario=self.cliente).count(), 0)

    def test_checkout_carrito_vacio_redirige(self):
        r = self._post_checkout(self.cliente, [])
        self.assertRedirects(r, reverse("pedidos:checkout"))

    def test_checkout_rol_ventas_redirige(self):
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        r = self._post_checkout(self.ventas, items)
        self.assertRedirects(r, reverse("catalogo:index"))

    def test_checkout_rol_gerencia_redirige(self):
        gerencia = make_user("ger@test.com", "gerencia")
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        r = self._post_checkout(gerencia, items)
        self.assertRedirects(r, reverse("catalogo:index"))

    def test_checkout_no_autenticado_redirige_login(self):
        r = self.c.post(
            reverse("pedidos:checkout"),
            {"carrito_json": json.dumps([{"id": self.prod.pk, "precio": "10000", "cantidad": 1}])},
        )
        self.assertEqual(r.status_code, 302)
        self.assertIn("/cuentas/login/", r["Location"])

    def test_checkout_redirige_a_comprobante(self):
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        r = self._post_checkout(self.cliente, items)
        self.assertEqual(r.status_code, 302)
        pedido = Pedido.objects.filter(usuario=self.cliente).first()
        self.assertIn(f"/pedidos/comprobante/{pedido.pk}/", r["Location"])

    def test_checkout_con_receta_crea_receta_y_vincula(self):
        self.c.force_login(self.cliente)
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        r = self.c.post(
            reverse("pedidos:checkout"),
            {
                "carrito_json": json.dumps(items),
                f"tipo_lente_{self.prod.pk}": "con_receta",
                "consentimiento_receta": "on",
                "esfera_od": "-2.50",
                "cilindro_od": "-0.75",
                "eje_od": "170",
                "esfera_oi": "-2.25",
                "cilindro_oi": "-0.50",
                "eje_oi": "175",
                "dnp": "64",
                "fecha_emision": "2025-01-15",
            },
        )
        self.assertEqual(r.status_code, 302)
        pedido = Pedido.objects.filter(usuario=self.cliente).first()
        self.assertIsNotNone(pedido)
        self.assertIsNotNone(pedido.receta)
        self.assertEqual(pedido.receta.esfera_od, Decimal("-2.50"))
        self.assertEqual(pedido.receta.eje_od, 170)
        self.assertEqual(pedido.receta.esfera_oi, Decimal("-2.25"))
        self.assertEqual(pedido.receta.cilindro_oi, Decimal("-0.50"))
        self.assertEqual(pedido.receta.eje_oi, 175)
        self.assertTrue(pedido.receta.tiene_oi)
        self.assertEqual(pedido.receta.usuario, self.cliente)
        self.assertIsNotNone(pedido.consentimiento_receta_en)

    def test_checkout_receta_parcial_redirige_con_error(self):
        self.c.force_login(self.cliente)
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        r = self.c.post(
            reverse("pedidos:checkout"),
            {
                "carrito_json": json.dumps(items),
                f"tipo_lente_{self.prod.pk}": "con_receta",
                "esfera_od": "-2.50",
                # falta el resto de campos
            },
        )
        self.assertRedirects(r, reverse("pedidos:checkout"))
        self.assertEqual(Pedido.objects.filter(usuario=self.cliente).count(), 0)

    def test_checkout_receta_imagen_invalida_rechaza_pedido(self):
        """Subir un archivo no permitido (ej: .md) debe rechazar el pedido sin descontar stock."""
        self.c.force_login(self.cliente)
        stock_antes = self.prod.stock_actual
        archivo_invalido = SimpleUploadedFile("receta.md", b"# receta", content_type="text/plain")
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        r = self.c.post(
            reverse("pedidos:checkout"),
            {
                "carrito_json": json.dumps(items),
                f"tipo_lente_{self.prod.pk}": "con_receta",
                "receta_imagen": archivo_invalido,
            },
        )
        self.assertRedirects(r, reverse("pedidos:checkout"))
        self.assertEqual(Pedido.objects.filter(usuario=self.cliente).count(), 0)
        self.prod.refresh_from_db()
        self.assertEqual(self.prod.stock_actual, stock_antes)

    def test_checkout_receta_imagen_valida_crea_pedido(self):
        """Subir un PNG válido con tipo_lente=con_receta debe crear el pedido y vincular la imagen."""
        self.c.force_login(self.cliente)
        # PNG mínimo válido (1×1 px)
        png_bytes = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
            b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        archivo_valido = SimpleUploadedFile("receta.png", png_bytes, content_type="image/png")
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        r = self.c.post(
            reverse("pedidos:checkout"),
            {
                "carrito_json": json.dumps(items),
                f"tipo_lente_{self.prod.pk}": "con_receta",
                "consentimiento_receta": "on",
                "receta_imagen": archivo_valido,
            },
        )
        self.assertEqual(r.status_code, 302)
        pedido = Pedido.objects.filter(usuario=self.cliente).first()
        self.assertIsNotNone(pedido)
        self.assertTrue(bool(pedido.receta_imagen))
        pedido.receta_imagen.delete(save=False)

    def test_checkout_sin_tipo_lente_redirige(self):
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        self.c.force_login(self.cliente)
        r = self.c.post(reverse("pedidos:checkout"), {"carrito_json": json.dumps(items)})
        self.assertRedirects(r, reverse("pedidos:checkout"))
        self.assertEqual(Pedido.objects.filter(usuario=self.cliente).count(), 0)

    def test_checkout_tipo_lente_invalido_redirige(self):
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        self.c.force_login(self.cliente)
        r = self.c.post(
            reverse("pedidos:checkout"),
            {
                "carrito_json": json.dumps(items),
                f"tipo_lente_{self.prod.pk}": "invalido_xyz",
            },
        )
        self.assertRedirects(r, reverse("pedidos:checkout"))
        self.assertEqual(Pedido.objects.filter(usuario=self.cliente).count(), 0)

    def test_checkout_con_receta_sin_datos_ni_imagen_redirige(self):
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        self.c.force_login(self.cliente)
        r = self.c.post(
            reverse("pedidos:checkout"),
            {
                "carrito_json": json.dumps(items),
                f"tipo_lente_{self.prod.pk}": "con_receta",
            },
        )
        self.assertRedirects(r, reverse("pedidos:checkout"))
        self.assertEqual(Pedido.objects.filter(usuario=self.cliente).count(), 0)

    def test_checkout_filtro_azul_sin_receta_crea_pedido(self):
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        r = self._post_checkout(self.cliente, items, tipo_lente="filtro_azul")
        self.assertEqual(r.status_code, 302)
        pedido = Pedido.objects.filter(usuario=self.cliente).first()
        self.assertIsNotNone(pedido)
        self.assertEqual(pedido.detalles.get().tipo_lente, "filtro_azul")
        self.assertIsNone(pedido.receta)

    def test_checkout_tipo_lente_guardado_en_pedido(self):
        for tipo in ("neutro", "recambio", "filtro_azul"):
            items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
            r = self._post_checkout(self.cliente, items, tipo_lente=tipo)
            self.assertEqual(r.status_code, 302)
            pedido = Pedido.objects.filter(usuario=self.cliente).order_by("-pk").first()
            self.assertEqual(pedido.detalles.get().tipo_lente, tipo)

    def test_lentes_de_descanso_ya_no_se_puede_pedir(self):
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        r = self._post_checkout(self.cliente, items, tipo_lente="descanso")
        self.assertRedirects(r, reverse("pedidos:checkout"), fetch_redirect_response=False)
        self.assertFalse(Pedido.objects.filter(usuario=self.cliente).exists())

    def test_el_checkout_ofrece_los_tipos_coherentes_con_la_ley(self):
        self.c.force_login(self.cliente)
        r = self.c.get(reverse("pedidos:checkout"))
        self.assertEqual(
            re.findall(r'<option value="(\w+)"', r.content.decode()),
            ["con_receta", "filtro_azul", "recambio", "neutro"],
        )
        self.assertContains(
            r,
            "cambiás solo el armazón: se colocan tus cristales actuales, sin nueva graduación.",
        )
        for texto in ("descanso", "traé tu receta"):
            self.assertNotContains(r, texto)

    def test_checkout_tipo_lente_con_receta_guardado(self):
        self.c.force_login(self.cliente)
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        r = self.c.post(
            reverse("pedidos:checkout"),
            {
                "carrito_json": json.dumps(items),
                f"tipo_lente_{self.prod.pk}": "con_receta",
                "consentimiento_receta": "on",
                "esfera_od": "-1.00",
                "cilindro_od": "0.00",
                "eje_od": "90",
                "esfera_oi": "-1.25",
                "cilindro_oi": "0.00",
                "eje_oi": "85",
                "dnp": "62",
                "fecha_emision": "2025-06-01",
            },
        )
        self.assertEqual(r.status_code, 302)
        pedido = Pedido.objects.filter(usuario=self.cliente).first()
        self.assertIsNotNone(pedido)
        self.assertEqual(pedido.detalles.get().tipo_lente, "con_receta")
        self.assertIsNotNone(pedido.receta)

    def test_checkout_oi_incompleto_redirige_con_error(self):
        """OD completo + OI parcial (falta cilindro_oi) → error, sin pedido."""
        self.c.force_login(self.cliente)
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        r = self.c.post(
            reverse("pedidos:checkout"),
            {
                "carrito_json": json.dumps(items),
                f"tipo_lente_{self.prod.pk}": "con_receta",
                "esfera_od": "-2.50",
                "cilindro_od": "-0.75",
                "eje_od": "170",
                "esfera_oi": "-2.25",
                # falta cilindro_oi y eje_oi
                "dnp": "64",
                "fecha_emision": "2025-01-15",
            },
        )
        self.assertRedirects(r, reverse("pedidos:checkout"))
        self.assertEqual(Pedido.objects.filter(usuario=self.cliente).count(), 0)

    def test_checkout_eje_oi_fuera_de_rango_rechaza(self):
        """eje_oi > 180 → error."""
        self.c.force_login(self.cliente)
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        r = self.c.post(
            reverse("pedidos:checkout"),
            {
                "carrito_json": json.dumps(items),
                f"tipo_lente_{self.prod.pk}": "con_receta",
                "esfera_od": "-2.50",
                "cilindro_od": "-0.75",
                "eje_od": "170",
                "esfera_oi": "-2.25",
                "cilindro_oi": "-0.50",
                "eje_oi": "200",  # inválido
                "dnp": "64",
                "fecha_emision": "2025-01-15",
            },
        )
        self.assertRedirects(r, reverse("pedidos:checkout"))
        self.assertEqual(Pedido.objects.filter(usuario=self.cliente).count(), 0)

    def test_receta_tiene_oi_property(self):
        """Receta con campos OI → tiene_oi True; sin ellos (o parcial) → False."""
        from apps.pedidos.models import Receta

        user = make_user("tienoi@test.com")
        r_con = Receta.objects.create(
            usuario=user,
            esfera_od=Decimal("-1.00"),
            cilindro_od=Decimal("0.00"),
            eje_od=90,
            esfera_oi=Decimal("-1.25"),
            cilindro_oi=Decimal("0.00"),
            eje_oi=85,
            dnp=Decimal("64"),
            fecha_emision="2025-01-01",
        )
        r_sin = Receta.objects.create(
            usuario=user,
            esfera_od=Decimal("-1.00"),
            cilindro_od=Decimal("0.00"),
            eje_od=90,
            dnp=Decimal("64"),
            fecha_emision="2025-01-01",
        )
        r_parcial = Receta.objects.create(
            usuario=user,
            esfera_od=Decimal("-1.00"),
            cilindro_od=Decimal("0.00"),
            eje_od=90,
            esfera_oi=Decimal("-1.25"),  # cilindro_oi y eje_oi nulos
            dnp=Decimal("64"),
            fecha_emision="2025-01-01",
        )
        self.assertTrue(r_con.tiene_oi)
        self.assertFalse(r_sin.tiene_oi)
        self.assertFalse(r_parcial.tiene_oi)

    def test_checkout_od_completo_oi_ausente_redirige(self):
        """OD completo + OI enteramente vacío → error (campos OI requeridos con datos)."""
        self.c.force_login(self.cliente)
        items = [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
        r = self.c.post(
            reverse("pedidos:checkout"),
            {
                "carrito_json": json.dumps(items),
                f"tipo_lente_{self.prod.pk}": "con_receta",
                "esfera_od": "-2.50",
                "cilindro_od": "-0.75",
                "eje_od": "170",
                # OI vacío
                "dnp": "64",
                "fecha_emision": "2025-01-15",
            },
        )
        self.assertRedirects(r, reverse("pedidos:checkout"))
        self.assertEqual(Pedido.objects.filter(usuario=self.cliente).count(), 0)


# ── Propiedades de seña ────────────────────────────────────────────────────────


class PedidoSenaTest(TestCase):
    def setUp(self):
        self.user = make_user("sena_u@test.com")

    def test_requiere_sena_para_con_receta(self):
        p = make_pedido(
            usuario=self.user,
            total=Decimal("100000.00"),
            tipo_lente=Pedido.TipoLente.CON_RECETA,
        )
        self.assertTrue(p.requiere_sena)

    def test_no_requiere_sena_para_filtro_azul(self):
        p = make_pedido(
            usuario=self.user,
            total=Decimal("100000.00"),
            tipo_lente=Pedido.TipoLente.FILTRO_AZUL,
        )
        self.assertFalse(p.requiere_sena)

    def test_sena_monto_40_pct_redondeado(self):
        p = make_pedido(
            usuario=self.user,
            total=Decimal("100000.00"),
            tipo_lente=Pedido.TipoLente.CON_RECETA,
        )
        self.assertEqual(p.sena_monto, Decimal("40000"))

    def test_sena_monto_cero_sin_receta(self):
        p = make_pedido(
            usuario=self.user,
            total=Decimal("100000.00"),
            tipo_lente=Pedido.TipoLente.NEUTRO,
        )
        self.assertEqual(p.sena_monto, Decimal("0"))

    def test_saldo_es_total_menos_sena(self):
        p = make_pedido(
            usuario=self.user,
            total=Decimal("100000.00"),
            tipo_lente=Pedido.TipoLente.CON_RECETA,
        )
        self.assertEqual(p.saldo, Decimal("60000"))


class SenaPorcentajeTest(TestCase):
    """El texto y el monto de la seña salen de la misma constante."""

    def test_cambiar_el_porcentaje_actualiza_texto_y_monto(self):
        cliente = make_user("sena_pct@test.com", "cliente")
        ventas = make_user("sena_pct_v@test.com", "ventas")
        pedido = make_pedido(
            usuario=cliente, total=Decimal("100000.00"), tipo_lente=Pedido.TipoLente.CON_RECETA
        )
        comprobante = reverse("pedidos:comprobante", args=[pedido.pk])
        detalle = reverse("pedidos:pedido_detalle", args=[pedido.pk])

        with patch("apps.pedidos.models._SENA_PORCENTAJE", Decimal("0.25")):
            self.assertEqual(pedido.sena_monto, Decimal("25000"))

            self.client.force_login(cliente)
            r = self.client.get(reverse("pedidos:checkout"))
            self.assertContains(r, "Seña en efectivo requerida (25%)")
            self.assertContains(r, "la seña es el 25% del total")
            r = self.client.get(comprobante)
            self.assertContains(r, "Seña (25%) en el local")
            self.assertContains(r, "Seña (25%) — efectivo en el local")
            self.assertContains(r, "25.000")
            self.assertNotContains(r, "40%")

            self.client.force_login(ventas)
            r = self.client.get(detalle)
            self.assertContains(r, "Monto (25% del total)")
            self.assertContains(r, "25.000")


# ── API Validar / Rechazar / Listo ────────────────────────────────────────────


class TransicionesPedidoAPITest(TestCase):
    def setUp(self):
        self.cat = make_categoria()
        self.prod = make_producto(self.cat)
        self.cliente = make_user("cli2@test.com", "cliente")
        self.ventas = make_user("ven@test.com", "ventas")
        self.gerencia = make_user("ger@test.com", "gerencia")
        self.c = Client()
        self.pedido = Pedido.objects.create(usuario=self.cliente, total=Decimal("10000.00"))

    def _post(self, user, url_name, pk, body=None):
        self.c.force_login(user)
        return self.c.post(
            reverse(f"pedido-{url_name}", kwargs={"pk": pk}),
            json.dumps(body or {}),
            content_type="application/json",
        )

    def test_validar_cambia_estado_a_en_proceso(self):
        r = self._post(self.ventas, "validar", self.pedido.pk)
        self.assertEqual(r.status_code, 200)
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.estado, Pedido.Estado.EN_PROCESO)

    def test_gerencia_puede_validar(self):
        r = self._post(self.gerencia, "validar", self.pedido.pk)
        self.assertEqual(r.status_code, 200)
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.estado, Pedido.Estado.EN_PROCESO)

    def test_gerencia_puede_rechazar(self):
        r = self._post(self.gerencia, "rechazar", self.pedido.pk, {"motivo": "Receta inválida"})
        self.assertEqual(r.status_code, 200)
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.estado, Pedido.Estado.RECHAZADO)

    def test_validar_solo_ventas_o_gerencia(self):
        r = self._post(self.cliente, "validar", self.pedido.pk)
        self.assertEqual(r.status_code, 403)

    def test_validar_no_pendiente_devuelve_400(self):
        self.pedido.estado = Pedido.Estado.EN_PROCESO
        self.pedido.save()
        r = self._post(self.ventas, "validar", self.pedido.pk)
        self.assertEqual(r.status_code, 400)

    def test_rechazar_cambia_estado_y_guarda_motivo(self):
        r = self._post(self.ventas, "rechazar", self.pedido.pk, {"motivo": "Receta ilegible"})
        self.assertEqual(r.status_code, 200)
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.estado, Pedido.Estado.RECHAZADO)
        self.assertEqual(self.pedido.motivo_rechazo, "Receta ilegible")

    def test_rechazar_sin_motivo_devuelve_400(self):
        r = self._post(self.ventas, "rechazar", self.pedido.pk, {"motivo": ""})
        self.assertEqual(r.status_code, 400)
        self.pedido.refresh_from_db()
        self.assertNotEqual(self.pedido.estado, Pedido.Estado.RECHAZADO)

    def test_rechazar_solo_ventas_o_gerencia(self):
        r = self._post(self.cliente, "rechazar", self.pedido.pk, {"motivo": "test"})
        self.assertEqual(r.status_code, 403)

    def test_listo_solo_gerencia(self):
        self.pedido.estado = Pedido.Estado.EN_PROCESO
        self.pedido.save()
        r = self._post(self.ventas, "listo", self.pedido.pk)
        self.assertEqual(r.status_code, 403)
        r2 = self._post(self.gerencia, "listo", self.pedido.pk)
        self.assertEqual(r2.status_code, 200)
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.estado, Pedido.Estado.LISTO_RETIRAR)

    def test_listo_requiere_en_proceso(self):
        r = self._post(self.gerencia, "listo", self.pedido.pk)
        self.assertEqual(r.status_code, 400)

    def test_entregado_cambia_estado(self):
        self.pedido.estado = Pedido.Estado.LISTO_RETIRAR
        self.pedido.save()
        r = self._post(self.ventas, "entregado", self.pedido.pk)
        self.assertEqual(r.status_code, 200)
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.estado, Pedido.Estado.ENTREGADO)

    def test_entregado_gerencia_puede(self):
        self.pedido.estado = Pedido.Estado.LISTO_RETIRAR
        self.pedido.save()
        r = self._post(self.gerencia, "entregado", self.pedido.pk)
        self.assertEqual(r.status_code, 200)
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.estado, Pedido.Estado.ENTREGADO)

    def test_entregado_requiere_listo_retirar(self):
        r = self._post(self.ventas, "entregado", self.pedido.pk)
        self.assertEqual(r.status_code, 400)

    def test_entregado_solo_ventas_o_gerencia(self):
        self.pedido.estado = Pedido.Estado.LISTO_RETIRAR
        self.pedido.save()
        r = self._post(self.cliente, "entregado", self.pedido.pk)
        self.assertEqual(r.status_code, 403)

    def test_validar_con_receta_sin_sena_devuelve_400(self):
        poner_lente(self.pedido, Pedido.TipoLente.CON_RECETA)
        self.pedido.sena_pagada = False
        self.pedido.save()
        r = self._post(self.ventas, "validar", self.pedido.pk)
        self.assertEqual(r.status_code, 400)
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.estado, Pedido.Estado.PENDIENTE_VALIDACION)

    def test_validar_con_receta_con_sena_ok(self):
        poner_lente(self.pedido, Pedido.TipoLente.CON_RECETA)
        self.pedido.receta = Receta.objects.create(
            usuario=self.cliente,
            esfera_od=Decimal("-2.00"),
            cilindro_od=Decimal("-0.50"),
            eje_od=90,
            dnp=Decimal("62.00"),
            fecha_emision=datetime.date(2025, 1, 1),
        )
        self.pedido.sena_pagada = True
        self.pedido.save()
        r = self._post(self.ventas, "validar", self.pedido.pk)
        self.assertEqual(r.status_code, 200)
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.estado, Pedido.Estado.EN_PROCESO)

    def test_validar_sin_receta_no_requiere_sena(self):
        poner_lente(self.pedido, Pedido.TipoLente.FILTRO_AZUL)
        self.pedido.sena_pagada = False
        self.pedido.save()
        r = self._post(self.ventas, "validar", self.pedido.pk)
        self.assertEqual(r.status_code, 200)
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.estado, Pedido.Estado.EN_PROCESO)

    @patch("apps.pedidos.views.notificar_pedido_validado")
    @patch("apps.pedidos.models.Pedido.save", side_effect=RuntimeError("DB error"))
    def test_webhook_no_se_llama_si_pedido_save_falla(self, mock_save, mock_notify):
        # raise_request_exception=False → devuelve 500 en vez de re-lanzar la excepción
        c = Client(raise_request_exception=False)
        c.force_login(self.ventas)
        c.post(
            reverse("pedido-validar", kwargs={"pk": self.pedido.pk}),
            json.dumps({}),
            content_type="application/json",
        )
        mock_notify.assert_not_called()


# ── API RegistrarSeña ─────────────────────────────────────────────────────────


class RegistrarSenaAPITest(TestCase):
    def setUp(self):
        self.cat = make_categoria()
        self.prod = make_producto(self.cat)
        self.cliente = make_user("sena_cli@test.com", "cliente")
        self.ventas = make_user("sena_ven@test.com", "ventas")
        self.c = Client()
        self.pedido = make_pedido(
            usuario=self.cliente,
            total=Decimal("100000.00"),
            tipo_lente=Pedido.TipoLente.CON_RECETA,
        )

    def _post_sena(self, user):
        self.c.force_login(user)
        return self.c.post(
            reverse("pedido-sena", kwargs={"pk": self.pedido.pk}),
            json.dumps({}),
            content_type="application/json",
        )

    def test_registrar_sena_ok(self):
        r = self._post_sena(self.ventas)
        self.assertEqual(r.status_code, 200)
        self.pedido.refresh_from_db()
        self.assertTrue(self.pedido.sena_pagada)
        self.assertIsNotNone(self.pedido.sena_pagada_en)

    def test_registrar_sena_ya_registrada_400(self):
        self.pedido.sena_pagada = True
        self.pedido.save()
        r = self._post_sena(self.ventas)
        self.assertEqual(r.status_code, 400)

    def test_registrar_sena_sin_receta_400(self):
        poner_lente(self.pedido, Pedido.TipoLente.FILTRO_AZUL)
        self.pedido.save()
        r = self._post_sena(self.ventas)
        self.assertEqual(r.status_code, 400)

    def test_registrar_sena_solo_ventas_o_gerencia(self):
        r = self._post_sena(self.cliente)
        self.assertEqual(r.status_code, 403)

    def test_registrar_sena_pedido_rechazado_400(self):
        self.pedido.estado = Pedido.Estado.RECHAZADO
        self.pedido.save()
        r = self._post_sena(self.ventas)
        self.assertEqual(r.status_code, 400)
        self.pedido.refresh_from_db()
        self.assertFalse(self.pedido.sena_pagada)


# ── PDF de orden de trabajo ───────────────────────────────────────────────────


class OrdenTrabajoPDFTest(TestCase):
    def setUp(self):
        self.cat = make_categoria()
        self.prod = make_producto(self.cat)
        self.cliente = make_user("cpdf@test.com", "cliente")
        self.gerencia = make_user("gpdf@test.com", "gerencia")
        self.ventas = make_user("vpdf@test.com", "ventas")
        self.c = Client()
        self.pedido = Pedido.objects.create(
            usuario=self.cliente,
            total=Decimal("10000.00"),
            estado=Pedido.Estado.EN_PROCESO,
        )
        DetallePedido.objects.create(
            pedido=self.pedido,
            producto=self.prod,
            cantidad=1,
            precio_unitario=Decimal("10000.00"),
        )

    def test_pdf_devuelve_content_type_pdf(self):
        self.c.force_login(self.gerencia)
        r = self.c.get(reverse("pedidos:orden_trabajo_pdf", kwargs={"pedido_id": self.pedido.pk}))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")

    def test_pdf_solo_gerencia(self):
        self.c.force_login(self.ventas)
        r = self.c.get(reverse("pedidos:orden_trabajo_pdf", kwargs={"pedido_id": self.pedido.pk}))
        self.assertEqual(r.status_code, 403)

    def test_pdf_inicia_con_bytes_pdf(self):
        self.c.force_login(self.gerencia)
        r = self.c.get(reverse("pedidos:orden_trabajo_pdf", kwargs={"pedido_id": self.pedido.pk}))
        self.assertTrue(r.content.startswith(b"%PDF"))


# ── Historial ─────────────────────────────────────────────────────────────────


class HistorialTest(TestCase):
    def setUp(self):
        self.cliente = make_user("hcli@test.com", "cliente")
        self.otro_cliente = make_user("hother@test.com", "cliente")
        self.gerencia = make_user("hger@test.com", "gerencia")
        self.c = Client()
        self.p1 = Pedido.objects.create(usuario=self.cliente, total=Decimal("5000.00"))
        self.p2 = Pedido.objects.create(usuario=self.otro_cliente, total=Decimal("8000.00"))

    def test_cliente_solo_ve_sus_pedidos(self):
        self.c.force_login(self.cliente)
        r = self.c.get(reverse("pedidos:historial"))
        self.assertEqual(r.status_code, 200)
        pedidos = list(r.context["pedidos"])
        self.assertIn(self.p1, pedidos)
        self.assertNotIn(self.p2, pedidos)

    def test_gerencia_ve_todos_los_pedidos(self):
        self.c.force_login(self.gerencia)
        r = self.c.get(reverse("pedidos:historial"))
        self.assertEqual(r.status_code, 200)
        pedidos = list(r.context["pedidos"])
        self.assertIn(self.p1, pedidos)
        self.assertIn(self.p2, pedidos)

    def test_gerencia_puede_buscar_por_email(self):
        self.c.force_login(self.gerencia)
        r = self.c.get(reverse("pedidos:historial") + "?q=hother")
        pedidos = list(r.context["pedidos"])
        self.assertIn(self.p2, pedidos)
        self.assertNotIn(self.p1, pedidos)

    def test_historial_requiere_autenticacion(self):
        r = self.c.get(reverse("pedidos:historial"))
        self.assertEqual(r.status_code, 302)
        self.assertIn("/cuentas/login/", r["Location"])

    def test_historial_ventas_no_tiene_acceso(self):
        ventas = make_user("hven@test.com", "ventas")
        self.c.force_login(ventas)
        r = self.c.get(reverse("pedidos:historial"))
        self.assertEqual(r.status_code, 403)


# ── Reposición de stock al rechazar ──────────────────────────────────────────


class RechazarReponerStockTest(TestCase):
    def setUp(self):
        self.cat = make_categoria()
        self.ventas = make_user("rstk_ven@test.com", "ventas")
        self.cliente = make_user("rstk_cli@test.com", "cliente")
        self.c = Client()

    def test_rechazar_repone_stock_de_cada_producto(self):
        prod_a = make_producto(self.cat, stock=10)
        prod_b = Producto.objects.create(
            nombre="Prod B",
            marca="M",
            precio=Decimal("5000"),
            stock_actual=6,
            stock_minimo=2,
            categoria=self.cat,
        )
        pedido = Pedido.objects.create(usuario=self.cliente, total=Decimal("25000.00"))
        DetallePedido.objects.create(
            pedido=pedido, producto=prod_a, cantidad=3, precio_unitario=Decimal("10000")
        )
        DetallePedido.objects.create(
            pedido=pedido, producto=prod_b, cantidad=2, precio_unitario=Decimal("5000")
        )
        # Simular que el checkout ya descontó stock
        prod_a.descontar_stock(3)  # stock_actual → 7
        prod_b.descontar_stock(2)  # stock_actual → 4

        self.c.force_login(self.ventas)
        r = self.c.post(
            reverse("pedido-rechazar", kwargs={"pk": pedido.pk}),
            json.dumps({"motivo": "Receta ilegible"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 200)

        prod_a.refresh_from_db()
        prod_b.refresh_from_db()
        self.assertEqual(prod_a.stock_actual, 10)
        self.assertEqual(prod_b.stock_actual, 6)

    def test_rechazar_no_repone_si_ya_rechazado(self):
        prod = make_producto(self.cat, stock=5)
        pedido = Pedido.objects.create(
            usuario=self.cliente,
            total=Decimal("10000"),
            estado=Pedido.Estado.RECHAZADO,
        )
        DetallePedido.objects.create(
            pedido=pedido, producto=prod, cantidad=2, precio_unitario=Decimal("5000")
        )

        self.c.force_login(self.ventas)
        r = self.c.post(
            reverse("pedido-rechazar", kwargs={"pk": pedido.pk}),
            json.dumps({"motivo": "test"}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 400)
        prod.refresh_from_db()
        self.assertEqual(prod.stock_actual, 5)  # sin cambio


# ── Producto agotado ──────────────────────────────────────────────────────────


class ProductoAgotadoCheckoutTest(TestCase):
    """Checkout rechaza productos con stock=0 (red de seguridad)."""

    def setUp(self):
        self.cat = make_categoria()
        self.cliente = make_user("agot_cli@test.com", "cliente")
        self.c = Client()
        self.c.force_login(self.cliente)

    def test_checkout_rechaza_producto_agotado(self):
        prod = make_producto(self.cat, stock=0)
        r = self.c.post(
            reverse("pedidos:checkout"),
            {
                "carrito_json": json.dumps([{"id": prod.pk, "precio": "10000", "cantidad": 1}]),
                f"tipo_lente_{prod.pk}": "filtro_azul",
            },
        )
        self.assertRedirects(r, reverse("pedidos:checkout"), fetch_redirect_response=False)
        self.assertFalse(Pedido.objects.filter(usuario=self.cliente).exists())


# ── Consentimiento de receta en el checkout ──────────────────────────────────


class CheckoutConsentimientoTest(TestCase):
    def setUp(self):
        self.cat = make_categoria()
        self.prod = make_producto(self.cat, stock=10)
        self.cliente = make_user("consent_cli@test.com", "cliente")
        self.c = Client()
        self.c.force_login(self.cliente)

    def _items(self):
        return [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]

    def _datos_receta(self, **extra):
        data = {
            "carrito_json": json.dumps(self._items()),
            f"tipo_lente_{self.prod.pk}": "con_receta",
            "esfera_od": "-2.50",
            "cilindro_od": "-0.75",
            "eje_od": "170",
            "esfera_oi": "-2.25",
            "cilindro_oi": "-0.50",
            "eje_oi": "175",
            "dnp": "64",
            "fecha_emision": "2025-01-15",
        }
        data.update(extra)
        return data

    def test_sin_checkbox_no_crea_pedido_y_muestra_mensaje(self):
        r = self.c.post(reverse("pedidos:checkout"), self._datos_receta(), follow=True)
        self.assertEqual(Pedido.objects.filter(usuario=self.cliente).count(), 0)
        self.assertContains(r, "autorizar el uso de tu receta")

    def test_con_checkbox_crea_pedido_y_guarda_fecha_consentimiento(self):
        antes = timezone.now()
        r = self.c.post(
            reverse("pedidos:checkout"),
            self._datos_receta(consentimiento_receta="on"),
        )
        self.assertEqual(r.status_code, 302)
        pedido = Pedido.objects.get(usuario=self.cliente)
        self.assertIsNotNone(pedido.consentimiento_receta_en)
        self.assertGreaterEqual(pedido.consentimiento_receta_en, antes)

    def test_checkbox_sin_tildar_equivalente_a_ausente(self):
        """Un checkbox presente pero con otro valor (no 'on') tampoco autoriza."""
        r = self.c.post(
            reverse("pedidos:checkout"),
            self._datos_receta(consentimiento_receta="false"),
        )
        self.assertRedirects(r, reverse("pedidos:checkout"))
        self.assertEqual(Pedido.objects.filter(usuario=self.cliente).count(), 0)

    def test_sin_receta_no_requiere_consentimiento(self):
        r = self.c.post(
            reverse("pedidos:checkout"),
            {"carrito_json": json.dumps(self._items()), f"tipo_lente_{self.prod.pk}": "filtro_azul"},
        )
        self.assertEqual(r.status_code, 302)
        pedido = Pedido.objects.get(usuario=self.cliente)
        self.assertIsNone(pedido.consentimiento_receta_en)


# ── Acceso protegido a la imagen de receta ───────────────────────────────────


class RecetaImagenViewTest(TestCase):
    def setUp(self):
        self.cat = make_categoria()
        self.prod = make_producto(self.cat)
        self.dueno = make_user("rimg_dueno@test.com", "cliente")
        self.otro_cliente = make_user("rimg_otro@test.com", "cliente")
        self.ventas = make_user("rimg_ventas@test.com", "ventas")
        self.gerencia = make_user("rimg_gerencia@test.com", "gerencia")
        self.c = Client()

        self.pedido = make_pedido(
            usuario=self.dueno,
            total=Decimal("10000.00"),
            tipo_lente=Pedido.TipoLente.CON_RECETA,
        )
        self.pedido.receta_imagen.save("receta.png", make_png_file(), save=True)

    def tearDown(self):
        self.pedido.receta_imagen.delete(save=False)

    def _url(self, pedido_id=None):
        return reverse("pedidos:receta_imagen", kwargs={"pedido_id": pedido_id or self.pedido.pk})

    def test_anonimo_redirige_a_login(self):
        r = self.c.get(self._url())
        self.assertEqual(r.status_code, 302)
        self.assertIn("/cuentas/login/", r["Location"])

    def test_otro_cliente_403(self):
        self.c.force_login(self.otro_cliente)
        r = self.c.get(self._url())
        self.assertEqual(r.status_code, 403)

    def test_dueno_200(self):
        self.c.force_login(self.dueno)
        r = self.c.get(self._url())
        self.assertEqual(r.status_code, 200)

    def test_ventas_200(self):
        self.c.force_login(self.ventas)
        r = self.c.get(self._url())
        self.assertEqual(r.status_code, 200)

    def test_gerencia_200(self):
        self.c.force_login(self.gerencia)
        r = self.c.get(self._url())
        self.assertEqual(r.status_code, 200)

    def test_pedido_sin_imagen_404(self):
        pedido_sin_imagen = Pedido.objects.create(usuario=self.dueno, total=Decimal("1000"))
        self.c.force_login(self.dueno)
        r = self.c.get(self._url(pedido_sin_imagen.pk))
        self.assertEqual(r.status_code, 404)

    def test_media_recetas_ya_no_es_publico(self):
        """/media/recetas/... ya no está registrado como ruta pública (HU-03)."""
        r = self.c.get(f"/media/{self.pedido.receta_imagen.name}")
        self.assertEqual(r.status_code, 404)


# ── Consentimiento visible en el detalle del pedido ──────────────────────────


class ConsentimientoVisibleTest(TestCase):
    def setUp(self):
        self.cat = make_categoria()
        self.prod = make_producto(self.cat)
        self.cliente = make_user("pdcons_cli@test.com", "cliente")
        self.gerencia = make_user("pdcons_ger@test.com", "gerencia")
        self.c = Client()
        self.pedido = make_pedido(
            usuario=self.cliente,
            total=Decimal("10000"),
            tipo_lente=Pedido.TipoLente.CON_RECETA,
            consentimiento_receta_en=timezone.make_aware(datetime.datetime(2025, 3, 10, 14, 30)),
        )

    def test_pedido_detalle_muestra_fecha_consentimiento(self):
        self.c.force_login(self.gerencia)
        r = self.c.get(reverse("pedidos:pedido_detalle", kwargs={"pedido_id": self.pedido.pk}))
        self.assertContains(r, "Consentimiento otorgado el 10/03/2025")

    def test_comprobante_muestra_fecha_consentimiento(self):
        self.c.force_login(self.cliente)
        r = self.c.get(reverse("pedidos:comprobante", kwargs={"pedido_id": self.pedido.pk}))
        self.assertContains(r, "Consentimiento otorgado el 10/03/2025")

    def test_sin_consentimiento_no_muestra_leyenda(self):
        pedido_sin = make_pedido(
            usuario=self.cliente, total=Decimal("5000"), tipo_lente=Pedido.TipoLente.FILTRO_AZUL
        )
        self.c.force_login(self.gerencia)
        r = self.c.get(reverse("pedidos:pedido_detalle", kwargs={"pedido_id": pedido_sin.pk}))
        self.assertNotContains(r, "Consentimiento otorgado el")


# ── Recuadro "Próximo paso" del comprobante y etiqueta en Mis pedidos ───────


@override_settings(OPTICA_DIRECCION="Calle Falsa 123", OPTICA_HORARIO="Lun a vie 10 a 18 h")
class ProximoPasoTest(TestCase):
    def setUp(self):
        self.cliente = make_user("proxpaso@test.com", "cliente")
        self.c = Client()
        self.c.force_login(self.cliente)

    def _comprobante(self, pedido):
        return self.c.get(reverse("pedidos:comprobante", kwargs={"pedido_id": pedido.pk}))

    def test_con_receta_pide_receta_y_sena(self):
        pedido = make_pedido(
            Pedido.TipoLente.CON_RECETA, usuario=self.cliente, total=Decimal("10000")
        )
        r = self._comprobante(pedido)
        self.assertContains(r, "Próximo paso: acercate al local")
        self.assertContains(r, "Traé tu receta original y aboná la seña de $4.000 en efectivo para que empecemos")
        self.assertContains(r, "El saldo de $6.000")
        self.assertContains(r, "Calle Falsa 123")
        self.assertContains(r, "Lun a vie 10 a 18 h")
        self.assertNotContains(r, "Tu armazón queda reservado")

    def test_con_receta_cargada_pide_traer_la_original_para_verificarla(self):
        pedido = self._pedido_con_graduacion()
        r = self._comprobante(pedido)
        self.assertContains(
            r, "Traé tu receta original para verificarla y aboná la seña de $4.000 en efectivo."
        )
        self.assertContains(r, "El saldo de $6.000")
        self.assertNotContains(r, "para que empecemos a fabricar")
        self.assertNotContains(r, "Receta: la trae al local")

    def _pedido_con_graduacion(self):
        pedido = make_pedido(
            Pedido.TipoLente.CON_RECETA, usuario=self.cliente, total=Decimal("10000")
        )
        pedido.receta = Receta.objects.create(
            usuario=self.cliente,
            esfera_od=Decimal("-2.00"),
            cilindro_od=Decimal("-0.50"),
            eje_od=90,
            dnp=Decimal("62"),
            fecha_emision=datetime.date(2025, 1, 1),
        )
        pedido.save()
        return pedido

    def test_comprobante_muestra_marca_y_modelo(self):
        pedido = make_pedido(
            Pedido.TipoLente.FILTRO_AZUL, usuario=self.cliente, total=Decimal("10000")
        )
        r = self._comprobante(pedido)
        self.assertContains(r, "<td>Marca Test Prod Test</td>", html=True)

    def test_sin_receta_queda_reservado(self):
        pedido = make_pedido(
            Pedido.TipoLente.FILTRO_AZUL, usuario=self.cliente, total=Decimal("10000")
        )
        r = self._comprobante(pedido)
        self.assertContains(r, "Próximo paso: acercate al local")
        self.assertContains(r, "Tu armazón queda reservado.")
        self.assertContains(r, "Calle Falsa 123")
        self.assertNotContains(r, "Traé tu receta original")

    def test_historial_marca_pedido_con_receta_sin_sena(self):
        make_pedido(Pedido.TipoLente.CON_RECETA, usuario=self.cliente, total=Decimal("10000"))
        r = self.c.get(reverse("pedidos:historial"))
        self.assertContains(r, "Falta pasar por el local", count=1)

    def test_historial_no_marca_sin_receta_ni_con_sena_pagada(self):
        make_pedido(Pedido.TipoLente.FILTRO_AZUL, usuario=self.cliente, total=Decimal("5000"))
        make_pedido(
            Pedido.TipoLente.CON_RECETA,
            usuario=self.cliente,
            total=Decimal("10000"),
            sena_pagada=True,
        )
        r = self.c.get(reverse("pedidos:historial"))
        self.assertNotContains(r, "Falta pasar por el local")


# ── Receta opcional: la trae en papel y Ventas carga la graduación ───────────

GRADUACION = {
    "esfera_od": "-2.50",
    "cilindro_od": "-0.75",
    "eje_od": "170",
    "esfera_oi": "-2.25",
    "cilindro_oi": "-0.50",
    "eje_oi": "175",
    "dnp": "64",
    "fecha_emision": "2025-01-15",
}


class RecetaEnPapelTest(TestCase):
    def setUp(self):
        self.cat = make_categoria()
        self.prod = make_producto(self.cat, stock=10)
        self.cliente = make_user("papel_cli@test.com", "cliente")
        self.ventas = make_user("papel_ven@test.com", "ventas")
        self.gerencia = make_user("papel_ger@test.com", "gerencia")
        self.c = Client()

    def _checkout(self, **extra):
        self.c.force_login(self.cliente)
        data = {
            "carrito_json": json.dumps(
                [{"id": self.prod.pk, "nombre": "Prod Test", "precio": "10000", "cantidad": 1}]
            ),
            f"tipo_lente_{self.prod.pk}": "con_receta",
        }
        data.update(extra)
        return self.c.post(reverse("pedidos:checkout"), data)

    def _pedido_pendiente(self, **campos):
        return make_pedido(
            Pedido.TipoLente.CON_RECETA,
            usuario=self.cliente,
            total=Decimal("10000"),
            consentimiento_receta_en=timezone.now(),
            **campos,
        )

    def _cargar(self, user, pedido, **extra):
        self.c.force_login(user)
        return self.c.post(
            reverse("pedidos:cargar_receta", kwargs={"pedido_id": pedido.pk}),
            {**GRADUACION, **extra},
        )

    def _validar(self, pedido):
        self.c.force_login(self.ventas)
        return self.c.post(
            reverse("pedido-validar", kwargs={"pk": pedido.pk}),
            json.dumps({}),
            content_type="application/json",
        )

    # ── Checkout ─────────────────────────────────────────────────────────

    def test_checkout_avisa_que_traiga_la_receta_y_ofrece_cargar_datos_plegado(self):
        self.c.force_login(self.cliente)
        r = self.c.get(reverse("pedidos:checkout"))
        self.assertContains(r, "Traé tu receta original al local:")
        self.assertContains(r, "el óptico necesita verla para")
        self.assertContains(r, "Cargar los datos de mi receta (opcional)")
        self.assertContains(r, "Nos sirve de respaldo y agiliza la preparación de tu pedido.")
        html = r.content.decode()
        detalles = re.search(r'<details[^>]*id="datos-receta"[^>]*>', html).group(0)
        self.assertNotIn("open", detalles)  # cerrado por defecto
        self.assertNotIn("modo_receta", html)
        self.assertNotIn("Llevo la receta en papel", html)

    def test_checkout_nombra_los_productos_con_la_marca(self):
        self.c.force_login(self.cliente)
        r = self.c.get(reverse("pedidos:checkout"))
        self.assertEqual(r.context["nombres_productos"][str(self.prod.pk)], "Marca Test Prod Test")
        self.assertContains(r, "Marca Test Prod Test")

    def test_checkout_con_solo_la_imagen_crea_pedido_pendiente(self):
        r = self._checkout(consentimiento_receta="on", receta_imagen=make_png_file())
        self.assertEqual(r.status_code, 302)
        pedido = Pedido.objects.get(usuario=self.cliente)
        self.assertTrue(pedido.receta_imagen)
        self.assertIsNone(pedido.receta)
        self.assertTrue(pedido.receta_pendiente)
        pedido.receta_imagen.delete(save=False)

    def test_checkout_con_receta_sin_datos_crea_pedido_pendiente(self):
        r = self._checkout(consentimiento_receta="on")
        self.assertEqual(r.status_code, 302)
        pedido = Pedido.objects.get(usuario=self.cliente)
        self.assertIsNone(pedido.receta)
        self.assertFalse(pedido.receta_imagen)
        self.assertIsNotNone(pedido.consentimiento_receta_en)
        self.assertTrue(pedido.receta_pendiente)
        self.assertTrue(pedido.receta_en_papel)

    def test_checkout_con_receta_sin_datos_exige_consentimiento(self):
        r = self._checkout()
        self.assertRedirects(r, reverse("pedidos:checkout"))
        self.assertEqual(Pedido.objects.filter(usuario=self.cliente).count(), 0)

    def test_checkout_con_datos_parciales_sigue_siendo_todo_o_nada(self):
        r = self._checkout(consentimiento_receta="on", esfera_od="-2.50")
        self.assertRedirects(r, reverse("pedidos:checkout"))
        self.assertEqual(Pedido.objects.filter(usuario=self.cliente).count(), 0)

    def test_checkout_con_datos_completos_no_queda_pendiente(self):
        self._checkout(consentimiento_receta="on", **GRADUACION)
        pedido = Pedido.objects.get(usuario=self.cliente)
        self.assertIsNotNone(pedido.receta)
        self.assertFalse(pedido.receta_pendiente)

    # ── Carga por Ventas ─────────────────────────────────────────────────

    def test_ventas_carga_la_graduacion(self):
        pedido = self._pedido_pendiente()
        r = self._cargar(self.ventas, pedido)
        self.assertRedirects(r, reverse("pedidos:pedido_detalle", kwargs={"pedido_id": pedido.pk}))
        pedido = Pedido.objects.get(pk=pedido.pk)
        self.assertEqual(pedido.receta.esfera_od, Decimal("-2.50"))
        self.assertEqual(pedido.receta.eje_oi, 175)
        self.assertEqual(pedido.receta.usuario, self.cliente)
        self.assertFalse(pedido.receta_pendiente)

    def test_ventas_puede_adjuntar_la_foto_de_la_receta(self):
        pedido = self._pedido_pendiente()
        self._cargar(self.ventas, pedido, receta_imagen=make_png_file())
        pedido.refresh_from_db()
        self.assertTrue(pedido.receta_imagen)
        self.assertIsNotNone(pedido.receta)

    def test_foto_nueva_borra_la_anterior_del_disco(self):
        pedido = self._pedido_pendiente(receta_imagen=make_png_file("vieja.png"))
        vieja = pedido.receta_imagen.path
        self.assertTrue(os.path.exists(vieja))
        self._cargar(self.ventas, pedido, receta_imagen=make_png_file("nueva.png"))
        pedido.refresh_from_db()
        self.assertFalse(os.path.exists(vieja))
        self.assertTrue(os.path.exists(pedido.receta_imagen.path))
        pedido.receta_imagen.delete(save=False)

    def test_carga_rechaza_datos_incompletos_o_invalidos(self):
        pedido = self._pedido_pendiente()
        for extra in ({"dnp": ""}, {"eje_od": "200"}, {"eje_oi": "-1"}):
            self._cargar(self.ventas, pedido, **extra)
        self.c.force_login(self.ventas)
        self.c.post(reverse("pedidos:cargar_receta", kwargs={"pedido_id": pedido.pk}), {})
        pedido.refresh_from_db()
        self.assertIsNone(pedido.receta)
        self.assertTrue(pedido.receta_pendiente)

    def test_cliente_no_puede_cargar_la_graduacion(self):
        pedido = self._pedido_pendiente()
        self._cargar(self.cliente, pedido)
        pedido.refresh_from_db()
        self.assertIsNone(pedido.receta)

    def test_no_se_carga_dos_veces(self):
        pedido = self._pedido_pendiente()
        self._cargar(self.ventas, pedido)
        self._cargar(self.ventas, pedido, esfera_od="-9.00")
        pedido.refresh_from_db()
        self.assertEqual(pedido.receta.esfera_od, Decimal("-2.50"))
        self.assertEqual(Receta.objects.count(), 1)

    def test_detalle_muestra_aviso_y_formulario(self):
        pedido = self._pedido_pendiente()
        self.c.force_login(self.ventas)
        r = self.c.get(reverse("pedidos:pedido_detalle", kwargs={"pedido_id": pedido.pk}))
        self.assertContains(r, "Receta pendiente:")
        self.assertContains(r, "el cliente la trae en papel")
        self.assertContains(r, reverse("pedidos:cargar_receta", kwargs={"pedido_id": pedido.pk}))
        self._cargar(self.ventas, pedido)
        r = self.c.get(reverse("pedidos:pedido_detalle", kwargs={"pedido_id": pedido.pk}))
        self.assertNotContains(r, "Receta pendiente:")

    def test_error_de_carga_conserva_los_valores_ingresados(self):
        pedido = self._pedido_pendiente()
        r = self._cargar(self.ventas, pedido, eje_od="200", dnp="63.5")
        self.assertContains(r, "El eje OD debe estar entre 0 y 180")
        self.assertContains(r, 'value="200"')
        self.assertContains(r, 'value="63.5"')
        self.assertContains(r, 'value="-2.25"')  # esfera OI
        self.assertContains(r, 'value="2025-01-15"')
        pedido.refresh_from_db()
        self.assertIsNone(pedido.receta)

    # ── Mensaje de seña del panel ────────────────────────────────────────

    def test_panel_con_sena_y_sin_graduacion_no_dice_que_se_puede_fabricar(self):
        pedido = self._pedido_pendiente(sena_pagada=True)
        self.c.force_login(self.ventas)
        url = reverse("pedidos:pedido_detalle", kwargs={"pedido_id": pedido.pk})
        r = self.c.get(url)
        self.assertContains(r, "Seña registrada.")
        self.assertNotContains(r, "Podés mandar a fabricar")
        self._cargar(self.ventas, pedido)
        r = self.c.get(url)
        self.assertContains(r, "Seña registrada. Podés mandar a fabricar.")

    # ── Validación y orden de trabajo ────────────────────────────────────

    def test_validar_sin_graduacion_se_bloquea(self):
        pedido = self._pedido_pendiente(sena_pagada=True)
        r = self._validar(pedido)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(
            r.json()["error"], "Cargá la graduación de la receta antes de mandar a fabricar."
        )
        pedido.refresh_from_db()
        self.assertEqual(pedido.estado, Pedido.Estado.PENDIENTE_VALIDACION)

    def test_validar_con_graduacion_y_sena_pasa_a_en_proceso(self):
        pedido = self._pedido_pendiente(sena_pagada=True)
        self._cargar(self.ventas, pedido)
        r = self._validar(pedido)
        self.assertEqual(r.status_code, 200)
        pedido.refresh_from_db()
        self.assertEqual(pedido.estado, Pedido.Estado.EN_PROCESO)

    def test_validar_con_graduacion_sin_sena_sigue_bloqueado(self):
        pedido = self._pedido_pendiente()
        self._cargar(self.ventas, pedido)
        self.assertEqual(self._validar(pedido).status_code, 400)

    def test_orden_de_trabajo_no_se_genera_sin_graduacion(self):
        pedido = self._pedido_pendiente(estado=Pedido.Estado.EN_PROCESO)
        self.c.force_login(self.gerencia)
        r = self.c.get(reverse("pedidos:orden_trabajo_pdf", kwargs={"pedido_id": pedido.pk}))
        self.assertRedirects(
            r,
            reverse("pedidos:pedido_detalle", kwargs={"pedido_id": pedido.pk}),
            fetch_redirect_response=False,
        )

    # ── Lo que ve el cliente ─────────────────────────────────────────────

    def test_comprobante_con_sena_pagada_y_receta_pendiente_sigue_mostrando_el_recuadro(self):
        pedido = self._pedido_pendiente(sena_pagada=True)
        self.c.force_login(self.cliente)
        r = self.c.get(reverse("pedidos:comprobante", kwargs={"pedido_id": pedido.pk}))
        self.assertContains(r, "Próximo paso: acercate al local")
        self.assertContains(r, "Traé tu receta en papel para que podamos mandar a fabricar")
        self.assertNotContains(r, "aboná la seña")
        self.assertContains(r, "Receta: la trae al local")

    def test_comprobante_sin_receta_pendiente_y_con_sena_pagada_no_muestra_el_recuadro(self):
        pedido = self._pedido_pendiente(sena_pagada=True)
        self._cargar(self.ventas, pedido)
        self.c.force_login(self.cliente)
        r = self.c.get(reverse("pedidos:comprobante", kwargs={"pedido_id": pedido.pk}))
        self.assertNotContains(r, "Próximo paso: acercate al local")
        self.assertNotContains(r, "Receta: la trae al local")

    def test_historial_y_panel_muestran_que_la_trae_al_local(self):
        pedido = self._pedido_pendiente()
        self.c.force_login(self.cliente)
        self.assertContains(self.c.get(reverse("pedidos:historial")), "Receta: la trae al local")
        self.c.force_login(self.ventas)
        self.assertContains(self.c.get(reverse("pedidos:operativo")), "Receta: la trae al local")
        self._cargar(self.ventas, pedido)
        self.assertNotContains(self.c.get(reverse("pedidos:operativo")), "Receta: la trae al local")

    # ── Retención ────────────────────────────────────────────────────────

    def test_la_purga_anonimiza_la_receta_cargada_por_ventas(self):
        from .retencion import purgar_recetas_vencidas

        pedido = self._pedido_pendiente(sena_pagada=True)
        self._cargar(self.ventas, pedido, receta_imagen=make_png_file())
        Pedido.objects.filter(pk=pedido.pk).update(
            estado=Pedido.Estado.ENTREGADO,
            finalizado_en=timezone.now() - datetime.timedelta(days=400),
        )
        self.assertEqual(purgar_recetas_vencidas(), 1)
        pedido.refresh_from_db()
        self.assertIsNone(pedido.receta)
        self.assertFalse(pedido.receta_imagen)
        self.assertIsNotNone(pedido.receta_anonimizada_en)
        self.assertFalse(pedido.receta_pendiente)
        self.assertFalse(Receta.objects.filter(usuario=self.cliente).exists())


# ── Pedido cargado en el local por Ventas / Gerencia ─────────────────────────


class PedidoLocalTest(TestCase):
    def setUp(self):
        self.cat = make_categoria()
        self.prod = make_producto(self.cat, stock=10)
        self.cliente = make_user("loc_cli@test.com", "cliente")
        self.ventas = make_user("loc_ven@test.com", "ventas")
        self.gerencia = make_user("loc_ger@test.com", "gerencia")
        self.url = reverse("pedidos:pedido_local")
        self.c = Client()

    def _crear(self, user=None, cliente=None, tipo="neutro", cant="2", **extra):
        self.c.force_login(user or self.ventas)
        data = {
            "cliente": (cliente or self.cliente).pk,
            f"cant_{self.prod.pk}": cant,
            f"tipo_{self.prod.pk}": tipo,
        }
        data.update(extra)
        return self.c.post(self.url, data)

    # ── Permisos ─────────────────────────────────────────────────────────

    def test_ventas_y_gerencia_acceden_y_cliente_no(self):
        for user, esperado in ((self.ventas, 200), (self.gerencia, 200), (self.cliente, 403)):
            self.c.force_login(user)
            self.assertEqual(self.c.get(self.url).status_code, esperado, user.rol)

    def test_cliente_no_puede_crear_pedidos_en_el_local(self):
        r = self._crear(user=self.cliente)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(Pedido.objects.count(), 0)

    def test_boton_en_el_panel_solo_para_ventas_y_gerencia(self):
        self.c.force_login(self.ventas)
        self.assertContains(self.c.get(reverse("pedidos:operativo")), "Nuevo pedido en el local")
        self.c.force_login(self.cliente)
        self.assertEqual(self.c.get(reverse("pedidos:operativo")).status_code, 403)

    # ── Paso 1: cliente ──────────────────────────────────────────────────

    def test_busca_cliente_por_nombre_y_por_email(self):
        self.cliente.first_name, self.cliente.last_name = "Marta", "Gómez"
        self.cliente.save()
        self.c.force_login(self.ventas)
        for q in ("marta gómez", "loc_cli@"):
            self.assertContains(self.c.get(self.url, {"q": q}), "loc_cli@test.com")
        self.assertNotContains(self.c.get(self.url, {"q": "nadie"}), "loc_cli@test.com")

    def test_la_busqueda_no_devuelve_personal(self):
        self.c.force_login(self.gerencia)
        self.assertNotContains(self.c.get(self.url, {"q": "loc_ven"}), "loc_ven@test.com")

    def test_alta_de_cliente_nuevo(self):
        self.c.force_login(self.ventas)
        r = self.c.post(
            self.url,
            {
                "accion": "alta",
                "first_name": "Ana",
                "last_name": "Pérez",
                "email": "Ana@Test.com",
                "telefono": "351 555 0000",
            },
        )
        nuevo = User.objects.get(email="ana@test.com")
        self.assertRedirects(r, f"{self.url}?cliente={nuevo.pk}")
        self.assertEqual(nuevo.rol, "cliente")
        self.assertEqual(nuevo.telefono, "351 555 0000")
        self.assertFalse(nuevo.has_usable_password())

    def test_alta_con_email_repetido_o_incompleta_no_crea(self):
        self.c.force_login(self.ventas)
        r = self.c.post(
            self.url,
            {"accion": "alta", "first_name": "X", "last_name": "Y", "email": "LOC_cli@test.com"},
        )
        self.assertContains(r, "Ya existe una cuenta con ese correo")
        self.c.post(self.url, {"accion": "alta", "email": "otro@test.com"})
        self.assertFalse(User.objects.filter(email="otro@test.com").exists())

    # ── Pedido ───────────────────────────────────────────────────────────

    def test_pedido_para_cliente_existente(self):
        r = self._crear()
        pedido = Pedido.objects.get()
        self.assertRedirects(
            r, reverse("pedidos:pedido_detalle", kwargs={"pedido_id": pedido.pk})
        )
        self.assertEqual(pedido.usuario, self.cliente)
        self.assertEqual(pedido.estado, Pedido.Estado.PENDIENTE_VALIDACION)
        self.assertEqual(pedido.total, Decimal("20000"))
        self.assertEqual(pedido.detalles.get().tipo_lente, "neutro")

    def test_canal_local_guardado_y_web_por_defecto(self):
        self._crear()
        self.assertEqual(Pedido.objects.get().canal, Pedido.Canal.LOCAL)
        web = Pedido.objects.create(usuario=self.cliente, total=Decimal("1"))
        self.assertEqual(web.canal, Pedido.Canal.WEB)

    def test_descuenta_stock(self):
        self._crear(cant="3")
        self.prod.refresh_from_db()
        self.assertEqual(self.prod.stock_actual, 7)

    def test_sin_stock_suficiente_no_crea_nada(self):
        r = self._crear(cant="99")
        self.assertContains(r, "Stock insuficiente")
        self.assertEqual(Pedido.objects.count(), 0)
        self.prod.refresh_from_db()
        self.assertEqual(self.prod.stock_actual, 10)

    def test_exige_tipo_de_lente_y_al_menos_un_armazon(self):
        self.assertContains(self._crear(tipo=""), "Elegí el tipo de lente")
        self.assertContains(self._crear(cant="0"), "Elegí al menos un armazón")
        self.assertEqual(Pedido.objects.count(), 0)

    def test_aviso_de_stock_critico_fuera_de_la_transaccion(self):
        with patch("apps.pedidos.servicios.notificar_stock_critico") as aviso:
            self._crear(cant="8")  # queda en 2, por debajo del mínimo (3)
        aviso.assert_called_once()

    def test_el_pedido_local_sigue_el_flujo_normal(self):
        self._crear(tipo="con_receta", consentimiento_receta="on", sena_pagada="on", **GRADUACION)
        pedido = Pedido.objects.get()
        self.c.force_login(self.ventas)
        with patch("apps.pedidos.views.notificar_pedido_validado") as aviso:
            r = self.c.post(reverse("pedido-validar", kwargs={"pk": pedido.pk}))
        self.assertEqual(r.status_code, 200)
        aviso.assert_called_once()
        pedido.refresh_from_db()
        self.assertEqual(pedido.estado, Pedido.Estado.EN_PROCESO)

    # ── Receta y seña ────────────────────────────────────────────────────

    def test_con_receta_exige_consentimiento(self):
        r = self._crear(tipo="con_receta")
        self.assertContains(r, "autorizó el uso de su receta")
        self.assertEqual(Pedido.objects.count(), 0)

    def test_con_receta_puede_dejarla_pendiente(self):
        self._crear(tipo="con_receta", consentimiento_receta="on")
        pedido = Pedido.objects.get()
        self.assertTrue(pedido.receta_pendiente)
        self.assertIsNotNone(pedido.consentimiento_receta_en)
        self.assertFalse(pedido.sena_pagada)

    def test_con_receta_carga_la_graduacion_al_crear(self):
        self._crear(tipo="con_receta", consentimiento_receta="on", **GRADUACION)
        pedido = Pedido.objects.get()
        self.assertFalse(pedido.receta_pendiente)
        self.assertEqual(pedido.receta.usuario, self.cliente)
        self.assertEqual(pedido.receta.eje_od, 170)

    def test_graduacion_incompleta_no_crea_y_conserva_lo_cargado(self):
        r = self._crear(
            tipo="con_receta", consentimiento_receta="on", esfera_od="-2.50", dnp="64"
        )
        self.assertContains(r, "Completá todos los campos")
        self.assertContains(r, 'value="-2.50"')
        self.assertEqual(Pedido.objects.count(), 0)

    def test_sena_cobrada_ahora_se_registra_al_crear(self):
        self._crear(tipo="con_receta", consentimiento_receta="on", sena_pagada="on")
        pedido = Pedido.objects.get()
        self.assertTrue(pedido.sena_pagada)
        self.assertIsNotNone(pedido.sena_pagada_en)

    def test_sena_sin_receta_se_ignora(self):
        self._crear(sena_pagada="on")
        self.assertFalse(Pedido.objects.get().sena_pagada)

    # ── Panel ────────────────────────────────────────────────────────────

    def test_panel_y_detalle_muestran_el_canal(self):
        self._crear()
        pedido = Pedido.objects.get()
        web = Pedido.objects.create(usuario=self.cliente, total=Decimal("1"))
        self.c.force_login(self.ventas)
        panel = self.c.get(reverse("pedidos:operativo")).content.decode()
        self.assertEqual(panel.count(">Local</span>"), 1)
        detalle = self.c.get(reverse("pedidos:pedido_detalle", kwargs={"pedido_id": pedido.pk}))
        self.assertContains(detalle, "Canal: Local")
        detalle = self.c.get(reverse("pedidos:pedido_detalle", kwargs={"pedido_id": web.pk}))
        self.assertContains(detalle, "Canal: Web")


# ── Retención y purga de recetas (comando purgar_recetas) ───────────────────


class PurgarRecetasCommandTest(TestCase):
    def setUp(self):
        self.cat = make_categoria()
        self.cliente = make_user("purga_cli@test.com", "cliente")

    def _make_receta(self):
        return Receta.objects.create(
            usuario=self.cliente,
            esfera_od=Decimal("-2.00"),
            cilindro_od=Decimal("-0.50"),
            eje_od=90,
            dnp=Decimal("62.00"),
            fecha_emision=datetime.date(2023, 1, 1),
        )

    def _make_pedido(self, estado, finalizado_en, con_receta=True, con_imagen=False):
        pedido = make_pedido(
            usuario=self.cliente,
            total=Decimal("10000.00"),
            estado=estado,
            tipo_lente=Pedido.TipoLente.CON_RECETA if con_receta else Pedido.TipoLente.FILTRO_AZUL,
            receta=self._make_receta() if con_receta else None,
            finalizado_en=finalizado_en,
        )
        if con_imagen:
            pedido.receta_imagen.save("receta.png", make_png_file(), save=True)
        return pedido

    def test_purga_pedido_entregado_vencido_borra_archivo_y_anonimiza(self):
        hace_13_meses = timezone.now() - datetime.timedelta(days=30 * 13)
        pedido = self._make_pedido(Pedido.Estado.ENTREGADO, hace_13_meses, con_imagen=True)
        receta_pk = pedido.receta_id
        archivo_path = pedido.receta_imagen.path
        self.assertTrue(os.path.exists(archivo_path))

        call_command("purgar_recetas")

        pedido.refresh_from_db()
        self.assertIsNone(pedido.receta)
        self.assertFalse(bool(pedido.receta_imagen))
        self.assertFalse(os.path.exists(archivo_path))
        self.assertFalse(Receta.objects.filter(pk=receta_pk).exists())
        # La graduación se conserva, sin cliente ni pedido que la identifiquen.
        anonima = Receta.objects.get()
        self.assertIsNone(anonima.usuario)
        self.assertEqual(anonima.pedidos.count(), 0)
        self.assertEqual(
            (anonima.esfera_od, anonima.cilindro_od, anonima.eje_od, anonima.dnp),
            (Decimal("-2.00"), Decimal("-0.50"), 90, Decimal("62.00")),
        )
        self.assertEqual(anonima.fecha_emision, datetime.date(2023, 1, 1))
        self.assertGreaterEqual(anonima.pk, 10**12)  # id no correlativo
        self.assertIn("anonimizada", str(anonima))
        self.assertFalse(self.cliente.recetas.exists())
        # El pedido (historial de venta) se conserva.
        self.assertTrue(Pedido.objects.filter(pk=pedido.pk, estado=Pedido.Estado.ENTREGADO).exists())

    def test_un_pedido_purgado_avisa_que_la_receta_se_anonimizo(self):
        hace_13_meses = timezone.now() - datetime.timedelta(days=30 * 13)
        pedido = self._make_pedido(Pedido.Estado.ENTREGADO, hace_13_meses)
        sin_receta = self._make_pedido(Pedido.Estado.ENTREGADO, hace_13_meses, con_receta=False)
        sin_receta.detalles.update(tipo_lente=Pedido.TipoLente.CON_RECETA)
        call_command("purgar_recetas")
        aviso = "Receta anonimizada por política de retención"
        detalle = lambda p: reverse("pedidos:pedido_detalle", args=[p.pk])
        comprobante = lambda p: reverse("pedidos:comprobante", args=[p.pk])

        self.client.force_login(self.cliente)
        respuesta = self.client.get(comprobante(pedido))
        self.assertContains(respuesta, aviso)
        self.assertNotContains(respuesta, "Receta no adjuntada")
        # El que nunca tuvo receta sigue diciendo que no se adjuntó
        respuesta = self.client.get(comprobante(sin_receta))
        self.assertContains(respuesta, "Receta no adjuntada")
        self.assertNotContains(respuesta, aviso)

        self.client.force_login(make_user("purga_ger@test.com", "gerencia"))
        respuesta = self.client.get(detalle(pedido))
        self.assertContains(respuesta, aviso)
        self.assertNotContains(respuesta, "no adjuntó")
        self.assertContains(self.client.get(detalle(sin_receta)), "no adjuntó datos ni imagen")

    def test_de_la_fecha_de_emision_queda_solo_el_anio(self):
        hace_13_meses = timezone.now() - datetime.timedelta(days=30 * 13)
        pedido = self._make_pedido(Pedido.Estado.ENTREGADO, hace_13_meses)
        Receta.objects.filter(pk=pedido.receta_id).update(fecha_emision=datetime.date(2023, 8, 17))
        call_command("purgar_recetas")
        self.assertEqual(Receta.objects.get().fecha_emision, datetime.date(2023, 1, 1))

    def test_receta_compartida_se_anonimiza_cuando_vence_el_ultimo_pedido(self):
        hace = lambda meses: timezone.now() - datetime.timedelta(days=30 * meses)
        vencido = self._make_pedido(Pedido.Estado.ENTREGADO, hace(13))
        vigente = self._make_pedido(Pedido.Estado.ENTREGADO, hace(2), con_receta=False)
        Pedido.objects.filter(pk=vigente.pk).update(receta=vencido.receta)
        call_command("purgar_recetas")
        self.assertEqual(Receta.objects.get().usuario, self.cliente)

        Pedido.objects.filter(pk=vigente.pk).update(finalizado_en=hace(13))
        call_command("purgar_recetas")
        self.assertIsNone(Receta.objects.get().usuario)

    def test_la_receta_anonimizada_sobrevive_a_la_baja_del_cliente(self):
        hace_13_meses = timezone.now() - datetime.timedelta(days=30 * 13)
        self._make_pedido(Pedido.Estado.ENTREGADO, hace_13_meses)
        call_command("purgar_recetas")
        self.cliente.delete()
        self.assertEqual(Receta.objects.count(), 1)

    def test_purga_pedido_rechazado_vencido_sin_imagen(self):
        hace_13_meses = timezone.now() - datetime.timedelta(days=30 * 13)
        pedido = self._make_pedido(Pedido.Estado.RECHAZADO, hace_13_meses)
        call_command("purgar_recetas")
        pedido.refresh_from_db()
        self.assertIsNone(pedido.receta)

    def test_purga_pedido_solo_con_imagen_sin_receta_numerica(self):
        hace_13_meses = timezone.now() - datetime.timedelta(days=30 * 13)
        pedido = self._make_pedido(
            Pedido.Estado.ENTREGADO, hace_13_meses, con_receta=False, con_imagen=True
        )
        archivo_path = pedido.receta_imagen.path
        call_command("purgar_recetas")
        pedido.refresh_from_db()
        self.assertFalse(bool(pedido.receta_imagen))
        self.assertFalse(os.path.exists(archivo_path))

    def test_no_purga_pedido_reciente(self):
        hace_2_meses = timezone.now() - datetime.timedelta(days=60)
        pedido = self._make_pedido(Pedido.Estado.ENTREGADO, hace_2_meses)
        call_command("purgar_recetas")
        pedido.refresh_from_db()
        self.assertIsNotNone(pedido.receta)

    def test_no_purga_pedido_pendiente_aunque_sea_antiguo(self):
        """Sin finalizado_en (pedido no entregado/rechazado) nunca se purga, sin importar la fecha."""
        pedido = make_pedido(
            usuario=self.cliente,
            total=Decimal("10000"),
            estado=Pedido.Estado.PENDIENTE_VALIDACION,
            tipo_lente=Pedido.TipoLente.CON_RECETA,
            receta=self._make_receta(),
            finalizado_en=None,
        )
        Pedido.objects.filter(pk=pedido.pk).update(
            fecha=timezone.now() - datetime.timedelta(days=30 * 13)
        )
        call_command("purgar_recetas")
        pedido.refresh_from_db()
        self.assertIsNotNone(pedido.receta)

    def test_pedido_sin_receta_ni_imagen_no_rompe_el_comando(self):
        hace_13_meses = timezone.now() - datetime.timedelta(days=30 * 13)
        pedido = self._make_pedido(Pedido.Estado.ENTREGADO, hace_13_meses, con_receta=False)
        call_command("purgar_recetas")
        pedido.refresh_from_db()
        self.assertEqual(pedido.estado, Pedido.Estado.ENTREGADO)

    def test_dry_run_no_modifica_nada(self):
        hace_13_meses = timezone.now() - datetime.timedelta(days=30 * 13)
        pedido = self._make_pedido(Pedido.Estado.RECHAZADO, hace_13_meses)
        out = io.StringIO()
        call_command("purgar_recetas", "--dry-run", stdout=out)
        pedido.refresh_from_db()
        self.assertIsNotNone(pedido.receta)
        self.assertIn("1 pedido", out.getvalue())
        self.assertIn(f"Pedido #{pedido.pk}", out.getvalue())

    @override_settings(RECETAS_RETENCION_MESES=1)
    def test_retencion_configurable_via_setting(self):
        hace_2_meses = timezone.now() - datetime.timedelta(days=60)
        pedido = self._make_pedido(Pedido.Estado.ENTREGADO, hace_2_meses)
        call_command("purgar_recetas")
        pedido.refresh_from_db()
        self.assertIsNone(pedido.receta)


class AnonimizacionSinRastroTest(TransactionTestCase):
    """Con transacciones reales: PostgreSQL marca cada fila con la que la escribió."""

    def _vencido(self, cliente, esfera):
        receta = Receta.objects.create(
            usuario=cliente, esfera_od=esfera, cilindro_od=Decimal("0"), eje_od=0,
            dnp=Decimal("62"), fecha_emision=datetime.date(2023, 5, 5),
        )
        return make_pedido(
            usuario=cliente, total=Decimal("1000"), estado=Pedido.Estado.ENTREGADO,
            tipo_lente=Pedido.TipoLente.CON_RECETA, receta=receta,
            finalizado_en=timezone.now() - datetime.timedelta(days=30 * 13),
        )

    def test_las_anonimas_no_quedan_marcadas_con_su_pedido(self):
        cliente = make_user("rastro@test.com", "cliente")
        self._vencido(cliente, Decimal("-1.00"))
        call_command("purgar_recetas", stdout=io.StringIO())
        primer_id = Receta.objects.get().pk
        self._vencido(cliente, Decimal("-3.00"))
        call_command("purgar_recetas", stdout=io.StringIO())

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*), count(DISTINCT xmin::text) FROM pedidos_receta "
                "WHERE usuario_id IS NULL"
            )
            self.assertEqual(cursor.fetchone(), (2, 1))
        self.assertFalse(Receta.objects.filter(pk=primer_id).exists())
        self.assertEqual(
            sorted(Receta.objects.values_list("esfera_od", flat=True)),
            [Decimal("-3.00"), Decimal("-1.00")],
        )


# ── Coherencia del seed: pedidos con receta tienen consentimiento ───────────


class SeedDemoCoherenciaTest(TestCase):
    """
    El seed de demo debe dejar el sistema en un estado coherente con las reglas
    de negocio reales: ningún pedido CON_RECETA puede existir sin consentimiento
    otorgado, y todo pedido ENTREGADO/RECHAZADO debe tener finalizado_en (es la
    referencia que usa `purgar_recetas` para la retención).
    """

    def test_seed_demo_deja_consentimiento_y_finalizado_en_coherentes(self):
        call_command("seed_demo")

        con_receta = Pedido.objects.filter(
            detalles__tipo_lente=Pedido.TipoLente.CON_RECETA
        )
        self.assertTrue(con_receta.exists())
        self.assertFalse(con_receta.filter(consentimiento_receta_en__isnull=True).exists())

        finalizados = Pedido.objects.filter(
            estado__in=[Pedido.Estado.ENTREGADO, Pedido.Estado.RECHAZADO]
        )
        self.assertTrue(finalizados.exists())
        self.assertFalse(finalizados.filter(finalizado_en__isnull=True).exists())


# ── El precio sale de la base, nunca del navegador ───────────────────────────


class CheckoutPrecioDeLaBaseTest(TestCase):
    def setUp(self):
        self.prod = make_producto(make_categoria())  # $10.000
        self.cliente = make_user("precio@test.com", "cliente")
        self.client.force_login(self.cliente)

    def _confirmar(self, precio=..., cantidad=2, **kwargs):
        item = {"id": self.prod.pk, "cantidad": cantidad}
        if precio is not ...:
            item["precio"] = precio
        return self.client.post(
            reverse("pedidos:checkout"),
            {"carrito_json": json.dumps([item]), f"tipo_lente_{self.prod.pk}": "neutro"},
            **kwargs,
        )

    def _precios_del_pedido(self):
        pedido = Pedido.objects.get()
        return pedido.total, pedido.detalles.get().precio_unitario

    def test_precio_adulterado_nunca_llega_al_pedido(self):
        for falso in ("1", "0", "-500", 0.01):
            self._confirmar(precio=falso)
        self.assertEqual(Pedido.objects.count(), 0)
        self.prod.refresh_from_db()
        self.assertEqual(self.prod.stock_actual, 10)

    def test_precio_ausente_o_ilegible_se_ignora_y_usa_la_base(self):
        for basura in (..., "abc", "NaN", None, "Infinity"):
            Pedido.objects.all().delete()
            self._confirmar(precio=basura, cantidad=1)
            self.assertEqual(self._precios_del_pedido(), (Decimal("10000"),) * 2, repr(basura))

    def test_carrito_con_precio_viejo_avisa_y_pide_confirmar_de_nuevo(self):
        Producto.objects.filter(pk=self.prod.pk).update(precio=Decimal("12500"))
        r = self._confirmar(precio=10000, follow=True)
        self.assertEqual(Pedido.objects.count(), 0)
        self.assertContains(r, "El precio de Prod Test cambió de $10.000 a $12.500.")
        self.assertContains(r, "confirmá de nuevo")
        # La pantalla recibe el precio vigente para actualizar el carrito...
        self.assertEqual(r.context["precios_actualizados"], {str(self.prod.pk): "12500.00"})
        # ...una sola vez.
        r = self.client.get(reverse("pedidos:checkout"))
        self.assertEqual(r.context["precios_actualizados"], {})
        self._confirmar(precio=12500)
        self.assertEqual(self._precios_del_pedido(), (Decimal("25000"), Decimal("12500")))

    def test_diferencia_de_centavos_se_muestra_con_decimales(self):
        Producto.objects.filter(pk=self.prod.pk).update(precio=Decimal("10000.40"))
        r = self._confirmar(precio=10000, follow=True)
        self.assertContains(r, "cambió de $10000.00 a $10000.40")

    def test_precio_con_otro_formato_pero_igual_valor_no_avisa(self):
        self._confirmar(precio="10000.00", cantidad=1)
        self.assertEqual(Pedido.objects.count(), 1)
