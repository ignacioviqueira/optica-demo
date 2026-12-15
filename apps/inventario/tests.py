import io
import os
import shutil
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import clear_url_caches, reverse
from PIL import Image

from apps.pedidos.models import DetallePedido, Pedido

from .management.commands import seed_demo
from .models import (
    ActualizacionPrecioMasiva,
    Categoria,
    DetalleActualizacionPrecio,
    Producto,
    ProductoImagen,
)
from .precios import calcular_nuevo_precio, redondear_centena

User = get_user_model()


def make_user(email, rol, password="Test@1234"):
    return User.objects.create_user(
        email=email,
        username=email.split("@")[0],
        password=password,
        rol=rol,
    )


def make_producto(
    cat,
    nombre="Armazón Test",
    marca="MarcaA",
    precio="20000",
    stock_actual=10,
    stock_minimo=3,
    material="Acetato",
    forma="Cuadrado",
):
    return Producto.objects.create(
        nombre=nombre,
        marca=marca,
        precio=Decimal(precio),
        stock_actual=stock_actual,
        stock_minimo=stock_minimo,
        categoria=cat,
        material=material,
        forma=forma,
    )


# ── Modelo ────────────────────────────────────────────────────────────────────


class CategoriaTest(TestCase):
    def test_str(self):
        cat = Categoria.objects.create(nombre="Armazones")
        self.assertEqual(str(cat), "Armazones")


class ProductoModelTest(TestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")

    def _make(self, stock_actual, stock_minimo):
        return make_producto(self.cat, stock_actual=stock_actual, stock_minimo=stock_minimo)

    def test_stock_critico_cuando_igual_al_minimo(self):
        self.assertTrue(self._make(3, 3).stock_critico)

    def test_stock_critico_cuando_menor_al_minimo(self):
        self.assertTrue(self._make(1, 3).stock_critico)

    def test_stock_no_critico_cuando_mayor_al_minimo(self):
        self.assertFalse(self._make(10, 3).stock_critico)

    def test_str_incluye_marca_y_nombre(self):
        p = self._make(5, 3)
        self.assertIn("MarcaA", str(p))
        self.assertIn("Armazón Test", str(p))

    def test_activo_por_defecto(self):
        p = self._make(5, 3)
        self.assertTrue(p.activo)

    def test_descontar_stock_reduce_stock(self):
        p = self._make(10, 3)
        p.descontar_stock(3)
        self.assertEqual(p.stock_actual, 7)

    def test_descontar_stock_insuficiente_lanza_error(self):
        p = self._make(2, 3)
        with self.assertRaises(ValueError):
            p.descontar_stock(5)

    def test_descontar_stock_exactamente_disponible(self):
        p = self._make(5, 3)
        p.descontar_stock(5)
        self.assertEqual(p.stock_actual, 0)

    def test_reponer_stock_suma_cantidad(self):
        p = self._make(7, 3)
        p.reponer_stock(3)
        self.assertEqual(p.stock_actual, 10)

    def test_reponer_stock_desde_cero(self):
        p = self._make(0, 3)
        p.reponer_stock(2)
        self.assertEqual(p.stock_actual, 2)


# ── API REST ──────────────────────────────────────────────────────────────────


class APIProductoTest(TestCase):
    def setUp(self):
        self.cat1 = Categoria.objects.create(nombre="Armazones")
        self.cat2 = Categoria.objects.create(nombre="Cristales")
        self.user = make_user("cliente@test.com", "cliente")
        self.client = Client()
        self.client.force_login(self.user)

        self.p1 = make_producto(
            self.cat1,
            nombre="Wayfarer",
            marca="Ray-Ban",
            precio="45000",
            material="Acetato",
            forma="Cuadrado",
        )
        self.p2 = make_producto(
            self.cat1,
            nombre="Holbrook",
            marca="Oakley",
            precio="38000",
            material="Acetato",
            forma="Cuadrado",
        )
        self.p3 = make_producto(
            self.cat2,
            nombre="Varilux",
            marca="Essilor",
            precio="65000",
            material="Orgánico",
            forma="Progresivo",
        )
        # producto inactivo — nunca debe aparecer en la API
        self.p_inactivo = make_producto(self.cat1, nombre="Oculto", marca="X")
        self.p_inactivo.activo = False
        self.p_inactivo.save()

    def get(self, url):
        return self.client.get(url)

    def test_lista_devuelve_solo_activos(self):
        r = self.get("/api/productos/")
        self.assertEqual(r.status_code, 200)
        nombres = [p["nombre"] for p in r.json()["results"]]
        self.assertNotIn("Oculto", nombres)
        self.assertIn("Wayfarer", nombres)

    def test_filtro_por_categoria(self):
        r = self.get(f"/api/productos/?categoria={self.cat2.pk}")
        nombres = [p["nombre"] for p in r.json()["results"]]
        self.assertIn("Varilux", nombres)
        self.assertNotIn("Wayfarer", nombres)

    def test_filtro_por_marca(self):
        r = self.get("/api/productos/?marca=Ray-Ban")
        nombres = [p["nombre"] for p in r.json()["results"]]
        self.assertEqual(nombres, ["Wayfarer"])

    def test_filtro_por_multiples_marcas(self):
        r = self.get("/api/productos/?marca=Ray-Ban&marca=Oakley")
        nombres = set(p["nombre"] for p in r.json()["results"])
        self.assertIn("Wayfarer", nombres)
        self.assertIn("Holbrook", nombres)
        self.assertNotIn("Varilux", nombres)

    def test_filtro_precio_min(self):
        r = self.get("/api/productos/?precio_min=60000")
        nombres = [p["nombre"] for p in r.json()["results"]]
        self.assertIn("Varilux", nombres)
        self.assertNotIn("Wayfarer", nombres)

    def test_filtro_precio_max(self):
        r = self.get("/api/productos/?precio_max=40000")
        nombres = [p["nombre"] for p in r.json()["results"]]
        self.assertIn("Holbrook", nombres)
        self.assertNotIn("Varilux", nombres)

    def test_busqueda_texto(self):
        r = self.get("/api/productos/?q=way")
        nombres = [p["nombre"] for p in r.json()["results"]]
        self.assertIn("Wayfarer", nombres)
        self.assertNotIn("Holbrook", nombres)

    def test_no_autenticado_devuelve_403(self):
        c = Client()
        r = c.get("/api/productos/")
        self.assertEqual(r.status_code, 403)

    def test_filtros_meta_devuelve_marcas(self):
        r = self.get("/api/filtros/")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertIn("Ray-Ban", data["marcas"])
        self.assertIn("marcas", data)
        self.assertIn("materiales", data)
        self.assertIn("formas", data)

    def test_categorias_devuelve_todas(self):
        r = self.get("/api/categorias/")
        data = r.json()
        items = data.get("results", data)  # handle paginated or plain list
        nombres = [c["nombre"] for c in items]
        self.assertIn("Armazones", nombres)
        self.assertIn("Cristales", nombres)


# ── CRUD HTML (vistas para Gerencia) ─────────────────────────────────────────


class InventarioCRUDTest(TestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.gerencia = make_user("g@test.com", "gerencia")
        self.cliente = make_user("c@test.com", "cliente")
        self.client = Client()

    def _login(self, user):
        self.client.force_login(user)

    def test_lista_requiere_autenticacion(self):
        r = self.client.get(reverse("inventario:lista"))
        self.assertEqual(r.status_code, 302)

    def test_lista_requiere_rol_gerencia(self):
        self._login(self.cliente)
        r = self.client.get(reverse("inventario:lista"))
        self.assertEqual(r.status_code, 403)

    def test_gerencia_puede_ver_lista(self):
        self._login(self.gerencia)
        r = self.client.get(reverse("inventario:lista"))
        self.assertEqual(r.status_code, 200)

    def test_gerencia_puede_crear_producto(self):
        self._login(self.gerencia)
        self.client.post(
            reverse("inventario:nuevo"),
            {
                "nombre": "Nuevo Armazón",
                "marca": "MarcaNueva",
                "precio": "15000",
                "stock_actual": 10,
                "stock_minimo": 3,
                "categoria": self.cat.pk,
                "material": "Metal",
                "forma": "Redondo",
            },
        )
        self.assertTrue(Producto.objects.filter(nombre="Nuevo Armazón").exists())

    def test_gerencia_puede_hacer_baja_logica(self):
        p = make_producto(self.cat)
        self._login(self.gerencia)
        self.client.post(reverse("inventario:toggle", args=[p.pk]))
        p.refresh_from_db()
        self.assertFalse(p.activo)

    def test_toggle_reactiva_producto_inactivo(self):
        p = make_producto(self.cat)
        p.activo = False
        p.save()
        self._login(self.gerencia)
        self.client.post(reverse("inventario:toggle", args=[p.pk]))
        p.refresh_from_db()
        self.assertTrue(p.activo)

    def test_cliente_no_puede_crear_producto(self):
        self._login(self.cliente)
        r = self.client.post(
            reverse("inventario:nuevo"),
            {
                "nombre": "Hack",
                "marca": "X",
                "precio": "1",
                "stock_actual": 1,
                "stock_minimo": 1,
                "categoria": self.cat.pk,
            },
        )
        self.assertEqual(r.status_code, 403)


# ── ProductoImagen ────────────────────────────────────────────────────────────


class ProductoImagenTest(TestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.prod = make_producto(
            self.cat,
            nombre="Clubmaster Optics",
            marca="Ray-Ban",
        )
        self.prod.imagen = "productos/rayban_clubmaster_1.png"
        self.prod.imagen_vto = "productos/rayban_clubmaster_vto.png"
        self.prod.save()

    def test_str_incluye_producto_y_orden(self):
        img = ProductoImagen.objects.create(
            producto=self.prod,
            imagen="productos/rayban_clubmaster_2.png",
            orden=1,
        )
        self.assertIn(str(self.prod), str(img))
        self.assertIn("1", str(img))

    def test_ordenacion_por_campo_orden(self):
        ProductoImagen.objects.create(producto=self.prod, imagen="x_3.png", orden=2)
        ProductoImagen.objects.create(producto=self.prod, imagen="x_2.png", orden=1)
        paths = list(self.prod.imagenes.values_list("imagen", flat=True))
        self.assertEqual(paths, ["x_2.png", "x_3.png"])

    def test_cascade_delete_con_producto(self):
        ProductoImagen.objects.create(producto=self.prod, imagen="x_2.png", orden=1)
        self.prod.delete()
        self.assertEqual(ProductoImagen.objects.count(), 0)

    def test_imagen_vto_campo_en_modelo(self):
        self.prod.refresh_from_db()
        self.assertEqual(self.prod.imagen_vto, "productos/rayban_clubmaster_vto.png")

    def test_serializer_expone_imagen_vto_url(self):
        from django.test import RequestFactory

        from .serializers import ProductoSerializer

        request = RequestFactory().get("/")
        request.user = make_user("x@x.com", "cliente")
        data = ProductoSerializer(self.prod, context={"request": request}).data
        self.assertIn("imagen_vto_url", data)
        # imagen_vto está seteada → la URL no debe ser None
        self.assertIsNotNone(data["imagen_vto_url"])
        self.assertIn("rayban_clubmaster_vto", data["imagen_vto_url"])


# ── Matemática de la actualización masiva de precios ─────────────────────────


class CalcularNuevoPrecioTest(TestCase):
    def test_tres_ejemplos_de_la_regla_de_redondeo(self):
        self.assertEqual(redondear_centena(Decimal("19555")), Decimal("19600"))
        self.assertEqual(redondear_centena(Decimal("19545")), Decimal("19500"))
        self.assertEqual(redondear_centena(Decimal("19550")), Decimal("19600"))

    def test_mitad_con_centavos(self):
        self.assertEqual(redondear_centena(Decimal("19549.99")), Decimal("19500"))
        self.assertEqual(redondear_centena(Decimal("19550.00")), Decimal("19600"))

    def test_aumento_redondea_a_la_centena(self):
        nuevo = calcular_nuevo_precio(Decimal("10050"), "aumento", Decimal("1"))  # 10150.5
        self.assertEqual(nuevo, Decimal("10200"))

    def test_descuento_redondea_a_la_centena(self):
        nuevo = calcular_nuevo_precio(Decimal("10000"), "descuento", Decimal("12.34"))  # 8766
        self.assertEqual(nuevo, Decimal("8800"))

    def test_descuento_total_da_cero(self):
        self.assertEqual(calcular_nuevo_precio(Decimal("10000"), "descuento", Decimal("100")), 0)

    def test_descuento_sobre_precio_muy_chico_da_cero(self):
        # La función no valida: rechazar el 0 es responsabilidad de la vista.
        self.assertEqual(calcular_nuevo_precio(Decimal("40"), "descuento", Decimal("1")), 0)

    def test_un_aumento_nunca_deja_el_precio_igual_ni_mas_bajo(self):
        casos = {"19540": "19600", "19500": "19600", "19549.99": "19600", "40": "100"}
        for actual, esperado in casos.items():
            nuevo = calcular_nuevo_precio(Decimal(actual), "aumento", Decimal("0.01"))
            self.assertEqual(nuevo, Decimal(esperado), actual)

    def test_un_descuento_nunca_deja_el_precio_igual_ni_mas_alto(self):
        casos = {"19560": "19500", "19500": "19400", "19550.01": "19500", "19600": "19500"}
        for actual, esperado in casos.items():
            nuevo = calcular_nuevo_precio(Decimal(actual), "descuento", Decimal("0.01"))
            self.assertEqual(nuevo, Decimal(esperado), actual)

    def test_el_nuevo_precio_siempre_va_en_el_sentido_del_ajuste(self):
        for precio in map(Decimal, range(101, 1001, 7)):
            for pct in map(Decimal, ("0.01", "1", "7.5", "33", "99")):
                sube = calcular_nuevo_precio(precio, "aumento", pct)
                baja = calcular_nuevo_precio(precio, "descuento", pct)
                self.assertGreater(sube, precio, (precio, pct))
                self.assertLess(baja, precio, (precio, pct))
                self.assertEqual((sube % 100, baja % 100), (0, 0))


# ── Buscador, filtros, orden y paginación del listado de inventario ─────────


class InventarioFiltrosTest(TestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.gerencia = make_user("filtros_g@test.com", "gerencia")
        self.client = Client()
        self.client.force_login(self.gerencia)

        self.wayfarer = make_producto(
            self.cat, nombre="Wayfarer", marca="Ray-Ban", precio="45000",
            stock_actual=10, stock_minimo=3, material="Acetato", forma="Cuadrado",
        )
        self.holbrook = make_producto(
            self.cat, nombre="Holbrook", marca="Oakley", precio="38000",
            stock_actual=10, stock_minimo=3, material="Inyectado/TR90", forma="Cuadrado",
        )
        self.round = make_producto(
            self.cat, nombre="Round Metal", marca="Ray-Ban", precio="52000",
            stock_actual=3, stock_minimo=3, material="Metal", forma="Redondo",  # crítico
        )
        self.agotado = make_producto(
            self.cat, nombre="Agotado Total", marca="Ray-Ban", precio="10000",
            stock_actual=0, stock_minimo=2, material="Acetato", forma="Aviador",
        )
        self.inactivo = make_producto(
            self.cat, nombre="Descontinuado", marca="Ray-Ban", precio="5000",
            material="Acetato", forma="Redondo",
        )
        self.inactivo.activo = False
        self.inactivo.save()

    def _nombres(self, response):
        return [p.nombre for p in response.context["productos"]]

    def _get(self, **params):
        return self.client.get(reverse("inventario:lista"), params)

    # ── búsqueda ──────────────────────────────────────────────────────────

    def test_busqueda_por_nombre(self):
        nombres = self._nombres(self._get(q="wayfarer"))
        self.assertIn("Wayfarer", nombres)
        self.assertNotIn("Holbrook", nombres)

    def test_busqueda_por_marca(self):
        nombres = self._nombres(self._get(q="oakley"))
        self.assertEqual(nombres, ["Holbrook"])

    def test_busqueda_sin_distinguir_mayusculas(self):
        self.assertIn("Wayfarer", self._nombres(self._get(q="WAYFARER")))

    # ── filtros ───────────────────────────────────────────────────────────

    def test_filtro_por_marca_exacta(self):
        nombres = self._nombres(self._get(marca="Oakley"))
        self.assertEqual(nombres, ["Holbrook"])

    def test_filtro_por_forma(self):
        nombres = self._nombres(self._get(forma="Redondo"))
        self.assertEqual(sorted(nombres), ["Descontinuado", "Round Metal"])

    def test_filtro_por_material(self):
        nombres = self._nombres(self._get(material="Metal"))
        self.assertEqual(nombres, ["Round Metal"])

    def test_filtro_estado_critico(self):
        nombres = self._nombres(self._get(estado="critico"))
        self.assertIn("Round Metal", nombres)
        self.assertNotIn("Wayfarer", nombres)

    def test_filtro_estado_agotado(self):
        self.assertEqual(self._nombres(self._get(estado="agotado")), ["Agotado Total"])

    def test_filtro_estado_activos(self):
        self.assertNotIn("Descontinuado", self._nombres(self._get(estado="activos")))

    def test_filtro_estado_baja(self):
        self.assertEqual(self._nombres(self._get(estado="baja")), ["Descontinuado"])

    def test_filtros_se_combinan(self):
        nombres = self._nombres(self._get(marca="Ray-Ban", forma="Redondo", estado="activos"))
        self.assertEqual(nombres, ["Round Metal"])

    def test_filtros_se_combinan_con_busqueda(self):
        nombres = self._nombres(self._get(q="metal", material="Metal"))
        self.assertEqual(nombres, ["Round Metal"])

    def test_opciones_de_forma_y_material_salen_de_la_base(self):
        r = self._get()
        self.assertEqual(set(r.context["formas"]), {"Aviador", "Cuadrado", "Redondo"})
        self.assertEqual(set(r.context["materiales"]), {"Acetato", "Inyectado/TR90", "Metal"})

    def test_sin_resultados_muestra_mensaje_claro(self):
        self.assertContains(self._get(q="noexiste123"), "Sin resultados")

    def test_contador_encontrados(self):
        self.assertEqual(self._get(marca="Ray-Ban").context["total_encontrados"], 4)

    def test_contador_critico_es_sobre_todo_el_inventario_no_lo_filtrado(self):
        # Round Metal (crítico) y Agotado Total (0 ≤ mínimo) son de otra marca.
        self.assertEqual(self._get(marca="Oakley").context["criticos"], 2)

    def test_sin_filtros_no_hay_filtros_activos(self):
        self.assertFalse(self._get().context["hay_filtros"])

    def test_categoria_ya_no_aparece_en_la_interfaz(self):
        r = self._get()
        self.assertNotContains(r, 'name="categoria"')
        self.assertNotContains(r, "Categor")

    # ── orden ─────────────────────────────────────────────────────────────

    def test_orden_por_precio_ascendente_y_descendente(self):
        asc = self._nombres(self._get(orden="precio"))
        desc = self._nombres(self._get(orden="-precio"))
        self.assertEqual(asc[0], "Descontinuado")  # $5.000, el más barato
        self.assertEqual(desc[0], "Round Metal")  # $52.000, el más caro
        self.assertEqual(asc, list(reversed(desc)))

    def test_orden_por_nombre(self):
        nombres = self._nombres(self._get(orden="nombre"))
        self.assertEqual(nombres, sorted(nombres))
        self.assertEqual(self._nombres(self._get(orden="-nombre")), sorted(nombres, reverse=True))

    def test_orden_por_marca(self):
        marcas = [p.marca for p in self._get(orden="marca").context["productos"]]
        self.assertEqual(marcas, sorted(marcas))

    def test_orden_por_stock(self):
        stocks = [p.stock_actual for p in self._get(orden="stock").context["productos"]]
        self.assertEqual(stocks, sorted(stocks))
        stocks_desc = [p.stock_actual for p in self._get(orden="-stock").context["productos"]]
        self.assertEqual(stocks_desc, sorted(stocks, reverse=True))

    def test_orden_invalido_se_ignora(self):
        r = self._get(orden="DROP TABLE")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(self._nombres(r)), 5)

    def test_orden_conserva_filtros_en_los_links_de_columna(self):
        r = self._get(marca="Ray-Ban", orden="precio")
        self.assertIn("marca=Ray-Ban", r.context["orden_links"]["nombre"])
        # clic en la columna ya ordenada alterna a descendente
        self.assertIn("orden=-precio", r.context["orden_links"]["precio"])

    def test_encabezados_ordenables_en_el_html(self):
        r = self._get()
        for campo in ("nombre", "marca", "precio", "stock"):
            self.assertContains(r, f"orden={campo}")


class InventarioPaginacionTest(TestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.client = Client()
        self.client.force_login(make_user("pag_g@test.com", "gerencia"))
        for i in range(25):
            make_producto(
                self.cat, nombre=f"P{i:02d}", marca="Pag", precio=str(1000 + i * 100)
            )
        make_producto(self.cat, nombre="Otra", marca="Otra")

    def _get(self, **params):
        return self.client.get(reverse("inventario:lista"), params)

    def test_primera_pagina_tiene_20(self):
        r = self._get(marca="Pag")
        self.assertEqual(len(r.context["productos"]), 20)
        self.assertEqual(r.context["total_encontrados"], 25)

    def test_segunda_pagina_tiene_el_resto(self):
        r = self._get(marca="Pag", page=2)
        self.assertEqual(len(r.context["productos"]), 5)

    def test_sin_filtros_pagina_todo_el_inventario(self):
        r = self._get()
        self.assertEqual(r.context["total_encontrados"], 26)
        self.assertEqual(r.context["productos"].paginator.num_pages, 2)

    def test_paginas_conservan_filtros_y_orden(self):
        r = self._get(marca="Pag", orden="-precio")
        self.assertContains(r, "marca=Pag")
        self.assertContains(r, "orden=-precio")
        self.assertContains(r, "page=2")

    def test_el_orden_se_aplica_antes_de_paginar(self):
        r = self._get(marca="Pag", orden="-precio", page=2)
        precios = [p.precio for p in r.context["productos"]]
        self.assertEqual(precios, sorted(precios, reverse=True))
        self.assertEqual(min(precios), Decimal("1000.00"))  # el más barato cae al final

    def test_pagina_fuera_de_rango_no_rompe(self):
        self.assertEqual(self._get(marca="Pag", page=99).status_code, 200)

    def test_una_sola_pagina_no_muestra_paginador(self):
        self.assertNotContains(self._get(marca="Otra"), "Paginación de inventario")


class InventarioBajaModalTest(TestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.client = Client()
        self.client.force_login(make_user("modal_g@test.com", "gerencia"))
        self.activo = make_producto(self.cat, nombre="Activo Uno")
        self.baja = make_producto(self.cat, nombre="De Baja")
        self.baja.activo = False
        self.baja.save()

    def test_textos_dar_de_baja_y_reactivar(self):
        r = self.client.get(reverse("inventario:lista"))
        self.assertContains(r, "Dar de baja")
        self.assertContains(r, "Reactivar")

    def test_modal_explica_que_no_se_borra(self):
        r = self.client.get(reverse("inventario:lista"))
        self.assertContains(r, 'id="modal-baja"')
        self.assertContains(r, "no se borra")
        self.assertContains(r, "deja de verse en el catálogo")

    def test_sin_boton_ambiguo_de_baja(self):
        # El botón viejo era "Baja" con ícono de tacho y tooltip engañoso.
        r = self.client.get(reverse("inventario:lista"))
        self.assertNotContains(r, "Dar de baja este producto")
        self.assertNotContains(r, "M9 2a1 1 0 00-.894.553")  # path del ícono de tacho


# ── Formulario de producto: categoría oculta, selects fijos, marca única ─────


def datos_form(**extra):
    datos = {
        "nombre": "Armazón Nuevo",
        "marca": "Marca Nueva",
        "descripcion": "",
        "precio": "15000",
        "stock_actual": "10",
        "stock_minimo": "3",
        "forma": "Redondo",
        "material": "Metal",
        "activo": "on",
    }
    datos.update(extra)
    return datos


class ProductoFormTest(TestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.gerencia = make_user("form_g@test.com", "gerencia")
        self.client = Client()
        self.client.force_login(self.gerencia)
        make_producto(self.cat, nombre="Wayfarer", marca="Ray-Ban")

    def _form(self, **extra):
        from .forms import ProductoForm

        return ProductoForm(datos_form(**extra))

    # ── marca ─────────────────────────────────────────────────────────────

    def test_marca_nueva_valida(self):
        self.assertTrue(self._form(marca="Persol").is_valid())

    def test_marca_existente_exacta_valida(self):
        self.assertTrue(self._form(marca="Ray-Ban").is_valid())

    def test_marca_que_solo_difiere_en_mayusculas_se_rechaza(self):
        form = self._form(marca="ray-ban")
        self.assertFalse(form.is_valid())
        self.assertIn("Ray-Ban", form.errors["marca"][0])

    def test_marca_que_solo_difiere_en_guion_se_rechaza(self):
        self.assertFalse(self._form(marca="Rayban").is_valid())

    def test_marca_que_solo_difiere_en_espacios_se_rechaza(self):
        self.assertFalse(self._form(marca="Ray Ban").is_valid())
        self.assertFalse(self._form(marca="  Ray-Ban  ".replace("-", " - ")).is_valid())

    def test_marca_con_espacios_alrededor_se_normaliza(self):
        form = self._form(marca="  Persol  ")
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["marca"], "Persol")

    def test_editar_producto_conserva_su_propia_marca(self):
        from .forms import ProductoForm

        p = Producto.objects.get(nombre="Wayfarer")
        form = ProductoForm(datos_form(marca="Ray-Ban"), instance=p)
        self.assertTrue(form.is_valid(), form.errors)

    # ── precio ────────────────────────────────────────────────────────────

    def test_precio_cero_o_negativo_se_rechaza(self):
        for precio in ("0", "-5000"):
            form = self._form(marca="Persol", precio=precio)
            self.assertFalse(form.is_valid(), precio)
            self.assertIn("mayor que cero", form.errors["precio"][0])

    def test_marca_duplicada_rechazada_en_la_vista(self):
        r = self.client.post(reverse("inventario:nuevo"), datos_form(marca="RAYBAN"))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Producto.objects.filter(marca="RAYBAN").exists())
        self.assertContains(r, "Ya existe la marca")

    def test_pagina_nuevo_ofrece_sugerencias_de_marcas(self):
        r = self.client.get(reverse("inventario:nuevo"))
        self.assertContains(r, '<datalist id="marcas-existentes">')
        self.assertContains(r, '<option value="Ray-Ban">')

    # ── forma / material ──────────────────────────────────────────────────

    def test_forma_fuera_de_las_opciones_se_rechaza(self):
        self.assertFalse(self._form(forma="Redondeado").is_valid())

    def test_material_fuera_de_las_opciones_se_rechaza(self):
        self.assertFalse(self._form(material="O-Matter").is_valid())

    def test_todas_las_formas_y_materiales_fijos_son_validos(self):
        from .forms import FORMAS, MATERIALES

        for valor, _ in FORMAS[1:]:
            self.assertTrue(self._form(forma=valor).is_valid(), valor)
        for valor, _ in MATERIALES[1:]:
            self.assertTrue(self._form(material=valor).is_valid(), valor)

    def test_opciones_exactas_pedidas(self):
        from .forms import FORMAS, MATERIALES

        self.assertEqual(
            [v for v, _ in FORMAS[1:]],
            ["Rectangular", "Cuadrado", "Redondo", "Ojo de gato", "Aviador", "Hexagonal", "Otro"],
        )
        self.assertEqual(
            [v for v, _ in MATERIALES[1:]],
            ["Acetato", "Metal", "Titanio", "Acetato y metal", "Inyectado/TR90", "Otro"],
        )

    def test_formulario_renderiza_selects_de_forma_y_material(self):
        r = self.client.get(reverse("inventario:nuevo"))
        self.assertContains(r, '<select name="forma"')
        self.assertContains(r, '<select name="material"')
        self.assertContains(r, "Ojo de gato")
        self.assertContains(r, "Inyectado/TR90")

    # ── categoría ─────────────────────────────────────────────────────────

    def test_categoria_no_esta_en_el_formulario(self):
        r = self.client.get(reverse("inventario:nuevo"))
        self.assertNotContains(r, 'name="categoria"')
        self.assertNotIn("categoria", self._form().fields)

    def test_alta_asigna_categoria_armazones_automaticamente(self):
        self.client.post(reverse("inventario:nuevo"), datos_form(marca="Persol"))
        p = Producto.objects.get(marca="Persol")
        self.assertEqual(p.categoria.nombre, "Armazones")
        self.assertEqual(Categoria.objects.filter(nombre="Armazones").count(), 1)

    def test_alta_crea_la_categoria_armazones_si_no_existe(self):
        Producto.objects.all().delete()
        Categoria.objects.all().delete()
        self.client.post(reverse("inventario:nuevo"), datos_form(marca="Persol"))
        self.assertEqual(Producto.objects.get(marca="Persol").categoria.nombre, "Armazones")

    def test_editar_no_cambia_la_categoria(self):
        otra = Categoria.objects.create(nombre="Otra")
        p = make_producto(otra, nombre="Rareza", marca="Rara")
        self.client.post(
            reverse("inventario:editar", args=[p.pk]),
            datos_form(nombre="Rareza 2", marca="Rara"),
        )
        p.refresh_from_db()
        self.assertEqual(p.nombre, "Rareza 2")
        self.assertEqual(p.categoria, otra)


# ── Migración de datos: normalización de forma/material ──────────────────────


class NormalizarFormaMaterialTest(TestCase):
    def test_migracion_unifica_variantes(self):
        import importlib

        from django.apps import apps

        mod = importlib.import_module("apps.inventario.migrations.0008_normalizar_forma_material")
        cat = Categoria.objects.create(nombre="Armazones")
        casos = [
            ("Browline", "O-Matter", "Otro", "Inyectado/TR90"),
            ("Ovalado", "Propionato", "Otro", "Otro"),
            ("redondeado", "acetato y titanio", "Redondo", "Acetato y metal"),
            ("  REDONDO ", "ACETATO", "Redondo", "Acetato"),
            ("Aviador", "Metal", "Aviador", "Metal"),
        ]
        ids = []
        for i, (forma, material, _, _) in enumerate(casos):
            p = make_producto(cat, nombre=f"N{i}", marca=f"M{i}", material=material, forma=forma)
            ids.append(p.pk)

        mod.normalizar_forward(apps, None)

        for pk, (_, _, forma_ok, material_ok) in zip(ids, casos):
            p = Producto.objects.get(pk=pk)
            self.assertEqual(p.forma, forma_ok)
            self.assertEqual(p.material, material_ok)


# ── Imágenes: subida, validación y resolución static/media ──────────────────


def png_bytes(alpha=True, size=(40, 20)):
    img = Image.new("RGBA" if alpha else "RGB", size, (200, 30, 30, 0) if alpha else (255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def jpg_bytes(size=(40, 20)):
    buf = io.BytesIO()
    Image.new("RGB", size, (20, 120, 200)).save(buf, "JPEG")
    return buf.getvalue()


def webp_bytes(size=(40, 20)):
    buf = io.BytesIO()
    Image.new("RGB", size, (20, 200, 120)).save(buf, "WEBP")
    return buf.getvalue()


def subida(nombre, data, tipo):
    return SimpleUploadedFile(nombre, data, content_type=tipo)


class MediaTestCase(TestCase):
    """Cada clase de tests escribe en un MEDIA_ROOT temporal (nunca en el volumen real)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_tmp = tempfile.mkdtemp(prefix="optica-media-")
        cls._media_override = override_settings(MEDIA_ROOT=Path(cls._media_tmp))
        cls._media_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._media_override.disable()
        shutil.rmtree(cls._media_tmp, ignore_errors=True)
        super().tearDownClass()


class SubidaImagenesTest(MediaTestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.client = Client()
        self.client.force_login(make_user("img_g@test.com", "gerencia"))

    def _post(self, files=None, **extra):
        datos = datos_form(**extra)
        if files:
            datos.update(files)
        return self.client.post(reverse("inventario:nuevo"), datos)

    # ── imagen principal ──────────────────────────────────────────────────

    def test_sube_jpg_valido_a_media(self):
        r = self._post({"imagenes_nuevas": subida("foto.jpg", jpg_bytes(), "image/jpeg")})
        self.assertEqual(r.status_code, 302)
        p = Producto.objects.get(marca="Marca Nueva")
        archivo = p.imagenes.get().archivo
        self.assertTrue(archivo.name.startswith("productos/"))
        self.assertTrue(archivo.storage.exists(archivo.name))
        self.assertEqual(p.imagen_url, archivo.url)
        self.assertTrue(p.imagen_url.startswith("/media/productos/"))

    def test_acepta_png_y_webp(self):
        r1 = self._post({"imagenes_nuevas": subida("a.png", png_bytes(alpha=False), "image/png")})
        r2 = self._post(
            {"imagenes_nuevas": subida("b.webp", webp_bytes(), "image/webp")}, marca="Otra Marca"
        )
        self.assertEqual((r1.status_code, r2.status_code), (302, 302))

    def test_rechaza_tipo_no_permitido(self):
        r = self._post({"imagenes_nuevas": subida("foto.gif", b"GIF89a" + b"0" * 30, "image/gif")})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Producto.objects.filter(marca="Marca Nueva").exists())

    def test_rechaza_archivo_que_no_es_imagen(self):
        r = self._post({"imagenes_nuevas": subida("falsa.jpg", b"esto no es una imagen", "image/jpeg")})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Producto.objects.filter(marca="Marca Nueva").exists())

    def test_rechaza_extension_que_no_coincide(self):
        r = self._post({"imagenes_nuevas": subida("foto.bmp", jpg_bytes(), "image/jpeg")})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "JPG, PNG o WebP")

    def test_rechaza_mas_de_5_mb(self):
        grande = Image.frombytes("RGB", (1700, 1100), os.urandom(1700 * 1100 * 3))
        buf = io.BytesIO()
        grande.save(buf, "PNG")
        self.assertGreater(len(buf.getvalue()), 5 * 1024 * 1024)
        r = self._post({"imagenes_nuevas": subida("grande.png", buf.getvalue(), "image/png")})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "5 MB")
        self.assertFalse(Producto.objects.filter(marca="Marca Nueva").exists())

    # ── imagen VTO ────────────────────────────────────────────────────────

    def test_vto_png_con_transparencia_es_valido(self):
        r = self._post({"imagen_vto_subida": subida("vto.png", png_bytes(alpha=True), "image/png")})
        self.assertEqual(r.status_code, 302)
        p = Producto.objects.get(marca="Marca Nueva")
        self.assertTrue(p.imagen_vto_url.startswith("/media/productos/vto/"))

    def test_vto_png_sin_transparencia_se_rechaza(self):
        r = self._post({"imagen_vto_subida": subida("vto.png", png_bytes(alpha=False), "image/png")})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "fondo transparente")
        self.assertFalse(Producto.objects.filter(marca="Marca Nueva").exists())

    def test_vto_jpg_se_rechaza(self):
        r = self._post({"imagen_vto_subida": subida("vto.jpg", jpg_bytes(), "image/jpeg")})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Producto.objects.filter(marca="Marca Nueva").exists())

    def test_vto_png_corrupto_se_rechaza(self):
        r = self._post({"imagen_vto_subida": subida("vto.png", b"\x89PNG basura", "image/png")})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Producto.objects.filter(marca="Marca Nueva").exists())

    # ── edición ───────────────────────────────────────────────────────────

    def test_editar_sin_nueva_imagen_conserva_la_anterior(self):
        self._post({"imagenes_nuevas": subida("foto.jpg", jpg_bytes(), "image/jpeg")})
        p = Producto.objects.get(marca="Marca Nueva")
        antes = p.imagen_url
        r = self.client.post(
            reverse("inventario:editar", args=[p.pk]), datos_form(nombre="Renombrado")
        )
        self.assertEqual(r.status_code, 302)
        p = Producto.objects.get(pk=p.pk)
        self.assertEqual(p.nombre, "Renombrado")
        self.assertEqual(p.imagen_url, antes)

    def test_formulario_tiene_enctype_multipart_y_ayuda_vto(self):
        r = self.client.get(reverse("inventario:nuevo"))
        self.assertContains(r, 'enctype="multipart/form-data"')
        self.assertContains(r, 'type="file"')
        self.assertContains(r, "PNG con fondo transparente")
        self.assertNotContains(r, "productos/nombre.png")  # ya no se escriben rutas a mano


class ResolucionImagenesTest(MediaTestCase):
    """static (legado) y media (subidas) conviven; se resuelve en Producto, no en cada template."""

    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.cliente = make_user("res_c@test.com", "cliente")

    def _prod(self, estatica=None, **kw):
        producto = Producto.objects.create(
            nombre=kw.pop("nombre", "X"), marca=kw.pop("marca", "M"), precio=Decimal("1000"),
            stock_actual=5, stock_minimo=1, categoria=self.cat, **kw,
        )
        if estatica:
            ProductoImagen.objects.create(producto=producto, imagen=estatica)
        return producto

    def _subir(self, producto, nombre):
        imagen = ProductoImagen(producto=producto)
        imagen.archivo.save(nombre, ContentFile(jpg_bytes()))
        return imagen

    def test_legado_static(self):
        p = self._prod(estatica="productos/viejo.png", imagen_vto="productos/viejo_vto.png")
        self.assertEqual(p.imagen_url, "/static/productos/viejo.png")
        self.assertEqual(p.imagen_vto_url, "/static/productos/viejo_vto.png")

    def test_subida_media(self):
        p = self._prod()
        self._subir(p, "nueva.jpg")
        p.imagen_vto_subida.save("nueva_vto.png", ContentFile(png_bytes()))
        self.assertTrue(p.imagen_url.startswith("/media/productos/nueva"))
        self.assertTrue(p.imagen_vto_url.startswith("/media/productos/vto/nueva_vto"))

    def test_sin_imagen_devuelve_none(self):
        p = self._prod()
        self.assertIsNone(p.imagen_url)
        self.assertIsNone(p.imagen_vto_url)

    def _api(self, p):
        c = Client()
        c.force_login(self.cliente)
        return c.get(f"/api/productos/{p.pk}/").json()

    def test_api_catalogo_devuelve_ambos_origenes(self):
        viejo = self._prod(nombre="Viejo", estatica="productos/viejo.png")
        nuevo = self._prod(nombre="Nuevo", marca="N")
        self._subir(nuevo, "nuevo.jpg")
        self.assertIn("/static/productos/viejo.png", self._api(viejo)["imagen_url"])
        self.assertIn("/media/productos/nuevo", self._api(nuevo)["imagen_url"])
        self.assertTrue(self._api(viejo)["imagen_url"].startswith("http"))

    def test_api_sin_imagen_devuelve_null(self):
        self.assertIsNone(self._api(self._prod())["imagen_url"])

    def test_detalle_catalogo_muestra_ambos_origenes(self):
        c = Client()
        c.force_login(make_user("det_c@test.com", "cliente"))
        viejo = self._prod(nombre="Viejo", estatica="productos/viejo.png")
        nuevo = self._prod(nombre="Nuevo", marca="N")
        self._subir(nuevo, "nuevo.jpg")
        self.assertContains(c.get(reverse("catalogo:detalle", args=[viejo.pk])), "/static/productos/viejo.png")
        self.assertContains(c.get(reverse("catalogo:detalle", args=[nuevo.pk])), "/media/productos/nuevo")

    def test_detalle_catalogo_sin_imagen_muestra_aviso(self):
        c = Client()
        c.force_login(make_user("det2_c@test.com", "cliente"))
        p = self._prod()
        self.assertContains(c.get(reverse("catalogo:detalle", args=[p.pk])), "Sin imagen disponible")

    def test_vto_usa_el_png_subido(self):
        c = Client()
        c.force_login(make_user("vto_c@test.com", "cliente"))
        p = self._prod(nombre="ConVto")
        p.imagen_vto_subida.save("frente.png", ContentFile(png_bytes()))
        r = c.get(reverse("vto:index") + f"?producto={p.pk}")
        self.assertIn("/media/productos/vto/frente", r.context["producto_frame_url"])
        self.assertContains(r, "/media/productos/vto/frente")

    def test_vto_sigue_usando_el_png_estatico_de_los_productos_viejos(self):
        c = Client()
        c.force_login(make_user("vto2_c@test.com", "cliente"))
        p = self._prod(nombre="Viejo", imagen_vto="productos/viejo_vto.png")
        r = c.get(reverse("vto:index") + f"?producto={p.pk}")
        self.assertEqual(r.context["producto_frame_url"], "/static/productos/viejo_vto.png")

    def test_inventario_muestra_miniatura_de_ambos_origenes_e_icono_si_falta(self):
        c = Client()
        c.force_login(make_user("inv_g@test.com", "gerencia"))
        self._prod(nombre="Viejo", marca="A", estatica="productos/viejo.png")
        n = self._prod(nombre="Nuevo", marca="B")
        self._subir(n, "nuevo.jpg")
        self._prod(nombre="Pelado", marca="C")
        r = c.get(reverse("inventario:lista"))
        self.assertContains(r, "/static/productos/viejo.png")
        self.assertContains(r, "/media/productos/nuevo")
        self.assertContains(r, 'aria-label="Sin imagen"')


class MediaPublicaTest(MediaTestCase):
    """Las fotos de producto son públicas; las recetas siguen sin serlo."""

    def _recargar_urls(self):
        import importlib

        import optica.urls

        importlib.reload(optica.urls)
        clear_url_caches()

    def test_productos_se_sirven_y_recetas_no(self):
        root = self._media_tmp
        os.makedirs(os.path.join(root, "productos", "vto"))
        os.makedirs(os.path.join(root, "recetas"))
        with open(os.path.join(root, "productos", "a.png"), "wb") as f:
            f.write(png_bytes())
        with open(os.path.join(root, "productos", "vto", "b.png"), "wb") as f:
            f.write(png_bytes())
        with open(os.path.join(root, "recetas", "secreta.png"), "wb") as f:
            f.write(png_bytes())
        try:
            with override_settings(DEBUG=True):
                self._recargar_urls()
                c = Client()
                self.assertEqual(c.get("/media/productos/a.png").status_code, 200)
                self.assertEqual(c.get("/media/productos/vto/b.png").status_code, 200)
                self.assertEqual(c.get("/media/recetas/secreta.png").status_code, 404)
        finally:
            self._recargar_urls()


# ── Actualización masiva de precios (selección manual) ──────────────────────


class ActualizarPreciosPermisosTest(TestCase):
    def setUp(self):
        self.gerencia = make_user("precios_g@test.com", "gerencia")
        self.ventas = make_user("precios_v@test.com", "ventas")
        self.cliente = make_user("precios_c@test.com", "cliente")
        self.client = Client()
        cat = Categoria.objects.create(nombre="Armazones")
        self.p = make_producto(cat, precio="1000")
        a = ActualizacionPrecioMasiva.objects.create(
            usuario=self.gerencia, alcance_descripcion="x", tipo_ajuste="aumento",
            porcentaje=Decimal("10"), cantidad_productos=1,
        )
        self.hist = a

    def _urls(self):
        return [
            reverse("inventario:actualizar_precios"),
            reverse("inventario:historial_detalle", args=[self.hist.pk]),
        ]

    def test_anonimo_redirige_a_login(self):
        for url in self._urls():
            self.assertEqual(self.client.get(url).status_code, 302, url)

    def test_ventas_no_puede_acceder(self):
        self.client.force_login(self.ventas)
        for url in self._urls():
            self.assertEqual(self.client.get(url).status_code, 403, url)

    def test_cliente_no_puede_acceder(self):
        self.client.force_login(self.cliente)
        for url in self._urls():
            self.assertEqual(self.client.get(url).status_code, 403, url)

    def test_ventas_y_cliente_no_pueden_confirmar(self):
        for user in (self.ventas, self.cliente):
            self.client.force_login(user)
            r = self.client.post(
                reverse("inventario:actualizar_precios"),
                {"paso": "confirmar", "sel": str(self.p.pk), "tipo_ajuste": "aumento",
                 "porcentaje": "10"},
            )
            self.assertEqual(r.status_code, 403)
        self.p.refresh_from_db()
        self.assertEqual(self.p.precio, Decimal("1000.00"))

    def test_gerencia_puede_acceder(self):
        self.client.force_login(self.gerencia)
        for url in self._urls():
            self.assertEqual(self.client.get(url).status_code, 200, url)


class ActualizarPreciosTest(TestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.gerencia = make_user("ap_g@test.com", "gerencia")
        self.cliente = make_user("ap_c@test.com", "cliente")
        self.client = Client()
        self.client.force_login(self.gerencia)

        self.a1 = make_producto(self.cat, nombre="Modelo A", marca="Ray-Ban", precio="100000", forma="Redondo", material="Metal")
        self.a2 = make_producto(self.cat, nombre="Modelo B", marca="Ray-Ban", precio="200000", forma="Cuadrado", material="Acetato")
        self.o1 = make_producto(self.cat, nombre="Modelo C", marca="Oakley", precio="50000", forma="Cuadrado", material="Inyectado/TR90")
        self.o2 = make_producto(self.cat, nombre="Modelo D", marca="Oakley", precio="60000", forma="Redondo", material="Metal")
        self.p1 = make_producto(self.cat, nombre="Modelo E", marca="Persol", precio="150000", forma="Aviador", material="Titanio")

    def _precio(self, p):
        p.refresh_from_db()
        return p.precio

    def _ids(self, *productos):
        return ",".join(str(p.pk) for p in productos)

    def _post(self, sel, **extra):
        datos = {"tipo_ajuste": "aumento", "porcentaje": "10", "sel": sel}
        datos.update(extra)
        return self.client.post(reverse("inventario:actualizar_precios"), datos)

    def _token(self, sel, **extra):
        """Token de la vista previa ("" si la validación no dejó generarla)."""
        r = self._post(sel, paso="previsualizar", **extra)
        return (r.context.get("token") if r.context else None) or ""

    def _confirmar(self, sel, **extra):
        extra.setdefault("token", self._token(sel, **extra))
        return self._post(sel, paso="confirmar", **extra)

    # ── una vista previa se confirma una sola vez ─────────────────────────

    def test_confirmar_dos_veces_la_misma_vista_previa_aplica_una_sola(self):
        sel = self._ids(self.a1, self.a2)
        token = self._token(sel)
        self._confirmar(sel, token=token)
        r = self._confirmar(sel, token=token)  # volver atrás y confirmar de nuevo
        self.assertRedirects(r, reverse("inventario:actualizar_precios"))
        self.assertEqual(self._precio(self.a1), Decimal("110000"))
        self.assertEqual(self._precio(self.a2), Decimal("220000"))
        self.assertEqual(ActualizacionPrecioMasiva.objects.count(), 1)

    def test_token_usado_no_sirve_aunque_los_precios_vuelvan_al_valor_anterior(self):
        sel = self._ids(self.a1)
        token = self._token(sel)
        self._confirmar(sel, token=token)
        Producto.objects.filter(pk=self.a1.pk).update(precio=Decimal("100000"))
        self._confirmar(sel, token=token)
        self.assertEqual(self._precio(self.a1), Decimal("100000"))
        self.assertEqual(ActualizacionPrecioMasiva.objects.count(), 1)

    def test_precio_cambiado_despues_de_la_vista_previa_no_se_aplica(self):
        sel = self._ids(self.a1)
        token = self._token(sel)
        Producto.objects.filter(pk=self.a1.pk).update(precio=Decimal("130000"))
        self._confirmar(sel, token=token)
        self.assertEqual(self._precio(self.a1), Decimal("130000"))

    def test_confirmar_sin_token_o_con_otro_porcentaje_no_aplica(self):
        sel = self._ids(self.a1)
        self._confirmar(sel, token="")
        self._confirmar(sel, token="inventado")
        self._confirmar(sel, token=self._token(sel), porcentaje="50")
        self.assertEqual(self._precio(self.a1), Decimal("100000"))
        self.assertEqual(ActualizacionPrecioMasiva.objects.count(), 0)

    def test_porcentaje_no_numerico_muestra_error_sin_romper(self):
        for valor in ("NaN", "Infinity", "sNaN"):
            r = self._confirmar(self._ids(self.a1), porcentaje=valor)
            self.assertContains(r, "El porcentaje debe estar entre", msg_prefix=valor)
        self.assertEqual(self._precio(self.a1), Decimal("100000"))

    # ── pantalla: filtros y listado ───────────────────────────────────────

    def test_get_muestra_todos_los_armazones_con_casillas(self):
        r = self.client.get(reverse("inventario:actualizar_precios"))
        self.assertEqual(len(r.context["productos"]), 5)
        self.assertContains(r, 'class="form-check-input chk-producto"', count=5)
        self.assertContains(r, 'id="chk-todos"')
        self.assertContains(r, "Seleccionar todos los visibles")
        self.assertContains(r, "Limpiar selección")

    def test_filtros_de_la_pantalla(self):
        url = reverse("inventario:actualizar_precios")
        nombres = lambda **kw: sorted(p.nombre for p in self.client.get(url, kw).context["productos"])  # noqa: E731
        self.assertEqual(nombres(marca="Oakley"), ["Modelo C", "Modelo D"])
        self.assertEqual(nombres(forma="Redondo"), ["Modelo A", "Modelo D"])
        self.assertEqual(nombres(material="Metal"), ["Modelo A", "Modelo D"])
        self.assertEqual(nombres(q="persol"), ["Modelo E"])
        self.assertEqual(nombres(marca="Oakley", forma="Redondo"), ["Modelo D"])

    def test_filtro_de_estado_de_stock(self):
        self.o1.stock_actual = 0
        self.o1.save()
        self.a2.activo = False
        self.a2.save()
        url = reverse("inventario:actualizar_precios")
        n = lambda e: sorted(p.nombre for p in self.client.get(url, {"estado": e}).context["productos"])  # noqa: E731
        self.assertEqual(n("agotado"), ["Modelo C"])
        self.assertEqual(n("baja"), ["Modelo B"])
        self.assertNotIn("Modelo B", n("activos"))

    def test_sin_alcance_por_marca_categoria_ni_filtro(self):
        r = self.client.get(reverse("inventario:actualizar_precios"))
        for texto in ("Una marca", "Una categoría", "filtrados actualmente", "alcance"):
            self.assertNotContains(r, texto)

    def test_listado_incluye_forma_y_miniatura(self):
        r = self.client.get(reverse("inventario:actualizar_precios"))
        self.assertContains(r, "Forma")
        self.assertContains(r, 'aria-label="Sin imagen"', count=5)

    def test_panel_de_ajuste_tiene_toggle_y_boton_deshabilitado(self):
        r = self.client.get(reverse("inventario:actualizar_precios"))
        self.assertContains(r, 'id="btn-aumento"')
        self.assertContains(r, 'id="btn-descuento"')
        self.assertContains(r, 'id="btn-preview"')
        self.assertContains(r, "disabled")

    # ── la selección viaja entre filtros ──────────────────────────────────

    def test_la_seleccion_llega_marcada_y_cuenta_los_ocultos_por_el_filtro(self):
        sel = self._ids(self.a1, self.a2, self.o1, self.o2)  # Ray-Ban x2 + Oakley x2
        r = self.client.get(reverse("inventario:actualizar_precios"), {"marca": "Oakley", "sel": sel})
        self.assertEqual(r.context["total_seleccionados"], 4)  # incluye los 2 Ray-Ban no visibles
        self.assertEqual(len(r.context["productos"]), 2)
        self.assertContains(r, "4 armazones seleccionados")
        # solo se pintan las casillas visibles (Oakley), ambas tildadas
        self.assertContains(r, " checked>", count=2)
        # los ids ocultos siguen viajando en el campo sel
        self.assertContains(r, f'value="{self.a1.pk},{self.a2.pk},{self.o1.pk},{self.o2.pk}"')

    def test_ids_basura_en_sel_se_ignoran(self):
        r = self.client.get(
            reverse("inventario:actualizar_precios"), {"sel": f"{self.a1.pk},abc,,-4,9x"}
        )
        self.assertEqual(r.context["seleccionados"], {self.a1.pk})

    def test_volver_desde_la_vista_previa_conserva_la_seleccion(self):
        sel = self._ids(self.a1, self.o1)
        r = self._post(sel, paso="previsualizar", marca="Oakley")
        self.assertTrue(r.context["vista_previa"])
        self.assertContains(r, "Volver y modificar la selección")
        self.assertContains(r, f"sel={self.a1.pk},{self.o1.pk}")

    # ── vista previa ──────────────────────────────────────────────────────

    def test_preview_no_modifica_la_base(self):
        self._post(self._ids(self.a1, self.a2), paso="previsualizar")
        self.assertEqual(self._precio(self.a1), Decimal("100000.00"))
        self.assertEqual(ActualizacionPrecioMasiva.objects.count(), 0)
        self.assertEqual(DetalleActualizacionPrecio.objects.count(), 0)

    def test_preview_muestra_solo_los_seleccionados(self):
        r = self._post(self._ids(self.a1, self.o2), paso="previsualizar")
        self.assertTrue(r.context["vista_previa"])
        self.assertEqual(r.context["total_afectados"], 2)
        filas = {f["producto"].nombre: f for f in r.context["filas"]}
        self.assertEqual(set(filas), {"Modelo A", "Modelo D"})
        self.assertEqual(filas["Modelo A"]["precio_actual"], Decimal("100000.00"))
        self.assertEqual(filas["Modelo A"]["precio_nuevo"], Decimal("110000.00"))
        self.assertEqual(filas["Modelo A"]["diferencia"], Decimal("10000.00"))
        self.assertContains(r, "Confirmar")

    def test_preview_aplica_el_ajuste_aunque_haya_filtros_distintos(self):
        r = self._post(self._ids(self.a1), paso="previsualizar", marca="Persol")
        self.assertEqual(r.context["total_afectados"], 1)

    # ── confirmación: solo cambian los IDs enviados ───────────────────────

    def test_confirmar_solo_cambia_los_ids_enviados(self):
        self._confirmar(self._ids(self.a1, self.o1))
        self.assertEqual(self._precio(self.a1), Decimal("110000.00"))
        self.assertEqual(self._precio(self.o1), Decimal("55000.00"))
        for sin_tocar, original in ((self.a2, "200000"), (self.o2, "60000"), (self.p1, "150000")):
            self.assertEqual(self._precio(sin_tocar), Decimal(original))

    def test_confirmar_seleccion_de_varias_marcas_cruzando_filtros(self):
        # Ray-Ban completo + dos Oakley: el caso del pedido original.
        self._confirmar(self._ids(self.a1, self.a2, self.o1, self.o2), porcentaje="10")
        for p, nuevo in ((self.a1, "110000"), (self.a2, "220000"), (self.o1, "55000"), (self.o2, "66000")):
            self.assertEqual(self._precio(p), Decimal(nuevo))
        self.assertEqual(self._precio(self.p1), Decimal("150000.00"))

    def test_confirmar_descuento(self):
        self._confirmar(self._ids(self.a1), tipo_ajuste="descuento")
        self.assertEqual(self._precio(self.a1), Decimal("90000.00"))

    def test_redondeo_siempre_a_la_centena_en_preview_y_confirmacion(self):
        # Con 50 % de descuento quedan exactamente 19.555 / 19.545 / 19.550.
        casos = ((self.a1, "39110", "19600"), (self.o1, "39090", "19500"), (self.p1, "39100", "19600"))
        for producto, precio, _ in casos:
            producto.precio = Decimal(precio)
            producto.save()
        sel = self._ids(self.a1, self.o1, self.p1)
        r = self._post(sel, paso="previsualizar", tipo_ajuste="descuento", porcentaje="50")
        preview = {f["producto"].pk: f["precio_nuevo"] for f in r.context["filas"]}
        self._confirmar(sel, tipo_ajuste="descuento", porcentaje="50")
        for producto, _, esperado in casos:
            self.assertEqual(preview[producto.pk], Decimal(esperado))
            self.assertEqual(self._precio(producto), Decimal(esperado))

    def test_un_redondeo_enviado_a_mano_se_ignora(self):
        self.o1.precio = Decimal("50550")
        self.o1.save()
        self._confirmar(self._ids(self.o1), redondeo="ninguno")  # 55605 → 55600 igual
        self.assertEqual(self._precio(self.o1), Decimal("55600"))

    def test_la_pantalla_informa_la_regla_y_no_ofrece_selector(self):
        url = reverse("inventario:actualizar_precios")
        r = self.client.get(url)
        self.assertContains(r, "Los precios se redondean a la centena más cercana")
        self.assertNotContains(r, 'name="redondeo"')
        r = self._post(self._ids(self.a1), paso="previsualizar")
        self.assertContains(r, "Los precios se redondean a la centena más cercana")

    def test_confirmar_redirige_al_inventario_con_mensaje(self):
        r = self._confirmar(self._ids(self.a1, self.a2))
        self.assertRedirects(r, reverse("inventario:lista"), fetch_redirect_response=False)
        r2 = self.client.get(reverse("inventario:lista"))
        self.assertContains(r2, "Se actualizaron 2 precios.")

    def test_mensaje_en_singular_conserva_el_formato(self):
        self._confirmar(self._ids(self.a1))
        r = self.client.get(reverse("inventario:lista"))
        self.assertContains(r, "Se actualizó 1 precio.")

    # ── validaciones en el servidor ───────────────────────────────────────

    def test_seleccion_vacia_rechazada(self):
        for paso in ("previsualizar", "confirmar"):
            r = self._post("", paso=paso)
            self.assertIn("errores", r.context)
            self.assertContains(r, "Seleccioná al menos un armazón")
        self.assertEqual(ActualizacionPrecioMasiva.objects.count(), 0)

    def test_seleccion_solo_con_basura_es_vacia(self):
        r = self._confirmar("abc,,-1")
        self.assertIn("errores", r.context)
        self.assertEqual(ActualizacionPrecioMasiva.objects.count(), 0)

    def test_ids_inexistentes_rechazados_sin_tocar_nada(self):
        r = self._confirmar(f"{self.a1.pk},999999")
        self.assertIn("errores", r.context)
        self.assertContains(r, "ya no existen")
        self.assertEqual(self._precio(self.a1), Decimal("100000.00"))
        self.assertEqual(ActualizacionPrecioMasiva.objects.count(), 0)

    def test_solo_ids_inexistentes_rechazados(self):
        r = self._confirmar("888888,999999")
        self.assertIn("errores", r.context)

    def test_porcentaje_cero_rechazado(self):
        r = self._confirmar(self._ids(self.a1), porcentaje="0")
        self.assertIn("errores", r.context)
        self.assertEqual(self._precio(self.a1), Decimal("100000.00"))

    def test_porcentaje_mayor_a_cien_rechazado(self):
        self.assertIn("errores", self._confirmar(self._ids(self.a1), porcentaje="100.01").context)

    def test_porcentaje_negativo_o_no_numerico_rechazado(self):
        for valor in ("-5", "abc", ""):
            r = self._confirmar(self._ids(self.a1), porcentaje=valor)
            self.assertIn("errores", r.context, valor)
        self.assertEqual(self._precio(self.a1), Decimal("100000.00"))

    def test_porcentaje_con_coma_decimal_se_acepta(self):
        self._confirmar(self._ids(self.a1), porcentaje="2,5")
        self.assertEqual(self._precio(self.a1), Decimal("102500.00"))

    def test_tipo_de_ajuste_invalido_rechazado(self):
        self.assertIn("errores", self._confirmar(self._ids(self.a1), tipo_ajuste="otro").context)

    def test_descuento_que_deja_precio_en_cero_se_bloquea_completo(self):
        r = self._confirmar(self._ids(self.a1, self.o1), tipo_ajuste="descuento", porcentaje="100")
        self.assertIn("errores", r.context)
        self.assertEqual(self._precio(self.a1), Decimal("100000.00"))
        self.assertEqual(self._precio(self.o1), Decimal("50000.00"))
        self.assertEqual(ActualizacionPrecioMasiva.objects.count(), 0)

    def test_un_solo_precio_invalido_bloquea_todo_el_lote(self):
        barato = make_producto(self.cat, nombre="Barato", marca="Ray-Ban", precio="1")
        r = self._confirmar(self._ids(self.a1, barato), tipo_ajuste="descuento", porcentaje="60")
        self.assertIn("errores", r.context)  # 1 * 0.4 → 0 al redondear a la centena
        self.assertEqual(self._precio(self.a1), Decimal("100000.00"))

    def test_transaccion_atomica_si_falla_el_historial(self):
        with patch(
            "apps.inventario.views.DetalleActualizacionPrecio.objects.bulk_create",
            side_effect=RuntimeError("falla simulada"),
        ):
            with self.assertRaises(RuntimeError):
                self._confirmar(self._ids(self.a1, self.a2))
        self.assertEqual(self._precio(self.a1), Decimal("100000.00"))
        self.assertEqual(self._precio(self.a2), Decimal("200000.00"))
        self.assertEqual(ActualizacionPrecioMasiva.objects.count(), 0)

    # ── historial ─────────────────────────────────────────────────────────

    def test_historial_resumen_de_una_sola_marca(self):
        self._confirmar(self._ids(self.a1, self.a2))
        h = ActualizacionPrecioMasiva.objects.get()
        self.assertEqual(h.alcance_descripcion, "Selección manual: 2 armazones — Ray-Ban (2)")
        self.assertEqual(h.usuario, self.gerencia)
        self.assertEqual(h.tipo_ajuste, "aumento")
        self.assertEqual(h.porcentaje, Decimal("10.00"))
        self.assertEqual(h.cantidad_productos, 2)

    def test_historial_resumen_de_varias_marcas(self):
        self._confirmar(self._ids(self.a1, self.a2, self.o1, self.p1))
        h = ActualizacionPrecioMasiva.objects.get()
        self.assertEqual(h.alcance_descripcion, "Selección manual: 4 armazones — 3 marcas")

    def test_historial_resumen_de_un_solo_armazon(self):
        self._confirmar(self._ids(self.p1))
        h = ActualizacionPrecioMasiva.objects.get()
        self.assertEqual(h.alcance_descripcion, "Selección manual: 1 armazón — Persol (1)")

    def test_historial_guarda_detalle_precio_anterior_y_nuevo(self):
        self._confirmar(self._ids(self.a1, self.o2))
        h = ActualizacionPrecioMasiva.objects.get()
        detalles = {d.producto_nombre: d for d in h.detalles.all()}
        self.assertEqual(set(detalles), {"Modelo A", "Modelo D"})
        self.assertEqual(detalles["Modelo A"].precio_anterior, Decimal("100000.00"))
        self.assertEqual(detalles["Modelo A"].precio_nuevo, Decimal("110000.00"))
        self.assertEqual(detalles["Modelo A"].producto_marca, "Ray-Ban")
        self.assertEqual(detalles["Modelo D"].precio_anterior, Decimal("60000.00"))
        self.assertEqual(detalles["Modelo D"].precio_nuevo, Decimal("66000.00"))
        self.assertEqual(detalles["Modelo A"].producto, self.a1)

    def test_historial_detalle_sobrevive_al_cambio_posterior_del_nombre(self):
        self._confirmar(self._ids(self.a1))
        self.a1.nombre = "Renombrado"
        self.a1.save()
        d = DetalleActualizacionPrecio.objects.get()
        self.assertEqual(d.producto_nombre, "Modelo A")

    def test_la_pantalla_lista_las_ultimas_5_con_link_al_detalle(self):
        for i in range(7):
            self._confirmar(self._ids(self.p1), porcentaje="1")
        r = self.client.get(reverse("inventario:actualizar_precios"))
        self.assertEqual(len(r.context["historial"]), 5)
        h = ActualizacionPrecioMasiva.objects.first()
        self.assertContains(r, reverse("inventario:historial_detalle", args=[h.pk]))
        self.assertContains(r, "Ver detalle")
        self.assertContains(r, "Selección manual: 1 armazón — Persol (1)")

    def test_pagina_de_detalle_muestra_cada_armazon_y_su_cambio(self):
        self._confirmar(self._ids(self.a1, self.o1))
        h = ActualizacionPrecioMasiva.objects.get()
        r = self.client.get(reverse("inventario:historial_detalle", args=[h.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Modelo A")
        self.assertContains(r, "Modelo C")
        self.assertContains(r, "$100.000")
        self.assertContains(r, "$110.000")
        self.assertContains(r, "Selección manual: 2 armazones — 2 marcas")
        self.assertNotContains(r, "Modelo B")

    def test_detalle_de_historial_inexistente_da_404(self):
        self.assertEqual(
            self.client.get(reverse("inventario:historial_detalle", args=[99999])).status_code, 404
        )

    def test_actualizacion_vieja_sin_detalle_muestra_aviso(self):
        h = ActualizacionPrecioMasiva.objects.create(
            usuario=self.gerencia, alcance_descripcion="Marca: Ray-Ban", tipo_ajuste="aumento",
            porcentaje=Decimal("5"), cantidad_productos=3,
        )
        r = self.client.get(reverse("inventario:historial_detalle", args=[h.pk]))
        self.assertContains(r, "anterior al registro de detalle")

    # ── pedidos existentes ────────────────────────────────────────────────

    def test_precio_unitario_de_pedidos_existentes_no_cambia(self):
        pedido = Pedido.objects.create(usuario=self.cliente, total=self.a1.precio)
        detalle = DetallePedido.objects.create(
            pedido=pedido, producto=self.a1, cantidad=1, precio_unitario=self.a1.precio
        )
        original = detalle.precio_unitario
        self._confirmar(self._ids(self.a1), porcentaje="50")
        detalle.refresh_from_db()
        self.assertEqual(self._precio(self.a1), Decimal("150000.00"))
        self.assertEqual(detalle.precio_unitario, original)
        pedido.refresh_from_db()
        self.assertEqual(pedido.total, original)


# ── Seed: datos de demo limpios y coherentes ─────────────────────────────────


class SeedInventarioTest(MediaTestCase):
    def test_arranque_con_datos_no_vuelve_a_sembrar(self):
        """`docker compose stop` + `up` no puede borrar pedidos ni revertir cambios."""
        from django.core.management import call_command

        call_command("seed_demo", solo_si_vacio=True, stdout=io.StringIO())
        producto = Producto.objects.filter(activo=True).first()
        producto.precio = Decimal("1234")
        producto.activo = False
        producto.save()
        cliente = User.objects.get(email="cliente@optica.demo")
        pedido = Pedido.objects.create(usuario=cliente, total=Decimal("1234"))

        call_command("seed_demo", solo_si_vacio=True, stdout=io.StringIO())

        producto.refresh_from_db()
        self.assertEqual((producto.precio, producto.activo), (Decimal("1234"), False))
        self.assertTrue(Pedido.objects.filter(pk=pedido.pk).exists())

    def test_seed_deja_precios_originales_imagenes_validas_y_vocabulario_fijo(self):
        from django.conf import settings
        from django.core.management import call_command

        from .forms import FORMAS, MATERIALES

        call_command("seed_demo", stdout=io.StringIO())

        # nada de actualizaciones masivas de prueba
        self.assertEqual(ActualizacionPrecioMasiva.objects.count(), 0)
        self.assertEqual(DetalleActualizacionPrecio.objects.count(), 0)

        formas = {v for v, _ in FORMAS if v}
        materiales = {v for v, _ in MATERIALES if v}
        activos = Producto.objects.filter(activo=True)
        self.assertGreater(activos.count(), 20)
        marcas = {}
        for p in activos:
            self.assertIn(p.forma, formas, p)
            self.assertIn(p.material, materiales, p)
            self.assertIsNotNone(p.imagen_url, f"{p} sin imagen")
            archivo = settings.BASE_DIR / "static" / p.imagenes_galeria[0].imagen
            self.assertTrue(archivo.exists(), f"{p}: falta {archivo}")
            marcas[p.marca] = marcas.get(p.marca, 0) + 1
        # al menos 3 marcas con varios productos (para la demo de selección por marca)
        self.assertGreaterEqual(len([m for m, n in marcas.items() if n >= 2]), 3)


# ── Editar un producto mientras entra una venta ─────────────────────────────


class EdicionConVentaTest(TestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.producto = make_producto(self.cat, marca="Persol", stock_actual=5)
        self.client = Client()
        self.client.force_login(make_user("ed_g@test.com", "gerencia"))
        self.url = reverse("inventario:editar", args=[self.producto.pk])

    def _abrir_y_vender(self):
        """Gerencia abre el formulario y, antes de guardar, entra una venta."""
        form = self.client.get(self.url).context["form"]
        inicial = form["stock_inicial"].value()
        Producto.objects.get(pk=self.producto.pk).descontar_stock(1)
        return inicial

    def _guardar(self, **extra):
        r = self.client.post(self.url, datos_form(marca="Persol", **extra))
        self.producto.refresh_from_db()
        return r

    def test_el_formulario_lleva_el_stock_que_se_vio(self):
        self.assertContains(self.client.get(self.url), 'name="stock_inicial" value="5"')

    def test_guardar_sin_tocar_el_stock_conserva_la_venta(self):
        inicial = self._abrir_y_vender()
        r = self._guardar(stock_actual="5", stock_inicial=inicial, descripcion="Nueva")
        self.assertRedirects(r, reverse("inventario:lista"))
        self.assertEqual((self.producto.stock_actual, self.producto.descripcion), (4, "Nueva"))

    def test_cambiar_el_stock_sobre_un_valor_viejo_pide_revisarlo(self):
        inicial = self._abrir_y_vender()
        r = self._guardar(stock_actual="20", stock_inicial=inicial)
        self.assertContains(r, "El stock cambió mientras editabas: ahora hay 4")
        self.assertEqual(self.producto.stock_actual, 4)
        self.assertEqual(r.context["form"]["stock_inicial"].value(), "4")
        # Con el valor actualizado a la vista, el siguiente guardado funciona.
        self._guardar(stock_actual="20", stock_inicial="4")
        self.assertEqual(self.producto.stock_actual, 20)

    def test_el_precio_actualizado_mientras_se_editaba_no_se_revierte(self):
        inicial = self.client.get(self.url).context["form"]["precio_inicial"].value()
        Producto.objects.filter(pk=self.producto.pk).update(precio=Decimal("22000"))
        r = self._guardar(precio=str(inicial), precio_inicial=str(inicial), descripcion="Otra")
        self.assertRedirects(r, reverse("inventario:lista"))
        self.assertEqual(self.producto.precio, Decimal("22000"))

    def test_cambiar_el_precio_sobre_un_valor_viejo_pide_revisarlo(self):
        Producto.objects.filter(pk=self.producto.pk).update(precio=Decimal("22000"))
        r = self._guardar(precio="25000", precio_inicial="20000.00")
        self.assertContains(r, "El precio cambió mientras editabas: ahora es $22000.00")
        self.assertEqual(self.producto.precio, Decimal("22000"))

    def test_cambiar_el_stock_sin_ventas_de_por_medio_se_aplica(self):
        self._guardar(stock_actual="12", stock_inicial="5")
        self.assertEqual(self.producto.stock_actual, 12)


# ── Historial: cambio de precio al editar un producto ───────────────────────


class HistorialEdicionIndividualTest(TestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.gerencia = make_user("hist_g@test.com", "gerencia")
        self.client = Client()
        self.client.force_login(self.gerencia)
        # Mismo nombre y marca que datos_form: la edición no los cambia
        self.p = make_producto(self.cat, nombre="Armazón Nuevo", marca="Marca Nueva", precio="20000")

    def _editar(self, **extra):
        return self.client.post(
            reverse("inventario:editar", args=[self.p.pk]), datos_form(**extra)
        )

    def _precio(self):
        return Producto.objects.get(pk=self.p.pk).precio

    def test_un_aumento_queda_en_el_historial(self):
        r = self._editar(precio="22500")
        self.assertEqual(r.status_code, 302)
        h = ActualizacionPrecioMasiva.objects.get()
        self.assertEqual(h.usuario, self.gerencia)
        self.assertEqual(h.origen, "individual")
        self.assertEqual(h.alcance_descripcion, "Edición individual: Marca Nueva Armazón Nuevo")
        self.assertEqual((h.tipo_ajuste, h.porcentaje, h.cantidad_productos), ("aumento", Decimal("12.50"), 1))
        d = h.detalles.get()
        self.assertEqual((d.producto, d.precio_anterior, d.precio_nuevo), (self.p, Decimal("20000"), Decimal("22500")))

    def test_un_descuento_queda_en_el_historial(self):
        self._editar(precio="15000")
        h = ActualizacionPrecioMasiva.objects.get()
        self.assertEqual((h.tipo_ajuste, h.porcentaje), ("descuento", Decimal("25.00")))

    def test_se_guarda_el_precio_cargado_sin_redondear_a_la_centena(self):
        self._editar(precio="22333.33")
        self.assertEqual(self._precio(), Decimal("22333.33"))
        d = DetalleActualizacionPrecio.objects.get()
        self.assertEqual(d.precio_nuevo, Decimal("22333.33"))
        self.assertEqual(d.actualizacion.porcentaje, Decimal("11.67"))

    def test_un_salto_enorme_no_desborda_el_porcentaje(self):
        Producto.objects.filter(pk=self.p.pk).update(precio=Decimal("100"))
        self._editar(precio="100000")
        self.assertEqual(ActualizacionPrecioMasiva.objects.get().porcentaje, Decimal("99900.00"))

    def test_editar_sin_cambiar_el_precio_no_registra_nada(self):
        r = self._editar(precio="20000", descripcion="Otra descripción", stock_actual="4")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Producto.objects.get(pk=self.p.pk).stock_actual, 4)
        self.assertFalse(ActualizacionPrecioMasiva.objects.exists())

    def test_un_precio_cambiado_por_otro_lado_mientras_se_editaba_no_se_registra(self):
        # El formulario se abrió con $20.000; una actualización masiva lo dejó en $22.000
        Producto.objects.filter(pk=self.p.pk).update(precio=Decimal("22000"))
        self._editar(precio="20000", precio_inicial="20000.00", descripcion="Otra")
        self.assertEqual(self._precio(), Decimal("22000"))
        self.assertFalse(ActualizacionPrecioMasiva.objects.exists())

    def test_crear_un_producto_no_es_un_cambio_de_precio(self):
        r = self.client.post(
            reverse("inventario:nuevo"), datos_form(nombre="Otro", marca="Otra Marca", precio="9000")
        )
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Producto.objects.filter(nombre="Otro").exists())
        self.assertFalse(ActualizacionPrecioMasiva.objects.exists())

    def test_si_falla_el_registro_no_se_guarda_la_edicion(self):
        with patch(
            "apps.inventario.views.DetalleActualizacionPrecio.objects.create",
            side_effect=RuntimeError("falla simulada"),
        ):
            with self.assertRaises(RuntimeError):
                self._editar(precio="22500", descripcion="Nueva")
        self.assertEqual(self._precio(), Decimal("20000"))
        self.assertEqual(Producto.objects.get(pk=self.p.pk).descripcion, "")
        self.assertFalse(ActualizacionPrecioMasiva.objects.exists())

    def test_la_lista_y_el_detalle_distinguen_masiva_de_individual(self):
        ActualizacionPrecioMasiva.objects.create(
            usuario=self.gerencia, alcance_descripcion="Selección manual: 2 armazones",
            tipo_ajuste="aumento", porcentaje=Decimal("5"), cantidad_productos=2,
        )
        self.assertEqual(ActualizacionPrecioMasiva.objects.get().origen, "masiva")
        self._editar(precio="22500")
        lista = self.client.get(reverse("inventario:actualizar_precios"))
        self.assertContains(lista, '<td class="small">Masiva</td>', html=True)
        self.assertContains(lista, '<td class="small">Individual</td>', html=True)
        for h, tipo in zip(ActualizacionPrecioMasiva.objects.order_by("pk"), ("Masiva", "Individual")):
            r = self.client.get(reverse("inventario:historial_detalle", args=[h.pk]))
            self.assertContains(r, f"<div>{tipo}</div>", html=True)


# ── Varias imágenes de catálogo por producto ────────────────────────────────


def foto(nombre):
    return subida(nombre, jpg_bytes(), "image/jpeg")


class VariasImagenesTest(MediaTestCase):
    def setUp(self):
        self.cat = Categoria.objects.create(nombre="Armazones")
        self.client = Client()
        self.client.force_login(make_user("var_g@test.com", "gerencia"))

    def _crear(self, *nombres, **extra):
        datos = datos_form(imagenes_nuevas=[foto(n) for n in nombres], **extra)
        r = self.client.post(reverse("inventario:nuevo"), datos)
        self.assertEqual(r.status_code, 302)
        return Producto.objects.get(marca="Marca Nueva")

    def _editar(self, producto, **extra):
        r = self.client.post(reverse("inventario:editar", args=[producto.pk]), datos_form(**extra))
        self.assertEqual(r.status_code, 302)
        return Producto.objects.get(pk=producto.pk)

    def _nombres(self, producto):
        """Nombres de archivo en el orden de la galería (sin el sufijo que evita choques)."""
        return [i.archivo.name.split("/")[-1][0] for i in producto.imagenes_galeria]

    def _principales(self, producto):
        return producto.imagenes.filter(es_principal=True).count()

    def test_subir_varias_la_primera_queda_principal(self):
        p = self._crear("a.jpg", "b.jpg", "c.jpg")
        self.assertEqual(self._nombres(p), ["a", "b", "c"])
        self.assertEqual(self._principales(p), 1)
        self.assertEqual(p.imagen_url, p.imagenes_galeria[0].url)

    def test_al_crear_se_puede_elegir_otra_como_principal(self):
        p = self._crear("a.jpg", "b.jpg", principal="nueva:1")
        self.assertEqual(self._nombres(p), ["b", "a"])

    def test_cambiar_la_principal_y_agregar_mas(self):
        p = self._crear("a.jpg", "b.jpg")
        b = p.imagenes_galeria[1]
        p = self._editar(p, principal=str(b.pk), imagenes_nuevas=[foto("c.jpg")])
        self.assertEqual(self._nombres(p), ["b", "a", "c"])
        self.assertEqual(self._principales(p), 1)
        self.assertEqual(p.imagen_url, b.url)

    def test_al_quitar_la_principal_pasa_la_siguiente(self):
        p = self._crear("a.jpg", "b.jpg", "c.jpg")
        a = p.imagenes_galeria[0]
        # El formulario manda marcada como principal la misma que se quita
        p = self._editar(p, principal=str(a.pk), quitar=[str(a.pk)])
        self.assertEqual(self._nombres(p), ["b", "c"])
        self.assertEqual(self._principales(p), 1)

    def test_sin_imagenes_se_muestra_la_imagen_por_defecto(self):
        p = self._crear("a.jpg")
        p = self._editar(p, quitar=[str(p.imagenes.get().pk)])
        self.assertIsNone(p.imagen_url)
        self.assertEqual(p.imagenes_galeria, [])
        self.assertContains(self.client.get(reverse("inventario:lista")), 'aria-label="Sin imagen"')
        self.assertContains(
            self.client.get(reverse("catalogo:detalle", args=[p.pk])), "Sin imagen disponible"
        )

    def test_la_ficha_muestra_primero_la_principal(self):
        p = self._crear("a.jpg", "b.jpg", principal="nueva:1")
        html = self.client.get(reverse("catalogo:detalle", args=[p.pk])).content.decode()
        principal, otra = (i.url for i in p.imagenes_galeria)
        self.assertLess(html.index(principal), html.index(otra))

    def test_un_archivo_invalido_no_guarda_ninguna(self):
        datos = datos_form(
            imagenes_nuevas=[foto("a.jpg"), subida("b.gif", b"GIF89a" + b"0" * 30, "image/gif")]
        )
        r = self.client.post(reverse("inventario:nuevo"), datos)
        self.assertContains(r, "«b.gif» no es una imagen válida.")
        self.assertFalse(Producto.objects.filter(marca="Marca Nueva").exists())
        self.assertFalse(ProductoImagen.objects.exists())

    def test_un_archivo_que_no_es_imagen_se_avisa_en_voseo_y_con_su_nombre(self):
        falso = lambda nombre: subida(nombre, b"esto no es una imagen", "image/jpeg")
        for campo, archivo, formatos in (
            ("imagenes_nuevas", [foto("a.jpg"), falso("notas.jpg")], "JPG, PNG o WebP"),
            ("imagen_vto_subida", falso("vto.png"), "PNG"),
        ):
            with self.subTest(campo=campo):
                r = self.client.post(reverse("inventario:nuevo"), datos_form(**{campo: archivo}))
                nombre = "notas.jpg" if campo == "imagenes_nuevas" else "vto.png"
                self.assertContains(r, f"«{nombre}» no es una imagen válida. Usá {formatos}.")
                self.assertNotContains(r, "Adjunte")
        self.assertFalse(Producto.objects.filter(marca="Marca Nueva").exists())
        self.assertFalse(ProductoImagen.objects.exists())

    def test_volver_a_sembrar_no_deshace_los_cambios_de_gerencia(self):
        producto = make_producto(self.cat)
        item = {"imagen": "productos/s_1.png", "slug": "s"}
        seed_demo.Command()._seed_imagenes(producto, item)
        _, segunda, tercera = producto.imagenes.all()
        segunda.hacer_principal()
        tercera.delete()

        seed_demo.Command()._seed_imagenes(producto, item)

        galeria = Producto.objects.get(pk=producto.pk).imagenes_galeria
        self.assertEqual([i.imagen for i in galeria], ["productos/s_2.png", "productos/s_1.png"])

    def test_no_se_puede_quitar_una_imagen_de_otro_producto(self):
        ajeno = make_producto(self.cat, marca="Ajena")
        imagen = ProductoImagen.objects.create(producto=ajeno, imagen="x.png")
        p = self._crear("a.jpg")
        r = self.client.post(
            reverse("inventario:editar", args=[p.pk]), datos_form(quitar=[str(imagen.pk)])
        )
        self.assertEqual(r.status_code, 200)
        self.assertTrue(ProductoImagen.objects.filter(pk=imagen.pk).exists())

    def test_el_modelo_no_admite_dos_principales(self):
        producto = make_producto(self.cat)
        ProductoImagen.objects.create(producto=producto, imagen="a.png")
        segunda = ProductoImagen(producto=producto, imagen="b.png", es_principal=True)
        with self.assertRaisesMessage(ValidationError, "ya tiene una imagen principal"):
            segunda.full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            segunda.save()


class MigracionImagenesTest(TransactionTestCase):
    antes = [("inventario", "0009_quitar_redondeo_historial")]

    def test_las_imagenes_actuales_pasan_a_la_galeria(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.antes)
        self.addCleanup(call_command, "migrate", verbosity=0)
        apps = executor.loader.project_state(self.antes).apps
        Cat = apps.get_model("inventario", "Categoria")
        Prod = apps.get_model("inventario", "Producto")
        Img = apps.get_model("inventario", "ProductoImagen")
        cat = Cat.objects.create(nombre="Armazones")
        datos = {"marca": "M", "precio": 1, "categoria": cat}
        seed = Prod.objects.create(nombre="Seed", imagen="productos/s_1.png", **datos)
        Img.objects.create(producto=seed, imagen="productos/s_2.png", orden=1)
        subido = Prod.objects.create(
            nombre="Subido", imagen="productos/v.png", imagen_subida="productos/nueva.jpg", **datos
        )
        pelado = Prod.objects.create(nombre="Pelado", **datos)

        call_command("migrate", verbosity=0)

        def galeria(pk):
            return [
                (i.archivo.name or i.imagen, i.es_principal)
                for i in Producto.objects.get(pk=pk).imagenes_galeria
            ]

        self.assertEqual(
            galeria(seed.pk), [("productos/s_1.png", True), ("productos/s_2.png", False)]
        )
        self.assertEqual(
            galeria(subido.pk), [("productos/nueva.jpg", True), ("productos/v.png", False)]
        )
        self.assertEqual(galeria(pelado.pk), [])


# ── Mensaje de stock negativo ─────────────────────────────────────────────────


class StockNegativoTest(TestCase):
    def test_stock_actual_y_minimo_negativos(self):
        from .forms import ProductoForm

        form = ProductoForm(data={"stock_actual": "-1", "stock_minimo": "-1"})
        for campo in ("stock_actual", "stock_minimo"):
            self.assertEqual(form.errors[campo], ["El stock no puede ser negativo."])
