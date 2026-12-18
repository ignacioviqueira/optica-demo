"""
Servicios del módulo de pedidos que comparten el checkout web y el pedido en el local.

Mantener acá la creación del pedido evita que las dos pantallas se desincronicen en
lo importante: precio tomado de la base, descuento de stock, orden de bloqueo por pk
y aviso de stock crítico fuera de la transacción.
"""

from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from apps.integracion.webhooks import notificar_stock_critico
from apps.inventario.models import Producto

from .models import DetallePedido, Pedido, Receta


class PreciosCambiaron(Exception):
    """
    El carrito muestra precios distintos a los actuales: hay que reconfirmar.
    `cambios` mapea pk → (nombre, precio que vio el cliente, precio actual).
    """

    def __init__(self, cambios):
        super().__init__("Cambiaron los precios")
        self.cambios = cambios


def precio_del_carrito(item):
    """Precio que el navegador dice haber mostrado, o None si no es un número."""
    try:
        precio = Decimal(str(item["precio"]))
    except (InvalidOperation, KeyError):
        return None
    return precio if precio.is_finite() else None


def marcar_sena_pagada(pedido):
    """Registra el cobro de la seña en efectivo (lo usan RegistrarSenaView y el pedido local)."""
    pedido.sena_pagada = True
    pedido.sena_pagada_en = timezone.now()
    pedido.save(update_fields=["sena_pagada", "sena_pagada_en"])


def crear_pedido(
    *,
    usuario,
    items,
    tipos,
    receta_data=None,
    receta_imagen=None,
    con_receta=False,
    canal=Pedido.Canal.WEB,
    sena_pagada=False,
):
    """
    Crea un pedido pendiente de validación para `usuario`.

    `items` son dicts con "id", "cantidad" y, opcionalmente, "precio" (el que vio el
    cliente: sirve solo para avisar si cambió); `tipos` mapea str(id) → tipo de lente.
    Todo ocurre en una transacción atómica: si algo falla (producto sin stock, precio
    que cambió) no queda nada. Devuelve el pedido. Levanta ValueError (stock) o
    PreciosCambiaron. El aviso de stock crítico va fuera de la transacción para no
    bloquear el commit si n8n no responde.
    """
    validated = []
    cambios_de_precio = {}
    with transaction.atomic():
        for item in items:
            prod = get_object_or_404(Producto, pk=item["id"], activo=True)
            cantidad = max(1, int(item.get("cantidad", 1)))
            if prod.stock_actual < cantidad:
                raise ValueError(f"Stock insuficiente para {prod.nombre}.")
            # El precio SIEMPRE sale de la base. El del carrito solo sirve para
            # avisar si el cliente estaba viendo otro valor.
            visto = precio_del_carrito(item)
            if visto is not None and visto != prod.precio:
                cambios_de_precio[prod.pk] = (prod.nombre, visto, prod.precio)
            validated.append((prod, cantidad, prod.precio, tipos[str(item["id"])]))

        if cambios_de_precio:
            raise PreciosCambiaron(cambios_de_precio)

        total = sum(p * c for _, c, p, _ in validated)
        pedido = Pedido.objects.create(
            usuario=usuario,
            total=total,
            canal=canal,
            consentimiento_receta_en=timezone.now() if con_receta else None,
        )

        # Orden fijo por pk: dos carritos con los mismos productos no se traban entre sí.
        for prod, cantidad, precio, tipo in sorted(validated, key=lambda v: v[0].pk):
            DetallePedido.objects.create(
                pedido=pedido,
                producto=prod,
                cantidad=cantidad,
                precio_unitario=precio,
                tipo_lente=tipo,
            )
            prod.descontar_stock(cantidad)

        # Adjuntar receta (solo si algún armazón la lleva)
        campos = []
        if con_receta:
            if receta_data:
                pedido.receta = Receta.objects.create(usuario=usuario, **receta_data)
                campos.append("receta")
            if receta_imagen:
                pedido.receta_imagen = receta_imagen
                campos.append("receta_imagen")
        if campos:
            pedido.save(update_fields=campos)

        if sena_pagada and pedido.requiere_sena:
            marcar_sena_pagada(pedido)

    # Notificar stock crítico fuera de la transacción (no bloqueante)
    for prod, *_ in validated:
        if prod.stock_critico:
            notificar_stock_critico(prod)
    return pedido
