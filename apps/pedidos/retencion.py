"""
Retención de recetas oftalmológicas (dato de salud): pasados
RECETAS_RETENCION_MESES desde que el pedido quedó ENTREGADO o RECHAZADO, se
borran la imagen y los datos de graduación. El pedido se conserva.

La usan el comando `purgar_recetas` (manual) y el endpoint interno que llama n8n
todos los días.
"""

import datetime

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from .models import Pedido

# Aproximación de "N meses" en días, consistente con el resto del proyecto
# (seed_demo también aproxima meses con timedelta(days=...) en vez de sumar
# dateutil como dependencia nueva).
_DIAS_POR_MES = 30


def fecha_de_corte():
    meses = settings.RECETAS_RETENCION_MESES
    return timezone.now() - datetime.timedelta(days=_DIAS_POR_MES * meses)


def pedidos_con_receta_vencida():
    return (
        Pedido.objects.filter(
            estado__in=[Pedido.Estado.ENTREGADO, Pedido.Estado.RECHAZADO],
            finalizado_en__isnull=False,
            finalizado_en__lte=fecha_de_corte(),
        )
        .filter(Q(receta__isnull=False) | (Q(receta_imagen__isnull=False) & ~Q(receta_imagen="")))
        .select_related("receta")
        .order_by("pk")
    )


def purgar_recetas_vencidas():
    """Borra las recetas vencidas y devuelve cuántos pedidos se purgaron."""
    purgados = 0
    for pedido in pedidos_con_receta_vencida():
        if pedido.receta_imagen:
            pedido.receta_imagen.delete(save=False)
        receta = pedido.receta
        pedido.receta = None
        pedido.save(update_fields=["receta", "receta_imagen"])
        if receta is not None:
            receta.delete()
        purgados += 1
    return purgados
