"""
Coherencia de los datos de demo: lo que un tribunal puede abrir o leer en el
dashboard tiene que tener sentido.
"""

import datetime
import io
import shutil
import tempfile
from collections import Counter, defaultdict
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db.models import F
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.inventario.management.commands import seed_demo
from apps.inventario.models import Producto
from apps.pedidos.models import DetallePedido, Pedido
from apps.vto.models import EventoVTO

User = get_user_model()
E = Pedido.Estado
PERIODOS = ("hoy", "semana", "mes", "todo")


def local(momento):
    return timezone.localtime(momento)


class DatosSembrados(TestCase):
    """Siembra una vez por clase, en un MEDIA_ROOT temporal."""

    AHORA = None  # None = ahora; si no, (año, mes, día, hora, minuto)

    @classmethod
    def setUpClass(cls):
        cls._media = tempfile.mkdtemp()
        cls._ajustes = override_settings(MEDIA_ROOT=cls._media)
        cls._ajustes.enable()
        cls._reloj = None
        if cls.AHORA:
            instante = timezone.make_aware(datetime.datetime(*cls.AHORA))
            cls._reloj = patch("django.utils.timezone.now", return_value=instante)
            cls._reloj.start()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        if cls._reloj:
            cls._reloj.stop()
        cls._ajustes.disable()
        shutil.rmtree(cls._media, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", stdout=io.StringIO())

    def dashboard(self, periodo):
        self.client.force_login(User.objects.get(email="gerencia@optica.demo"))
        return self.client.get(reverse("dashboard:index"), {"periodo": periodo}).context


class InvariantesDelDashboard:
    """Valen para cualquier momento en que se siembre."""

    def test_conversion_vto_creible_en_los_cuatro_periodos(self):
        for periodo in PERIODOS:
            tasa = self.dashboard(periodo)["tasa_conversion"]
            self.assertTrue(20 <= tasa <= 45, f"{periodo}: {tasa} %")

    def test_cada_modelo_vendido_se_probo_mas_de_lo_que_se_vendio(self):
        hoy = timezone.localdate()
        for dias in (0, 6, 29, None):
            pedidos = Pedido.objects.exclude(estado=E.RECHAZADO)
            eventos = EventoVTO.objects.all()
            if dias is not None:
                desde = hoy - datetime.timedelta(days=dias)
                pedidos = pedidos.filter(fecha__date__gte=desde)
                eventos = eventos.filter(timestamp__date__gte=desde)
            vendidas = Counter()
            for d in DetallePedido.objects.filter(pedido__in=pedidos):
                vendidas[d.producto_id] += d.cantidad
            probadas = Counter(eventos.values_list("producto_id", flat=True))
            for producto, unidades in vendidas.items():
                self.assertGreater(probadas[producto], unidades, f"{dias} días, producto {producto}")

    def test_hoy_y_semana_tienen_datos(self):
        for periodo in ("hoy", "semana"):
            c = self.dashboard(periodo)
            for clave in ("volumen_pedidos", "ventas_total", "clientes_nuevos", "total_pruebas"):
                self.assertGreater(c[clave], 0, f"{periodo}: {clave}")

    def test_clientes_nuevos_cambia_con_el_periodo(self):
        hoy, semana, mes, todo = (self.dashboard(p)["clientes_nuevos"] for p in PERIODOS)
        self.assertLess(hoy, mes)
        self.assertLessEqual(hoy, semana)
        self.assertLess(semana, mes)
        self.assertLess(mes, todo)

    def test_nada_ocurre_en_el_futuro(self):
        ahora = timezone.now()
        for campo in ("fecha", "sena_pagada_en", "finalizado_en"):
            self.assertFalse(Pedido.objects.filter(**{f"{campo}__gt": ahora}).exists(), campo)
        self.assertFalse(EventoVTO.objects.filter(timestamp__gt=ahora).exists())
        self.assertFalse(User.objects.filter(rol="cliente", date_joined__gt=ahora).exists())

    def test_situacion_para_la_demo(self):
        pendientes = Pedido.objects.filter(estado=E.PENDIENTE_VALIDACION)
        self.assertEqual(sum(p.demorado for p in pendientes), 2)
        plan_b = pendientes.get(usuario__email="cliente@optica.demo")
        self.assertEqual(plan_b.tipos_lente, ["con_receta"])
        self.assertFalse(plan_b.sena_pagada)
        self.assertTrue(plan_b.receta_imagen)
        self.assertEqual(plan_b.datos_receta_faltantes, [])
        for estado in (E.EN_PROCESO, E.LISTO_RETIRAR):
            self.assertTrue(Pedido.objects.filter(estado=estado).exists(), estado)
        criticos = Producto.objects.filter(activo=True, stock_actual__lte=F("stock_minimo"))
        self.assertEqual(criticos.count(), 3)


class SeedCoherenteTest(InvariantesDelDashboard, DatosSembrados):
    def test_los_motivos_de_rechazo_corresponden_al_tipo_de_lente(self):
        rechazados = Pedido.objects.filter(estado=E.RECHAZADO)
        usados = set()
        for p in rechazados:
            con_receta = p.requiere_receta
            lista = seed_demo.MOTIVOS_CON_RECETA if con_receta else seed_demo.MOTIVOS_SIN_RECETA
            self.assertIn(p.motivo_rechazo, lista, p.pk)
            self.assertFalse(p.sena_pagada, p.pk)
            usados.add(p.motivo_rechazo)
        self.assertGreater(len(usados), 4)

    def test_cada_motivo_se_ve_en_la_receta(self):
        for p in Pedido.objects.filter(
            estado=E.RECHAZADO, detalles__tipo_lente="con_receta"
        ).distinct():
            if p.motivo_rechazo == seed_demo.MOTIVO_ILEGIBLE:
                self.assertTrue(p.receta_imagen, p.pk)
                self.assertIsNone(p.receta, p.pk)
            elif p.motivo_rechazo == seed_demo.MOTIVO_SIN_EJE:
                self.assertEqual(p.datos_receta_faltantes, ["eje OI"], p.pk)
            elif p.motivo_rechazo == seed_demo.MOTIVO_VENCIDA:
                antiguedad = local(p.fecha).date() - p.receta.fecha_emision
                self.assertGreater(antiguedad.days, 365, p.pk)
            else:
                self.assertLessEqual(p.receta.esfera_od, Decimal("-4"), p.pk)

    def test_no_hay_pedidos_de_lentes_de_descanso(self):
        validos = set(Pedido.TipoLente.values) - {Pedido.TipoLente.DESCANSO}
        usados = set(DetallePedido.objects.values_list("tipo_lente", flat=True))
        self.assertLessEqual(usados, validos)

    def test_la_mayoria_lleva_un_armazon_y_algunos_dos_combinados(self):
        pedidos = list(Pedido.objects.prefetch_related("detalles"))
        renglones = Counter(len(p.detalles.all()) for p in pedidos)
        self.assertEqual(set(renglones), {1, 2})
        self.assertGreater(renglones[1], renglones[2] * 3)
        mixtos = [p for p in pedidos if len(p.tipos_lente) > 1]
        self.assertTrue(any(set(p.tipos_lente) == {"con_receta", "filtro_azul"} for p in mixtos))
        for p in mixtos:
            self.assertFalse({"con_receta", "recambio"} <= set(p.tipos_lente), p.pk)
        for estado in (E.EN_PROCESO, E.LISTO_RETIRAR):
            self.assertTrue(
                any(p.estado == estado and p.requiere_receta for p in mixtos), estado
            )
        for p in mixtos:
            if p.requiere_receta and p.sena_pagada:  # seña sobre el total, no por renglón
                self.assertEqual(p.sena_monto, (p.total * Decimal("0.4")).quantize(Decimal("1"), "ROUND_HALF_UP"))

    def test_las_recetas_son_plausibles(self):
        por_cliente = defaultdict(list)
        sin_cilindro = total = 0
        pedidos = Pedido.objects.filter(receta__isnull=False).select_related("receta")
        for p in pedidos:
            r = p.receta
            total += 1
            sin_cilindro += r.cilindro_od == 0
            self.assertLessEqual(abs(r.esfera_od - r.esfera_oi), 1, p.pk)
            for cilindro, eje in ((r.cilindro_od, r.eje_od), (r.cilindro_oi, r.eje_oi)):
                self.assertTrue(-2 <= cilindro <= 0, p.pk)
                if eje is not None:
                    self.assertEqual(eje == 0, cilindro == 0, p.pk)
                    self.assertTrue(0 <= eje <= 180, p.pk)
            self.assertTrue(58 <= r.dnp <= 70, p.pk)
            if p.motivo_rechazo != seed_demo.MOTIVO_VENCIDA:
                dias = (local(p.fecha).date() - r.fecha_emision).days
                self.assertTrue(30 <= dias <= 335, f"#{p.pk}: {dias} días")
            por_cliente[p.usuario_id].append(r)
        self.assertGreater(sin_cilindro / total, 0.3)
        for recetas in por_cliente.values():  # la misma persona, graduación parecida
            esferas = [r.esfera_od for r in recetas]
            self.assertLessEqual(max(esferas) - min(esferas), Decimal("0.5"))

    def test_las_emisiones_de_un_cliente_siguen_el_orden_de_sus_pedidos(self):
        anterior = {}
        repetidos = 0
        for p in Pedido.objects.filter(receta__isnull=False).order_by("fecha"):
            if p.usuario_id in anterior:
                repetidos += 1
                self.assertGreaterEqual(p.receta.fecha_emision, anterior[p.usuario_id], p.pk)
            anterior[p.usuario_id] = p.receta.fecha_emision
        self.assertGreater(repetidos, 5)

    def test_la_receta_del_pedido_de_demo_es_de_hace_dos_meses(self):
        plan_b = Pedido.objects.get(
            usuario__email="cliente@optica.demo", estado=E.PENDIENTE_VALIDACION
        )
        hoy = timezone.localdate()
        self.assertEqual((hoy - plan_b.receta.fecha_emision).days, 61)

    def test_sena_el_mismo_dia_o_hasta_2_despues_y_antes_de_la_entrega(self):
        for p in Pedido.objects.all():
            if p.sena_pagada_en:
                self.assertGreaterEqual(local(p.sena_pagada_en).hour, 9, p.pk)
                dias = (local(p.sena_pagada_en).date() - local(p.fecha).date()).days
                self.assertTrue(0 <= dias <= 2, f"#{p.pk}: {dias}")
                self.assertGreaterEqual(p.sena_pagada_en, p.fecha)
                if p.estado == E.ENTREGADO:
                    self.assertLess(p.sena_pagada_en, p.finalizado_en, p.pk)
            fabricado = p.estado in (E.EN_PROCESO, E.LISTO_RETIRAR, E.ENTREGADO)
            self.assertEqual(p.sena_pagada, fabricado and p.requiere_receta, p.pk)
            if p.finalizado_en:
                self.assertGreaterEqual(p.finalizado_en, p.fecha, p.pk)
            self.assertEqual(bool(p.finalizado_en), p.estado in (E.ENTREGADO, E.RECHAZADO), p.pk)

    def test_el_numero_de_pedido_sigue_el_orden_de_las_fechas(self):
        fechas = list(Pedido.objects.order_by("pk").values_list("fecha", flat=True))
        self.assertEqual(fechas, sorted(fechas))

    def test_con_receta_una_unidad_por_armazon_y_total_correcto(self):
        for p in Pedido.objects.prefetch_related("detalles"):
            con_receta = [d for d in p.detalles.all() if d.tipo_lente == "con_receta"]
            self.assertTrue(all(d.cantidad == 1 for d in con_receta), p.pk)
            self.assertEqual(p.total, sum(d.cantidad * d.precio_unitario for d in p.detalles.all()))

    def test_cada_cliente_se_registra_antes_de_comprar_o_probar(self):
        for modelo, campo, momento in ((Pedido, "usuario", "fecha"), (EventoVTO, "usuario", "timestamp")):
            antes = modelo.objects.filter(**{f"{momento}__lt": F(f"{campo}__date_joined")})
            self.assertFalse(antes.exists(), modelo.__name__)

    def test_las_pruebas_son_sesiones_de_2_a_6_modelos(self):
        eventos = defaultdict(list)
        for usuario, producto, momento in EventoVTO.objects.order_by("timestamp").values_list(
            "usuario_id", "producto_id", "timestamp"
        ):
            eventos[usuario].append((momento, producto))
        tamanos = []
        for lista in eventos.values():
            sesion = [lista[0]]
            for anterior, actual in zip(lista, lista[1:]):
                if actual[0] - anterior[0] > datetime.timedelta(minutes=2):
                    tamanos.append(len(sesion))
                    sesion = []
                sesion.append(actual)
            tamanos.append(len(sesion))
        # Dos sesiones de un cliente pueden quedar pegadas, o cortarse a medianoche
        normales = sum(2 <= n <= 6 for n in tamanos) / len(tamanos)
        self.assertGreater(normales, 0.95)

    def test_hay_compras_precedidas_por_la_prueba_del_mismo_armazon(self):
        precedidos = total = 0
        for p in Pedido.objects.prefetch_related("detalles"):
            total += 1
            probados = EventoVTO.objects.filter(
                usuario_id=p.usuario_id,
                timestamp__lte=p.fecha,
                timestamp__date__gte=local(p.fecha).date() - datetime.timedelta(days=7),
                producto_id__in=[d.producto_id for d in p.detalles.all()],
            )
            precedidos += probados.exists()
        self.assertTrue(0.25 < precedidos / total < 0.75, precedidos / total)

    def test_sembrar_de_nuevo_no_duplica(self):
        antes = (User.objects.count(), Pedido.objects.count(), EventoVTO.objects.count())
        call_command("seed_demo", stdout=io.StringIO())
        self.assertEqual(
            (User.objects.count(), Pedido.objects.count(), EventoVTO.objects.count()), antes
        )


class SeedDomingoDeMadrugadaTest(InvariantesDelDashboard, DatosSembrados):
    AHORA = (2026, 12, 13, 0, 20)


class SeedMartesTempranoTest(InvariantesDelDashboard, DatosSembrados):
    AHORA = (2026, 12, 15, 9, 0)

    def test_no_hay_cobros_de_madrugada(self):
        for p in Pedido.objects.exclude(sena_pagada_en=None):
            self.assertGreaterEqual(local(p.sena_pagada_en).hour, 9, p.pk)


class SeedLunesDeTardeTest(InvariantesDelDashboard, DatosSembrados):
    AHORA = (2027, 3, 1, 18, 40)
