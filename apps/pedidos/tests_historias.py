"""
Historias de usuario del TFG sobre pedidos: demorados (HU-10), orden de trabajo y
aviso de "listo para retirar" (HU-11), volver a comprar (HU-15) y línea de tiempo.
"""

import datetime
import html
import json
import re
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.integracion.webhooks import notificar_pedido_listo, notificar_pedido_validado
from apps.inventario.models import Categoria, Producto

from .models import DetallePedido, Pedido, Receta
from .pdf_utils import _qr_image, generar_orden_trabajo

User = get_user_model()


def usuario(email, rol):
    return User.objects.create_user(
        email=email, username=email.split("@")[0], password="Test@123", rol=rol
    )


class Base(TestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.cliente = usuario("cli@h.com", "cliente")
        self.ventas = usuario("ven@h.com", "ventas")
        self.gerencia = usuario("ger@h.com", "gerencia")
        self.prod = self.producto("Aro", medidas="52-18-140")

    def producto(self, nombre, **extra):
        datos = {"marca": "Marca", "precio": Decimal("10000"), "stock_actual": 10}
        datos.update(extra)
        return Producto.objects.create(nombre=nombre, categoria=self.cat, **datos)

    def pedido(self, *lineas, horas=0, tipo_lente="", **extra):
        """Cada línea es (producto, cantidad) o (producto, cantidad, tipo de lente)."""
        lineas = [(*l, tipo_lente)[:3] for l in lineas or ((self.prod, 1),)]
        extra.setdefault("usuario", self.cliente)
        pedido = Pedido.objects.create(
            total=sum(p.precio * c for p, c, _ in lineas),
            fecha=timezone.now() - datetime.timedelta(hours=horas),
            **extra,
        )
        for producto, cantidad, tipo in lineas:
            DetallePedido.objects.create(
                pedido=pedido,
                producto=producto,
                cantidad=cantidad,
                precio_unitario=producto.precio,
                tipo_lente=tipo,
            )
        return pedido

    def receta(self, **extra):
        datos = {
            "esfera_od": Decimal("-2"), "cilindro_od": Decimal("0"), "eje_od": 0,
            "esfera_oi": Decimal("-2"), "cilindro_oi": Decimal("-0.5"), "eje_oi": 90,
            "dnp": Decimal("64"), "fecha_emision": datetime.date(2026, 1, 15),
        }
        datos.update(extra)
        return Receta.objects.create(usuario=self.cliente, **datos)

    def mensajes(self, respuesta):
        return [str(m) for m in get_messages(respuesta.wsgi_request)]


# ── HU-10: pedidos demorados ────────────────────────────────────────────────


class PedidosDemoradosTest(Base):
    def setUp(self):
        super().setUp()
        self.viejo = self.pedido(horas=13)
        self.nuevo = self.pedido(horas=11)
        self.validado = self.pedido(horas=40, estado=Pedido.Estado.EN_PROCESO)
        self.url = reverse("pedidos:operativo")

    def test_solo_los_pendientes_de_mas_de_12_horas_estan_demorados(self):
        self.assertEqual(
            [p.demorado for p in (self.viejo, self.nuevo, self.validado)], [True, False, False]
        )

    def test_ventas_y_gerencia_ven_aviso_etiqueta_y_fila_resaltada(self):
        for quien in (self.ventas, self.gerencia):
            self.client.force_login(quien)
            r = self.client.get(self.url)
            self.assertEqual(r.context["cantidad_demorados"], 1)
            texto = " ".join(r.content.decode().split())
            self.assertIn("Hay 1 pedido pendiente hace más de 12 horas", texto)
            self.assertContains(r, 'class="table-warning"', count=1)
            self.assertContains(r, ">Demorado</span>", count=1)
            self.assertContains(r, "?demorados=1")

    def test_el_enlace_filtra_solo_los_demorados(self):
        self.client.force_login(self.ventas)
        r = self.client.get(self.url, {"demorados": "1"})
        self.assertEqual(list(r.context["pedidos"]), [self.viejo])

    def test_el_aviso_cuenta_todos_aunque_haya_otro_filtro(self):
        self.client.force_login(self.ventas)
        r = self.client.get(self.url, {"estado": "en_proceso"})
        self.assertEqual(r.context["cantidad_demorados"], 1)

    def test_sin_demorados_no_hay_aviso(self):
        self.viejo.delete()
        self.client.force_login(self.ventas)
        r = self.client.get(self.url)
        self.assertNotContains(r, "Prioridad alta")

    @override_settings(PEDIDO_DEMORADO_HORAS=10)
    def test_el_umbral_es_configurable(self):
        self.client.force_login(self.ventas)
        r = self.client.get(self.url)
        self.assertEqual(r.context["cantidad_demorados"], 2)
        self.assertContains(r, "hace más de 10 horas")


# ── HU-11: orden de trabajo ─────────────────────────────────────────────────


class OrdenDeTrabajoTest(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.gerencia)

    def _pdf(self, pedido):
        # Sin compresión para poder leer el texto dentro del PDF.
        with patch("reportlab.rl_config.pageCompression", 0):
            return self.client.get(reverse("pedidos:orden_trabajo_pdf", args=[pedido.pk]))

    def test_el_qr_lleva_la_url_del_pedido_y_no_el_email(self):
        pedido = self.pedido(tipo_lente="neutro")
        with patch("apps.pedidos.pdf_utils._qr_image", wraps=_qr_image) as qr:
            r = self._pdf(pedido)
        dato = qr.call_args.args[0]
        detalle = reverse("pedidos:pedido_detalle", args=[pedido.pk])
        self.assertEqual(dato, f"http://testserver{detalle}")
        self.assertNotIn(self.cliente.email, dato)
        self.assertIn(b"requiere sesi", r.content)

        # Sin sesión, el login devuelve al pedido escaneado
        self.client.logout()
        login = f"{settings.LOGIN_URL}?next={detalle}"
        self.assertRedirects(self.client.get(dato), login)
        r = self.client.post(login, {"email": self.ventas.email, "password": "Test@123"})
        self.assertRedirects(r, detalle)

    def test_incluye_las_medidas_de_cada_armazon(self):
        otro = self.producto("Otro", medidas="55-17-145")
        r = self._pdf(self.pedido((self.prod, 1), (otro, 1), tipo_lente="neutro"))
        self.assertEqual(r["Content-Type"], "application/pdf")
        for texto in (b"Medidas", b"52-18-140", b"55-17-145"):
            self.assertIn(texto, r.content)

    def test_importes_y_fecha_con_el_formato_del_sistema(self):
        r = self._pdf(self.pedido((self.prod, 2), tipo_lente="con_receta", receta=self.receta()))
        for texto in (b"$10.000", b"$20.000", b"15/01/2026"):
            self.assertIn(texto, r.content)
        self.assertNotIn(b"10,000", r.content)

    def test_titulo_del_documento_y_receta_con_coma_decimal(self):
        pedido = self.pedido(tipo_lente="con_receta", receta=self.receta())
        r = self._pdf(pedido)
        self.assertIn(f"(Orden de trabajo #{pedido.pk:05d})".encode(), r.content)
        for texto in (b"-2,00 D", b"-0,50 D", b"64,00 mm"):
            self.assertIn(texto, r.content)
        self.assertNotIn(b"-2.00 D", r.content)
        self.assertNotIn(b"64.00 mm", r.content)

    def test_con_receta_completa_se_genera_aunque_haya_valores_en_cero(self):
        r = self._pdf(self.pedido(tipo_lente="con_receta", receta=self.receta()))
        self.assertEqual(r.status_code, 200)

    def test_sin_datos_de_receta_no_se_genera_y_dice_que_falta(self):
        pedido = self.pedido(tipo_lente="con_receta")
        r = self._pdf(pedido)
        self.assertRedirects(r, reverse("pedidos:pedido_detalle", args=[pedido.pk]))
        mensaje = self.mensajes(r)[0]
        for dato in ("esfera OD", "cilindro OD", "eje OD", "esfera OI", "eje OI", "DNP"):
            self.assertIn(dato, mensaje)

    def test_receta_sin_ojo_izquierdo_lista_solo_lo_que_falta(self):
        receta = self.receta(esfera_oi=None, cilindro_oi=None, eje_oi=None)
        r = self._pdf(self.pedido(tipo_lente="con_receta", receta=receta))
        self.assertEqual(r.status_code, 302)
        self.assertIn("(esfera OI, cilindro OI, eje OI).", self.mensajes(r)[0])


    def test_sin_receta_dice_el_tipo_de_lente_y_que_no_la_requiere(self):
        for tipo in Pedido.TipoLente:
            if tipo == Pedido.TipoLente.CON_RECETA:
                continue
            with self.subTest(tipo=tipo):
                r = self._pdf(self.pedido(tipo_lente=tipo))
                self.assertIn(tipo.label.split("(")[0].strip().split(" de ")[0].encode(), r.content)
                criterio = (
                    b"cristales actuales del cliente"
                    if tipo == Pedido.TipoLente.RECAMBIO
                    else b"no requiere receta de graduaci"
                )
                self.assertIn(criterio, r.content)
                self.assertNotIn(b"ATENCION", r.content)
                self.assertNotIn(b"anonimizada", r.content)

    def test_purgado_genera_la_orden_con_el_aviso_de_anonimizada(self):
        pedido = self.pedido(
            tipo_lente="con_receta", estado="entregado", receta_anonimizada_en=timezone.now()
        )
        r = self._pdf(pedido)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertIn(b"Receta anonimizada por pol", r.content)
        for texto in (b"ATENCION", b"no requiere receta", b"Esfera"):
            self.assertNotIn(texto, r.content)
        self.assertIn(b"52-18-140", r.content)

    def test_el_aviso_de_receta_faltante_es_solo_para_con_receta(self):
        # La vista no deja generar la orden sin datos: se prueba el generador.
        with patch("reportlab.rl_config.pageCompression", 0):
            pdf = generar_orden_trabajo(self.pedido(tipo_lente="con_receta"), "http://x/")
        self.assertIn(b"ATENCION: Receta no digitalizada", pdf)
        self.assertNotIn(b"no requiere receta", pdf)


class RecambioDeArmazonTest(Base):
    def test_detalle_comprobante_y_orden_usan_el_mismo_criterio(self):
        pedido = self.pedido(tipo_lente="recambio", estado="en_proceso")
        criterio = "se colocan los cristales actuales del cliente, sin nueva graduación"
        paginas = (
            (self.gerencia, "pedidos:pedido_detalle"),
            (self.cliente, "pedidos:comprobante"),
        )
        for quien, vista in paginas:
            with self.subTest(vista=vista):
                self.client.force_login(quien)
                r = self.client.get(reverse(vista, args=[pedido.pk]))
                self.assertContains(r, criterio)
                self.assertNotContains(r, "no requiere receta")
        with patch("reportlab.rl_config.pageCompression", 0):
            pdf = generar_orden_trabajo(pedido, "http://x/")
        self.assertIn(b"cristales actuales del cliente", pdf)
        self.assertNotIn(b"no requiere receta", pdf)


class FechaDeEmisionTest(Base):
    def test_comprobante_y_detalle_la_muestran_en_dd_mm_aaaa(self):
        receta = self.receta(fecha_emision=datetime.date(2026, 3, 5))
        pedido = self.pedido(tipo_lente="con_receta", receta=receta)
        for quien, vista in ((self.cliente, "comprobante"), (self.gerencia, "pedido_detalle")):
            with self.subTest(vista=vista):
                self.client.force_login(quien)
                r = self.client.get(reverse(f"pedidos:{vista}", args=[pedido.pk]))
                self.assertContains(r, "05/03/2026")


# ── HU-15: historial cronológico ────────────────────────────────────────────


class HistorialCronologicoTest(Base):
    def setUp(self):
        super().setUp()
        # Creados desordenados: el número de pedido no coincide con la fecha
        por_antiguedad = {horas: self.pedido(horas=horas).pk for horas in (48, 1, 500, 24)}
        self.esperado = [por_antiguedad[h] for h in (1, 24, 48, 500)]

    def _listados(self, quien, **filtros):
        self.client.force_login(quien)
        r = self.client.get(reverse("pedidos:historial"), filtros)
        return [p.pk for p in r.context["pedidos"]]

    def test_el_cliente_los_ve_del_mas_reciente_al_mas_antiguo(self):
        self.assertEqual(self._listados(self.cliente), self.esperado)

    def test_gerencia_tambien_con_y_sin_busqueda(self):
        self.assertEqual(self._listados(self.gerencia), self.esperado)
        self.assertEqual(self._listados(self.gerencia, q="cli@"), self.esperado)


# ── HU-11: aviso de "listo para retirar" ────────────────────────────────────


@patch("apps.pedidos.views.notificar_pedido_listo")
class DisparoPedidoListoTest(Base):
    def _marcar(self, pedido, quien=None):
        self.client.force_login(quien or self.gerencia)
        return self.client.post(reverse("pedido-listo", args=[pedido.pk]))

    def test_al_pasar_a_listo_se_avisa_una_sola_vez(self, aviso):
        pedido = self.pedido(estado=Pedido.Estado.EN_PROCESO)
        self.assertEqual(self._marcar(pedido).status_code, 200)
        self.assertEqual(self._marcar(pedido).status_code, 400)
        aviso.assert_called_once()
        self.assertEqual(aviso.call_args[0][0].pk, pedido.pk)

    def test_no_se_avisa_si_la_transicion_no_es_valida_o_no_hay_permiso(self, aviso):
        self._marcar(self.pedido())
        self._marcar(self.pedido(estado=Pedido.Estado.EN_PROCESO), quien=self.ventas)
        aviso.assert_not_called()


@patch("apps.integracion.webhooks._post_webhook")
class PayloadPedidoListoTest(Base):
    def _payload(self, post, pedido):
        notificar_pedido_listo(pedido)
        ruta, datos = post.call_args[0]
        self.assertEqual(ruta, "pedido-listo")
        return datos

    def test_con_sena_pagada_informa_el_saldo(self, post):
        pedido = self.pedido(tipo_lente="con_receta", sena_pagada=True)
        datos = self._payload(post, pedido)
        self.assertEqual(datos["usuario_email"], "cli@h.com")
        self.assertEqual(datos["detalle_pago"], "Saldo a abonar en el local: $6.000.")

    def test_sin_sena_el_saldo_es_el_total(self, post):
        datos = self._payload(post, self.pedido(tipo_lente="neutro"))
        self.assertEqual(datos["detalle_pago"], "Saldo a abonar en el local: $10.000.")

    def test_el_workflow_de_n8n_esta_para_provisionar(self, post):
        flujos = {}
        for ruta in Path(settings.BASE_DIR, "n8n", "workflows").glob("*.json"):
            flujo = json.loads(ruta.read_text(encoding="utf-8"))
            self.assertEqual(flujo["id"], ruta.stem)  # el entrypoint publica por nombre de archivo
            flujos[flujo["name"]] = flujo
        webhook, correo = flujos["pedido-listo"]["nodes"]
        self.assertEqual(webhook["parameters"]["path"], "pedido-listo")
        self.assertIn("está listo para retirar", correo["parameters"]["subject"])


# ── HU-15: volver a comprar ─────────────────────────────────────────────────


class VolverAComprarTest(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.cliente)

    def _recomprar(self, pedido):
        return self.client.post(reverse("pedidos:volver_a_comprar", args=[pedido.pk]))

    def _carrito(self):
        return self.client.get(reverse("pedidos:carrito")).context["recompra"]

    def test_agrega_con_precio_actual_y_cantidades_del_pedido(self):
        pedido = self.pedido((self.prod, 2), estado=Pedido.Estado.ENTREGADO)
        Producto.objects.filter(pk=self.prod.pk).update(precio=Decimal("12500"))
        # Sin seguir la redirección: abrir el carrito consume la lista.
        self.assertRedirects(
            self._recomprar(pedido), reverse("pedidos:carrito"), fetch_redirect_response=False
        )
        self.assertEqual(
            self._carrito(),
            [{"id": self.prod.pk, "nombre": "Aro", "precio": 12500.0, "cantidad": 2, "stock": 10}],
        )
        self.assertEqual(self._carrito(), [])  # se entrega una sola vez

    def test_limita_al_stock_y_avisa_los_que_quedan_afuera(self):
        sin_stock = self.producto("Agotado")
        baja = self.producto("Discontinuado")
        pedido = self.pedido((self.prod, 5), (sin_stock, 1), (baja, 1))
        Producto.objects.filter(pk=self.prod.pk).update(stock_actual=3)
        Producto.objects.filter(pk=sin_stock.pk).update(stock_actual=0)
        Producto.objects.filter(pk=baja.pk).update(activo=False)
        mensaje = self.mensajes(self._recomprar(pedido))[0]
        self.assertIn("Agotado", mensaje)
        self.assertIn("Discontinuado", mensaje)
        self.assertEqual([(i["nombre"], i["cantidad"]) for i in self._carrito()], [("Aro", 3)])

    def test_no_se_puede_con_un_pedido_ajeno(self):
        otro = usuario("otro@h.com", "cliente")
        self.assertEqual(self._recomprar(self.pedido(usuario=otro)).status_code, 404)

    def test_solo_rol_cliente_y_solo_por_post(self):
        pedido = self.pedido()
        for quien in (self.ventas, self.gerencia):
            self.client.force_login(quien)
            self.assertEqual(self._recomprar(pedido).status_code, 403)
        self.client.force_login(self.cliente)
        r = self.client.get(reverse("pedidos:volver_a_comprar", args=[pedido.pk]))
        self.assertEqual(r.status_code, 405)

    def test_el_boton_esta_en_mis_pedidos_y_en_el_comprobante(self):
        pedido = self.pedido()
        accion = reverse("pedidos:volver_a_comprar", args=[pedido.pk])
        for url in (reverse("pedidos:historial"), reverse("pedidos:comprobante", args=[pedido.pk])):
            self.assertContains(self.client.get(url), accion)
        self.client.force_login(self.gerencia)
        self.assertNotContains(self.client.get(reverse("pedidos:historial")), "Volver a comprar")

    def test_revisar_un_comprobante_viejo_no_vacia_el_carrito(self):
        self.client.post(
            reverse("pedidos:checkout"),
            {"carrito_json": json.dumps([{"id": self.prod.pk, "cantidad": 1}]), f"tipo_lente_{self.prod.pk}": "neutro"},
        )
        url = reverse("pedidos:comprobante", args=[Pedido.objects.get().pk])
        vaciar = 'localStorage.removeItem("carrito")'
        self.assertContains(self.client.get(url), vaciar)  # recién comprado
        self.assertNotContains(self.client.get(url), vaciar)  # consultado después


# ── Línea de tiempo ─────────────────────────────────────────────────────────


class LineaDeTiempoTest(Base):
    PASOS = ["Pendiente de validación", "En proceso", "Listo para retirar", "Entregado"]

    def _paginas(self, pedido):
        self.client.force_login(self.ventas)
        detalle = self.client.get(reverse("pedidos:pedido_detalle", args=[pedido.pk]))
        self.client.force_login(self.cliente)
        comprobante = self.client.get(reverse("pedidos:comprobante", args=[pedido.pk]))
        return [r.content.decode() for r in (detalle, comprobante)]

    def test_los_pasos_son_exactamente_los_estados_reales(self):
        for estado in ("pendiente_validacion", "en_proceso", "listo_retirar", "entregado"):
            for pagina in self._paginas(self.pedido(estado=estado)):
                pasos = [
                    html.unescape(p).replace("\xa0", " ")
                    for p in re.findall(r'class="pt-label">([^<]+)<', pagina)
                ]
                self.assertEqual(pasos, self.PASOS, estado)

    def test_rechazado_se_muestra_con_el_motivo_una_vez(self):
        pedido = self.pedido(estado="rechazado", motivo_rechazo="Receta vencida")
        for pagina in self._paginas(pedido):
            self.assertIn("<strong>Rechazado</strong> — Motivo: Receta vencida", pagina)
            self.assertEqual(pagina.count("Receta vencida"), 1)
            self.assertNotIn('class="pt-label"', pagina)
            self.assertNotIn("¡Pedido registrado!", pagina)


# ── Retención: purga programada desde n8n ───────────────────────────────────


@override_settings(TOKEN_INTERNO="secreto-de-prueba", RECETAS_RETENCION_MESES=12)
class PurgaInternaTest(Base):
    URL = "/api/interno/purgar-recetas/"

    def setUp(self):
        super().setUp()
        hace = lambda meses: timezone.now() - datetime.timedelta(days=30 * meses)
        datos = {"estado": "entregado", "tipo_lente": "con_receta"}
        self.vencido = self.pedido(receta=self.receta(), finalizado_en=hace(13), **datos)
        self.vigente = self.pedido(receta=self.receta(), finalizado_en=hace(2), **datos)

    def _post(self, **extra):
        return self.client.post(self.URL, **extra)

    def _nada_se_borro(self):
        self.assertEqual(Receta.objects.count(), 2)

    def test_la_url_es_la_publicada(self):
        self.assertEqual(reverse("integracion:purgar_recetas"), self.URL)

    def test_sin_token_o_con_otro_devuelve_403_y_no_borra(self):
        self.assertEqual(self._post().status_code, 403)
        self.assertEqual(self._post(HTTP_X_TOKEN_INTERNO="otro").status_code, 403)
        self._nada_se_borro()

    def test_una_sesion_de_usuario_no_alcanza(self):
        self.client.force_login(self.gerencia)
        self.assertEqual(self._post().status_code, 403)
        self._nada_se_borro()

    @override_settings(TOKEN_INTERNO="")
    def test_sin_token_configurado_rechaza_todo(self):
        self.assertEqual(self._post(HTTP_X_TOKEN_INTERNO="").status_code, 403)
        self._nada_se_borro()

    def test_solo_acepta_post(self):
        r = self.client.get(self.URL, HTTP_X_TOKEN_INTERNO="secreto-de-prueba")
        self.assertEqual(r.status_code, 405)
        self._nada_se_borro()

    def test_con_token_purga_solo_lo_vencido(self):
        # Como n8n: sin sesión y sin token CSRF.
        cliente = Client(enforce_csrf_checks=True)
        r = cliente.post(self.URL, HTTP_X_TOKEN_INTERNO="secreto-de-prueba")
        self.assertEqual(r.json(), {"recetas_purgadas": 1})
        self.vencido.refresh_from_db()
        self.vigente.refresh_from_db()
        self.assertIsNone(self.vencido.receta)
        self.assertIsNotNone(self.vigente.receta)
        self.assertEqual(self._post(HTTP_X_TOKEN_INTERNO="secreto-de-prueba").json(), {"recetas_purgadas": 0})

    def test_el_workflow_programado_llama_al_endpoint_a_las_3(self):
        ruta = Path(settings.BASE_DIR, "n8n", "workflows", "PurgaRecetas4Kd9.json")
        flujo = json.loads(ruta.read_text(encoding="utf-8"))
        self.assertEqual(flujo["id"], ruta.stem)
        horario, llamada = flujo["nodes"]
        self.assertEqual(horario["parameters"]["rule"]["interval"][0]["triggerAtHour"], 3)
        self.assertTrue(llamada["parameters"]["url"].endswith(self.URL))
        self.assertEqual(llamada["parameters"]["method"], "POST")


# ── Tipo de lente por armazón ───────────────────────────────────────────────


class TipoDeLentePorArmazonTest(Base):
    def setUp(self):
        super().setUp()
        self.otro = self.producto("Segundo", precio=Decimal("25000"))

    def mixto(self, **extra):
        return self.pedido((self.prod, 1, "con_receta"), (self.otro, 1, "filtro_azul"), **extra)

    def _checkout(self, tipo, tipo_otro, **extra):
        self.client.force_login(self.cliente)
        datos = {
            "carrito_json": json.dumps(
                [{"id": self.prod.pk, "cantidad": 1}, {"id": self.otro.pk, "cantidad": 1}]
            ),
            f"tipo_lente_{self.prod.pk}": tipo,
            f"tipo_lente_{self.otro.pk}": tipo_otro,
        }
        datos.update(extra)
        return self.client.post(reverse("pedidos:checkout"), datos)

    RECETA = {
        "consentimiento_receta": "on",
        "esfera_od": "-2.50", "cilindro_od": "-0.75", "eje_od": "170",
        "esfera_oi": "-2.25", "cilindro_oi": "-0.50", "eje_oi": "175",
        "dnp": "64", "fecha_emision": "2026-01-15",
    }

    def test_la_sena_es_el_40_por_ciento_del_total_del_pedido_mixto(self):
        pedido = self.mixto()
        self.assertEqual(pedido.total, Decimal("35000"))
        self.assertTrue(pedido.requiere_receta)
        self.assertTrue(pedido.requiere_sena)
        self.assertEqual(pedido.sena_monto, Decimal("14000"))  # no 4.000 del renglón con receta
        self.assertEqual(pedido.saldo, Decimal("21000"))

    def test_validar_exige_la_sena_solo_si_algun_armazon_lleva_receta(self):
        con = self.mixto()
        sin = self.pedido((self.prod, 1, "neutro"), (self.otro, 1, "filtro_azul"))
        self.assertEqual((sin.requiere_sena, sin.sena_monto), (False, Decimal("0")))
        self.client.force_login(self.ventas)
        validar = lambda p: self.client.post(reverse("pedido-validar", args=[p.pk])).status_code
        self.assertEqual(validar(sin), 200)
        self.assertEqual(validar(con), 400)
        con.sena_pagada = True
        con.save()
        self.assertEqual(validar(con), 400)  # con seña, pero sin la graduación cargada
        con.receta = self.receta()
        con.save()
        self.assertEqual(validar(con), 200)

    def test_checkout_con_dos_tipos_guarda_cada_renglon_y_una_sola_receta(self):
        r = self._checkout("con_receta", "filtro_azul", **self.RECETA)
        pedido = Pedido.objects.get()
        self.assertRedirects(
            r, reverse("pedidos:comprobante", args=[pedido.pk]), fetch_redirect_response=False
        )
        self.assertEqual(
            {d.producto_id: d.tipo_lente for d in pedido.detalles.all()},
            {self.prod.pk: "con_receta", self.otro.pk: "filtro_azul"},
        )
        self.assertEqual(Receta.objects.count(), 1)
        self.assertIsNotNone(pedido.consentimiento_receta_en)
        self.assertEqual(pedido.sena_monto, Decimal("14000"))

    def test_checkout_con_un_solo_armazon_con_receta_exige_consentimiento(self):
        datos = {**self.RECETA, "consentimiento_receta": ""}
        self._checkout("filtro_azul", "con_receta", **datos)
        self.assertFalse(Pedido.objects.exists())

    def test_checkout_sin_armazones_con_receta_no_guarda_receta(self):
        self._checkout("neutro", "recambio", **self.RECETA)
        pedido = Pedido.objects.get()
        self.assertIsNone(pedido.receta)
        self.assertIsNone(pedido.consentimiento_receta_en)
        self.assertFalse(Receta.objects.exists())

    def test_checkout_exige_un_tipo_valido_en_cada_armazon(self):
        for tipo_otro in ("", "descanso", "otra_cosa"):
            with self.subTest(tipo=tipo_otro):
                r = self._checkout("neutro", tipo_otro)
                self.assertRedirects(r, reverse("pedidos:checkout"), fetch_redirect_response=False)
                self.assertFalse(Pedido.objects.exists())

    def test_las_pantallas_muestran_el_tipo_de_cada_renglon(self):
        pedido = self.mixto(receta=self.receta())
        for quien, ruta, args in (
            (self.cliente, "pedidos:comprobante", [pedido.pk]),
            (self.ventas, "pedidos:operativo", []),
            (self.ventas, "pedidos:pedido_detalle", [pedido.pk]),
        ):
            with self.subTest(ruta=ruta):
                self.client.force_login(quien)
                r = self.client.get(reverse(ruta, args=args))
                self.assertContains(r, "Con receta")
                self.assertContains(r, "Filtro de luz azul")
        self.assertContains(r, "Segundo: Filtro de luz azul — no requiere receta de graduación.")
        self.assertNotContains(r, "Aro: Con receta —")

    def test_mis_pedidos_dice_varios_si_hay_mas_de_un_tipo(self):
        self.mixto()
        self.client.force_login(self.cliente)
        self.assertContains(self.client.get(reverse("pedidos:historial")), "Varios")

    def test_dos_renglones_del_mismo_tipo_no_son_varios(self):
        pedido = self.pedido((self.prod, 1), (self.otro, 1), tipo_lente="neutro")
        self.assertEqual(pedido.tipo_lente_resumen, "Lente neutro (sin aumento)")
        self.assertEqual(len(pedido.notas_sin_receta), 1)

    def test_orden_de_trabajo_por_renglon(self):
        self.client.force_login(self.gerencia)
        pedido = self.mixto(receta=self.receta())
        with patch("reportlab.rl_config.pageCompression", 0):
            r = self.client.get(reverse("pedidos:orden_trabajo_pdf", args=[pedido.pk]))
        for texto in (b"Lente: Con receta", b"Lente: Filtro de luz azul", b"Esfera", b"Segundo: Filtro"):
            self.assertIn(texto, r.content)
        self.assertIn(b"no requiere receta", r.content)

    @override_settings(N8N_WEBHOOK_BASE="http://n8n-test:5678/webhook")
    @patch("apps.integracion.webhooks.requests.post")
    def test_correos_y_csv_detallan_los_lentes(self, post):
        pedido = self.mixto()
        lentes = "Aro: Con receta; Segundo: Filtro de luz azul"
        for notificar in (notificar_pedido_validado, notificar_pedido_listo):
            notificar(pedido)
            self.assertEqual(post.call_args[1]["json"]["lentes"], lentes)
        for ruta in Path(settings.BASE_DIR, "n8n", "workflows").glob("*.json"):
            if ruta.stem in ("IyWJlgLVUASUDwIP", "PedidoListo7Qm2x"):
                self.assertIn("$json.body.lentes", ruta.read_text(encoding="utf-8"), ruta.stem)
        self.client.force_login(self.gerencia)
        r = self.client.get(reverse("dashboard:export_csv") + "?periodo=todo")
        self.assertIn(lentes, r.content.decode("utf-8-sig"))


class MigracionTipoDeLenteTest(TransactionTestCase):
    """El tipo de lente del pedido pasa a sus renglones sin perderse."""

    ANTES = ("pedidos", "0010_pedido_receta_anonimizada_en")

    def _migrar(self, destino=None):
        """Lleva pedidos a `destino` (None = lo último) y devuelve los modelos de ese momento."""
        ejecutor = MigrationExecutor(connection)
        hojas = ejecutor.loader.graph.leaf_nodes()
        objetivos = [destino] if destino else hojas
        ejecutor.migrate(objetivos)
        ejecutor.loader.build_graph()
        estado = [n for n in hojas if not destino or n[0] != "pedidos"]
        return ejecutor.loader.project_state(estado + ([destino] if destino else [])).apps

    def tearDown(self):
        self._migrar()

    def test_cada_renglon_hereda_el_tipo_de_su_pedido(self):
        viejos = self._migrar(self.ANTES)
        Pedido = viejos.get_model("pedidos", "Pedido")
        DetallePedido = viejos.get_model("pedidos", "DetallePedido")
        cliente = viejos.get_model("cuentas", "CustomUser").objects.create(
            username="mig", email="mig@h.com", rol="cliente"
        )
        categoria = viejos.get_model("inventario", "Categoria").objects.create(nombre="C")
        producto = viejos.get_model("inventario", "Producto").objects.create(
            nombre="P", marca="M", precio=Decimal("100"), stock_actual=1, categoria=categoria
        )
        esperados = {}
        for tipo in ("con_receta", "filtro_azul", "descanso", "recambio", "neutro", ""):
            pedido = Pedido.objects.create(usuario=cliente, total=Decimal("200"), tipo_lente=tipo)
            for _ in range(2):
                DetallePedido.objects.create(
                    pedido=pedido, producto=producto, cantidad=1, precio_unitario=Decimal("100")
                )
            esperados[pedido.pk] = tipo

        # Un tipo sin renglones donde guardarlo frena la migración en vez de perderse
        huerfano = Pedido.objects.create(usuario=cliente, total=Decimal("1"), tipo_lente="neutro")
        with self.assertRaisesMessage(RuntimeError, str(huerfano.pk)):
            self._migrar()
        self._migrar(self.ANTES)
        Pedido.objects.filter(pk=huerfano.pk).delete()

        nuevos = self._migrar()
        renglones = nuevos.get_model("pedidos", "DetallePedido").objects.all()
        self.assertEqual(renglones.count(), 12)
        for r in renglones:
            self.assertEqual(r.tipo_lente, esperados[r.pedido_id], r.pedido_id)
