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

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.pedidos.retencion import (
    fecha_de_corte,
    pedidos_con_receta_vencida,
    purgar_recetas_vencidas,
)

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
        if options["dry_run"]:
            meses = settings.RECETAS_RETENCION_MESES
            pedidos = pedidos_con_receta_vencida()
            self.stdout.write(
                self.style.WARNING(
                    f"[dry-run] {pedidos.count()} pedido(s) con receta vencida "
                    f"(> {meses} mes(es) desde finalizado_en, corte: {fecha_de_corte():%d/%m/%Y})."
                )
            )
            for pedido in pedidos:
                self.stdout.write(
                    f"  - Pedido #{pedido.pk} ({pedido.get_estado_display()}, "
                    f"finalizado el {pedido.finalizado_en:%d/%m/%Y})"
                )
            return

        purgados = purgar_recetas_vencidas()
        self.stdout.write(self.style.SUCCESS(f"✓ {purgados} pedido(s) purgado(s)."))
