"""
Retención de recetas oftalmológicas (dato de salud): pasados
RECETAS_RETENCION_MESES desde que el pedido quedó ENTREGADO o RECHAZADO, se
elimina la imagen y se anonimizan los datos de graduación: la receta queda
desvinculada del cliente y del pedido. El pedido se conserva.

La usan el comando `purgar_recetas` (manual) y el endpoint interno que llama n8n
todos los días.
"""

import datetime
import random
import secrets

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import Pedido, Receta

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


_GRADUACION = (
    "esfera_od", "cilindro_od", "eje_od", "esfera_oi", "cilindro_oi", "eje_oi", "dnp",
)


def _guardar_anonima(graduacion, anio):
    """
    Guarda solo la graduación y el año de emisión, sin usuario. El id es
    aleatorio: uno correlativo permitiría deducir de qué pedido salió.
    """
    Receta.objects.create(
        pk=10**12 + secrets.randbelow(10**15),
        usuario=None,
        fecha_emision=datetime.date(anio, 1, 1),
        **graduacion,
    )


def _mezclar_anonimas():
    """
    Reescribe todas las recetas anónimas en orden aleatorio. PostgreSQL anota en
    cada fila qué transacción la escribió: sin esto, cada receta anónima quedaría
    marcada igual que el pedido del que salió.
    """
    anonimas = Receta.objects.filter(usuario=None, pedidos__isnull=True)
    filas = list(anonimas.values("fecha_emision", *_GRADUACION))
    anonimas.delete()
    random.SystemRandom().shuffle(filas)
    for fila in filas:
        _guardar_anonima(fila, fila.pop("fecha_emision").year)


def purgar_recetas_vencidas():
    """
    Elimina la imagen y anonimiza la graduación de las recetas vencidas.
    Devuelve cuántos pedidos se purgaron.
    """
    purgados = 0
    anonimizadas = 0
    with transaction.atomic():
        for pedido in pedidos_con_receta_vencida():
            if pedido.receta_imagen:
                pedido.receta_imagen.delete(save=False)
            receta = pedido.receta
            pedido.receta = None
            pedido.receta_anonimizada_en = timezone.now()
            pedido.save(update_fields=["receta", "receta_imagen", "receta_anonimizada_en"])
            # Si otro pedido todavía no vencido usa la receta, se anonimiza más adelante
            if receta is not None and not receta.pedidos.exists():
                _guardar_anonima(
                    {campo: getattr(receta, campo) for campo in _GRADUACION},
                    receta.fecha_emision.year,
                )
                receta.delete()
                anonimizadas += 1
            purgados += 1
        if anonimizadas:
            _mezclar_anonimas()
    return purgados
