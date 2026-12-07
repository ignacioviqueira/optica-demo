"""
python manage.py purgar_recetas [--dry-run]

Política de retención de recetas oftalmológicas (dato de salud sensible, HU-03):
borra el archivo de imagen de receta y elimina los datos numéricos de prescripción
(esfera, cilindro, eje, DNP) de los pedidos ENTREGADO o RECHAZADO cuya fecha de
finalización (`Pedido.finalizado_en`) supera RECETAS_RETENCION_MESES (ver settings,
default 12 meses). El pedido y sus detalles de venta se conservan para el historial
comercial — solo se elimina el dato sensible, tal como se informa en el texto de
consentimiento mostrado en el checkout.
"""

import datetime

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from apps.pedidos.models import Pedido

# Aproximación de "N meses" en días, consistente con el resto del proyecto
# (seed_demo también aproxima meses con timedelta(days=...) en vez de sumar
# dateutil como dependencia nueva).
_DIAS_POR_MES = 30


class Command(BaseCommand):
    help = (
        "Purga (borra) las recetas de pedidos entregados/rechazados que superaron "
        "RECETAS_RETENCION_MESES desde su finalización."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Solo muestra qué pedidos se purgarían, sin modificar nada.",
        )

    def handle(self, *args, **options):
        meses = settings.RECETAS_RETENCION_MESES
        cutoff = timezone.now() - datetime.timedelta(days=_DIAS_POR_MES * meses)

        pedidos = (
            Pedido.objects.filter(
                estado__in=[Pedido.Estado.ENTREGADO, Pedido.Estado.RECHAZADO],
                finalizado_en__isnull=False,
                finalizado_en__lte=cutoff,
            )
            .filter(Q(receta__isnull=False) | (Q(receta_imagen__isnull=False) & ~Q(receta_imagen="")))
            .select_related("receta")
            .order_by("pk")
        )

        total = pedidos.count()

        if options["dry_run"]:
            self.stdout.write(
                self.style.WARNING(
                    f"[dry-run] {total} pedido(s) con receta vencida "
                    f"(> {meses} mes(es) desde finalizado_en, corte: {cutoff:%d/%m/%Y})."
                )
            )
            for pedido in pedidos:
                self.stdout.write(
                    f"  - Pedido #{pedido.pk} ({pedido.get_estado_display()}, "
                    f"finalizado el {pedido.finalizado_en:%d/%m/%Y})"
                )
            return

        purgados = 0
        for pedido in pedidos:
            if pedido.receta_imagen:
                pedido.receta_imagen.delete(save=False)
            receta = pedido.receta
            pedido.receta = None
            pedido.save(update_fields=["receta", "receta_imagen"])
            if receta is not None:
                receta.delete()
            purgados += 1

        self.stdout.write(self.style.SUCCESS(f"✓ {purgados} pedido(s) purgado(s)."))
