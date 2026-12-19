import math
import re
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.inventario.models import Categoria, Producto

from .models import EventoVTO
from .vto_math import (
    calcular_ancho_frame,
    calcular_angulo_ocular,
    calcular_ipd_px,
    recuadro_con_contenido,
)

User = get_user_model()


def make_user(email, rol, password="Test@1234"):
    return User.objects.create_user(
        email=email,
        username=email.split("@")[0],
        password=password,
        rol=rol,
    )


def make_producto(cat, nombre="Armazón VTO", precio="25000"):
    return Producto.objects.create(
        nombre=nombre,
        marca="MarcaVTO",
        precio=Decimal(precio),
        stock_actual=10,
        stock_minimo=2,
        categoria=cat,
    )


# ── Matemática de escala (HU-06/07) ──────────────────────────────────────────


class EscalaVTOTest(TestCase):
    """
    Verifica la función calcular_ancho_frame:
    el overlay debe escalar proporcionalmente al IPD medido en píxeles.
    """

    def test_ipd_igual_referencia_devuelve_ancho_frame_nominal(self):
        # 63 px IPD con ratio 140/63 → exactamente 140 px de ancho de frame
        resultado = calcular_ancho_frame(63.0, frame_mm=140.0, ipd_mm=63.0)
        self.assertAlmostEqual(resultado, 140.0, places=5)

    def test_escala_lineal_proporcional_al_ipd(self):
        ancho_60 = calcular_ancho_frame(60.0)
        ancho_120 = calcular_ancho_frame(120.0)
        self.assertAlmostEqual(ancho_120, ancho_60 * 2, places=5)

    def test_ipd_mayor_produce_frame_mas_ancho(self):
        self.assertGreater(calcular_ancho_frame(90), calcular_ancho_frame(70))

    def test_ipd_cero_lanza_valor_error(self):
        with self.assertRaises(ValueError):
            calcular_ancho_frame(0.0)

    def test_ipd_negativo_lanza_valor_error(self):
        with self.assertRaises(ValueError):
            calcular_ancho_frame(-10.0)

    def test_frame_personalizado_escala_correctamente(self):
        # Frame de 120 mm con IPD de referencia 60 mm
        resultado = calcular_ancho_frame(60.0, frame_mm=120.0, ipd_mm=60.0)
        self.assertAlmostEqual(resultado, 120.0, places=5)


# ── Matemática de rotación (HU-07) ───────────────────────────────────────────


class AnguloOcularVTOTest(TestCase):
    """
    Verifica la función calcular_angulo_ocular:
    el canvas debe rotarse según la inclinación del eje inter-pupilar.
    """

    def test_ojos_perfectamente_horizontales_angulo_cero(self):
        angulo = calcular_angulo_ocular(100, 200, 200, 200)
        self.assertAlmostEqual(angulo, 0.0, places=9)

    def test_ojo_derecho_mas_bajo_angulo_positivo(self):
        # right_y > left_y → eje inclinado hacia abajo a la derecha
        angulo = calcular_angulo_ocular(0, 0, 100, 50)
        self.assertGreater(angulo, 0)

    def test_ojo_derecho_mas_alto_angulo_negativo(self):
        angulo = calcular_angulo_ocular(0, 100, 100, 50)
        self.assertLess(angulo, 0)

    def test_inclinacion_45_grados_exacta(self):
        angulo = calcular_angulo_ocular(0, 0, 100, 100)
        self.assertAlmostEqual(angulo, math.pi / 4, places=9)

    def test_inclinacion_menos_45_grados(self):
        angulo = calcular_angulo_ocular(0, 100, 100, 0)
        self.assertAlmostEqual(angulo, -math.pi / 4, places=9)

    def test_angulo_en_rango_correcto(self):
        angulo = calcular_angulo_ocular(50, 120, 180, 110)
        self.assertGreaterEqual(angulo, -math.pi)
        self.assertLessEqual(angulo, math.pi)


# ── IPD en píxeles ────────────────────────────────────────────────────────────


class IPDCalculoTest(TestCase):
    def test_ojos_separados_100px_horizontalmente(self):
        ipd = calcular_ipd_px(0, 0, 100, 0)
        self.assertAlmostEqual(ipd, 100.0, places=5)

    def test_triangulo_pitagoras_3_4_5(self):
        ipd = calcular_ipd_px(0, 0, 30, 40)
        self.assertAlmostEqual(ipd, 50.0, places=5)

    def test_ipd_simetrico(self):
        ipd1 = calcular_ipd_px(0, 0, 80, 0)
        ipd2 = calcular_ipd_px(80, 0, 0, 0)
        self.assertAlmostEqual(ipd1, ipd2, places=9)


# ── Modelo EventoVTO (HU-13) ──────────────────────────────────────────────────


class EventoVTOModelTest(TestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.user = make_user("vto@test.com", "cliente")
        self.prod = make_producto(self.cat)

    def test_creacion_evento(self):
        ev = EventoVTO.objects.create(usuario=self.user, producto=self.prod)
        self.assertIsNotNone(ev.pk)
        self.assertIsNotNone(ev.timestamp)

    def test_str_contiene_usuario_y_producto(self):
        ev = EventoVTO.objects.create(usuario=self.user, producto=self.prod)
        self.assertIn(str(self.user), str(ev))

    def test_ordenamiento_por_timestamp_desc(self):
        EventoVTO.objects.create(usuario=self.user, producto=self.prod)
        ev2 = EventoVTO.objects.create(usuario=self.user, producto=self.prod)
        eventos = list(EventoVTO.objects.all())
        self.assertEqual(eventos[0].pk, ev2.pk)


# ── API POST /api/vto/evento/ (HU-13) ─────────────────────────────────────────


class EventoVTOAPITest(TestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.cliente = make_user("cliente_vto@test.com", "cliente")
        self.ventas = make_user("ventas_vto@test.com", "ventas")
        self.prod = make_producto(self.cat)
        self.prod.imagen_vto = "vto/frames/prueba.png"
        self.prod.save()
        self.client = Client()

    def _post(self, user, data):
        self.client.force_login(user)
        return self.client.post(
            "/api/vto/evento/",
            data,
            content_type="application/json",
        )

    def test_crea_evento_correctamente(self):
        r = self._post(self.cliente, {"producto_id": self.prod.pk})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(EventoVTO.objects.count(), 1)
        ev = EventoVTO.objects.first()
        self.assertEqual(ev.producto_id, self.prod.pk)
        self.assertEqual(ev.usuario_id, self.cliente.pk)

    def test_respuesta_incluye_id_y_timestamp(self):
        r = self._post(self.cliente, {"producto_id": self.prod.pk})
        data = r.json()
        self.assertIn("id", data)
        self.assertIn("timestamp", data)

    def test_sin_producto_id_devuelve_400(self):
        r = self._post(self.cliente, {})
        self.assertEqual(r.status_code, 400)

    def test_producto_id_no_numerico_devuelve_400_con_mensaje(self):
        cuerpos = [{"producto_id": v} for v in ("abc", "", None, -1, 1.5, True, [1], {"a": 1})]
        for cuerpo in [*cuerpos, "[1, 2]", "7"]:
            with self.subTest(cuerpo=cuerpo):
                r = self._post(self.cliente, cuerpo)
                self.assertEqual(r.status_code, 400)
                self.assertIn("debe ser un número", r.json()["error"])
        self.assertFalse(EventoVTO.objects.exists())

    def test_sin_modelo_para_probar_devuelve_404_y_no_registra(self):
        sin_imagen = make_producto(self.cat, nombre="Sin PNG")
        otra = make_producto(Categoria.objects.create(nombre="Cristales"), nombre="Cristal")
        Producto.objects.filter(pk=otra.pk).update(imagen_vto="vto/frames/prueba.png")
        for pid in (sin_imagen.pk, otra.pk, 0, "9" * 5000):
            with self.subTest(pid=str(pid)[:20]):
                r = self._post(self.cliente, {"producto_id": pid})
                self.assertEqual(r.status_code, 404)
                self.assertIn("error", r.json())
        self.assertFalse(EventoVTO.objects.exists())

    def test_acepta_el_id_como_texto_numerico(self):
        r = self._post(self.cliente, {"producto_id": str(self.prod.pk)})
        self.assertEqual(r.status_code, 201)

    def test_producto_inexistente_devuelve_404(self):
        r = self._post(self.cliente, {"producto_id": 99999})
        self.assertEqual(r.status_code, 404)

    def test_no_autenticado_devuelve_403(self):
        r = self.client.post(
            "/api/vto/evento/",
            {"producto_id": self.prod.pk},
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 403)

    def test_producto_inactivo_devuelve_404(self):
        self.prod.activo = False
        self.prod.save()
        r = self._post(self.cliente, {"producto_id": self.prod.pk})
        self.assertEqual(r.status_code, 404)

    def test_rol_ventas_no_puede_registrar_evento(self):
        r = self._post(self.ventas, {"producto_id": self.prod.pk})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(EventoVTO.objects.count(), 0)

    def test_foto_nunca_llega_al_servidor(self):
        """
        Documenta la garantía de privacidad mostrada en /vto/: la detección facial
        y el overlay corren 100% en el navegador (OpenCV.js); el único dato que
        viaja al servidor es producto_id. Si el cliente igual enviara una imagen
        en el body, la vista la ignora (solo lee producto_id) y EventoVTO no tiene
        ningún campo capaz de almacenarla.
        """
        campos = {f.name for f in EventoVTO._meta.get_fields()}
        self.assertEqual(campos, {"id", "usuario", "producto", "timestamp"})

        r = self._post(
            self.cliente,
            {
                "producto_id": self.prod.pk,
                "foto": "data:image/png;base64,AAAA_no_deberia_persistir",
            },
        )
        self.assertEqual(r.status_code, 201)
        evento = EventoVTO.objects.get()
        self.assertEqual(evento.producto_id, self.prod.pk)
        self.assertFalse(hasattr(evento, "foto"))


# ── Cuándo se registra la prueba (HU-13) ──────────────────────────────────────


class RegistroDePruebaEnPantallaTest(TestCase):
    """
    El momento del registro lo decide el JS de /vto/; acá se controla el código
    que entrega el servidor. El comportamiento se verificó en el navegador.
    """

    def setUp(self):
        self.client.force_login(make_user("js_vto@test.com", "cliente"))
        make_producto(Categoria.objects.create(nombre="Armazones"))
        self.html = self.client.get(reverse("vto:index")).content.decode()

    def _funcion(self, nombre):
        inicio = self.html.index(f"function {nombre}(")
        return self.html[inicio : self.html.index("\n}", inicio)]

    def test_hay_un_solo_envio_y_solo_lleva_producto_id(self):
        self.assertEqual(self.html.count("/api/vto/evento/"), 1)
        envio = self._funcion("registrarPrueba")
        self.assertIn("body: JSON.stringify({ producto_id: productoId })", envio)

    def test_se_registra_al_dibujar_y_no_al_anadir_al_carrito(self):
        self.assertIn("registrarPrueba(", self._funcion("renderAll"))
        self.assertNotIn("registrarPrueba", self._funcion("addToCart"))
        self.assertNotIn("fetch(", self._funcion("addToCart"))

    def test_una_foto_nueva_reinicia_los_modelos_probados(self):
        self.assertIn("probados.clear()", self._funcion("cargarImagen"))


# ── Formato de la foto (HU-06, criterio 1) ────────────────────────────────────


class FormatoDeFotoTest(TestCase):
    def setUp(self):
        self.client.force_login(make_user("fmt_vto@test.com", "cliente"))
        self.html = self.client.get(reverse("vto:index")).content.decode()

    def test_selector_y_arrastre_pasan_por_la_misma_validacion_de_tipo(self):
        self.assertIn("['image/jpeg', 'image/png'].includes(file.type)", self.html)
        self.assertIn("Formato no compatible: subí una foto JPG o PNG.", self.html)
        self.assertEqual(self.html.count("handleFile(file);"), 2)  # selector y arrastre


# ── Recorte del armazón y slider de escala ───────────────────────────────────


class RecorteDelArmazonTest(TestCase):
    def test_recuadro_ignora_los_margenes_transparentes(self):
        # 6×4: armazón en columnas 1–4 y filas 2–3, rodeado de transparencia
        alfa = [
            [0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0],
            [0, 255, 255, 255, 255, 0],
            [0, 255, 0, 0, 255, 0],
        ]
        self.assertEqual(recuadro_con_contenido(alfa, 6, 4), (1, 2, 4, 2))

    def test_armazon_sin_margenes_ocupa_toda_la_imagen(self):
        alfa = [[255] * 5 for _ in range(3)]
        self.assertEqual(recuadro_con_contenido(alfa, 5, 3), (0, 0, 5, 3))

    def test_el_umbral_descarta_alfa_bajo(self):
        alfa = [[10, 10, 10], [10, 200, 10], [10, 10, 10]]  # 10 ≤ 20: no cuenta
        self.assertEqual(recuadro_con_contenido(alfa, 3, 3), (1, 1, 1, 1))
        self.assertEqual(recuadro_con_contenido([[20, 20], [20, 20]], 2, 2), None)

    def test_imagen_sin_contenido_devuelve_none(self):
        self.assertIsNone(recuadro_con_contenido([[0, 0], [0, 0]], 2, 2))

    def test_armazon_corrido_hacia_abajo_se_recorta_a_su_altura_real(self):
        # Como Boss 1313: margen superior grande, inferior chico → el recorte lo ignora
        alfa = [[0] * 8 for _ in range(10)]
        for y in (7, 8):
            alfa[y] = [0, 255, 255, 255, 255, 255, 255, 0]
        x, y, w, h = recuadro_con_contenido(alfa, 8, 10)
        self.assertEqual((y, h), (7, 2))
        self.assertEqual(w, 6)


class PantallaVTOTest(TestCase):
    def setUp(self):
        self.client.force_login(make_user("pantalla_vto@test.com", "cliente"))
        self.html = self.client.get(reverse("vto:index")).content.decode()

    def test_slider_de_escala_arranca_en_el_medio(self):
        tag = re.search(r'<input id="adj-scale"[^>]*>', self.html, re.S).group(0)
        minimo, maximo, valor = (
            float(re.search(rf'{a}="([\d.]+)"', tag).group(1)) for a in ("min", "max", "value")
        )
        self.assertAlmostEqual((minimo + maximo) / 2, valor)
        self.assertEqual(valor, 1.0)

    def test_la_correccion_vertical_por_defecto_baja_el_armazon_y_el_slider_arranca_en_0(self):
        self.assertIn("const DESPLAZAMIENTO_Y_IPD = 0.06;", self.html)
        self.assertIn(
            "const cy = (leftEye.y + rightEye.y) / 2 + DESPLAZAMIENTO_Y_IPD * ipd + adjY;", self.html
        )
        tag = re.search(r'<input id="adj-y"[^>]*>', self.html, re.S).group(0)
        self.assertIn('value="0"', tag)
        # "Restablecer" vuelve a 0: la corrección por defecto no depende del slider
        self.assertIn("document.getElementById('adj-y').value     = 0;", self.html)

    def test_el_dibujo_usa_el_recorte_y_el_centro_de_los_vidrios(self):
        self.assertIn("function recuadroConContenido(", self.html)
        self.assertIn("recortarArmazon(img, arm.frameUrl)", self.html)
        self.assertIn("-fh * CENTRO_VIDRIOS", self.html)
        self.assertNotIn("naturalHeight / frameImg.naturalWidth", self.html)


# ── Vista HTML /vto/ ──────────────────────────────────────────────────────────


class VTOViewTest(TestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.cliente = make_user("c_vto@test.com", "cliente")
        self.prod = make_producto(self.cat)
        self.prod.imagen_vto = "vto/frames/prueba.png"
        self.prod.save()
        self.client = Client()

    def test_vto_accesible_para_cliente(self):
        self.client.force_login(self.cliente)
        r = self.client.get(reverse("vto:index"))
        self.assertEqual(r.status_code, 200)

    def test_vto_con_producto_carga_correctamente(self):
        self.client.force_login(self.cliente)
        r = self.client.get(reverse("vto:index") + f"?producto={self.prod.pk}")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, self.prod.nombre)

    def test_vto_sin_autenticacion_redirige(self):
        r = self.client.get(reverse("vto:index"))
        self.assertEqual(r.status_code, 302)

    def test_vto_producto_inexistente_devuelve_404(self):
        self.client.force_login(self.cliente)
        r = self.client.get(reverse("vto:index") + "?producto=99999")
        self.assertEqual(r.status_code, 404)

    def test_vto_usa_imagen_vto_para_overlay(self):
        """Con imagen_vto seteada el context incluye producto_frame_url."""
        self.prod.imagen_vto = "productos/rayban_clubmaster_vto.png"
        self.prod.save()
        self.client.force_login(self.cliente)
        r = self.client.get(reverse("vto:index") + f"?producto={self.prod.pk}")
        self.assertEqual(r.status_code, 200)
        # La URL del frame debe contener el nombre del archivo VTO
        frame_url = r.context.get("producto_frame_url")
        self.assertIsNotNone(frame_url)
        self.assertIn("rayban_clubmaster_vto", frame_url)

    def test_vto_pasa_armazones_al_context(self):
        """El context incluye todos los armazones activos para el panel de thumbnails."""
        self.client.force_login(self.cliente)
        r = self.client.get(reverse("vto:index"))
        self.assertEqual(r.status_code, 200)
        armazones = r.context.get("armazones")
        self.assertIsNotNone(armazones)
        # El armazón creado en setUp está en Armazones y activo
        ids = [a.id for a in armazones]
        self.assertIn(self.prod.pk, ids)

    def test_vto_armazones_excluye_inactivos(self):
        """Un armazón inactivo no aparece en el panel de thumbnails."""
        self.prod.activo = False
        self.prod.save()
        self.client.force_login(self.cliente)
        r = self.client.get(reverse("vto:index"))
        ids = [a.id for a in r.context["armazones"]]
        self.assertNotIn(self.prod.pk, ids)

    def test_vto_armazones_solo_incluye_categoria_armazones(self):
        """Cristales y lentes de contacto no aparecen en el panel de armazones."""
        from apps.inventario.models import Categoria as Cat

        cat_cristales = Cat.objects.create(nombre="Cristales")
        cristal = make_producto(cat_cristales, nombre="Varilux VTO")
        cristal.imagen_vto = "vto/frames/prueba.png"
        cristal.save()
        self.client.force_login(self.cliente)
        r = self.client.get(reverse("vto:index"))
        ids = [a.id for a in r.context["armazones"]]
        self.assertNotIn(cristal.pk, ids)


# ── Productos sin imagen para la prueba virtual ───────────────────────────────


class SinImagenVtoTest(TestCase):
    def setUp(self):
        cat = Categoria.objects.create(nombre="Armazones")
        datos = {"marca": "M", "categoria": cat, "precio": 1000, "stock_actual": 3}
        self.con = Producto.objects.create(nombre="Con foto", imagen_vto="vto/x.png", **datos)
        self.sin = Producto.objects.create(nombre="Sin foto", **datos)
        self.client.force_login(
            get_user_model().objects.create_user(
                email="c@vto.com", username="cvto", password="Test@1234", rol="cliente"
            )
        )

    def test_el_probador_no_lo_lista(self):
        r = self.client.get(reverse("vto:index"))
        self.assertEqual([a.pk for a in r.context["armazones"]], [self.con.pk])

    def test_el_detalle_no_ofrece_prueba_virtual(self):
        con = self.client.get(reverse("catalogo:detalle", args=[self.con.pk]))
        sin = self.client.get(reverse("catalogo:detalle", args=[self.sin.pk]))
        self.assertContains(con, f"/vto/?producto={self.con.pk}")
        self.assertNotContains(sin, "/vto/?producto=")

    def test_la_grilla_del_catalogo_mira_la_imagen(self):
        r = self.client.get(reverse("catalogo:index"))
        self.assertContains(r, "esArmazon && Boolean(p.imagen_vto_url)")

    def test_redirige_si_el_modelo_no_se_puede_probar(self):
        aviso = "Este modelo no tiene prueba virtual disponible."
        cristales = Categoria.objects.create(nombre="Cristales")
        sin_imagen = make_producto(Categoria.objects.get(nombre="Armazones"), nombre="Sin PNG")
        otro = make_producto(cristales, nombre="Cristal")
        baja = make_producto(Categoria.objects.get(nombre="Armazones"), nombre="De baja")
        Producto.objects.filter(pk=baja.pk).update(activo=False, imagen_vto="vto/x.png")
        casos = (
            (sin_imagen, reverse("catalogo:detalle", args=[sin_imagen.pk])),
            (otro, reverse("catalogo:detalle", args=[otro.pk])),
            (baja, reverse("catalogo:index")),
        )
        for producto, destino in casos:
            with self.subTest(producto=producto.nombre):
                r = self.client.get(reverse("vto:index"), {"producto": producto.pk}, follow=True)
                self.assertRedirects(r, destino)
                self.assertContains(r, aviso)

    def test_producto_que_no_existe_devuelve_404(self):
        for valor in ("99999", "abc", "-1", "9" * 5000):
            with self.subTest(valor=valor):
                r = self.client.get(reverse("vto:index"), {"producto": valor})
                self.assertEqual(r.status_code, 404)
