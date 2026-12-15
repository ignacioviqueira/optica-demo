"""
Matemática de la actualización masiva de precios (HU-02) — aislada en un módulo propio
para poder testearla sin pasar por la vista ni la base de datos.
"""

from decimal import ROUND_HALF_UP, Decimal

_CENTENA = Decimal("100")


def redondear_centena(valor: Decimal) -> Decimal:
    """Centena más cercana, mitad hacia arriba: 19.550 → 19.600, 19.545 → 19.500."""
    return (valor / _CENTENA).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * _CENTENA


def porcentaje_de_cambio(anterior: Decimal, nuevo: Decimal) -> Decimal:
    """Porcentaje (sin signo, 2 decimales) en que `nuevo` difiere de `anterior`."""
    if anterior <= 0:
        return Decimal("0.00")
    return abs((nuevo - anterior) / anterior * 100).quantize(Decimal("0.01"), ROUND_HALF_UP)


def calcular_nuevo_precio(precio: Decimal, tipo_ajuste: str, porcentaje: Decimal) -> Decimal:
    """
    Aplica un aumento o descuento porcentual y redondea SIEMPRE a la centena.

    Args:
        precio:      Precio actual (> 0).
        tipo_ajuste: "aumento" o "descuento".
        porcentaje:  Entre 0.01 y 100 (se valida en la vista, no acá).

    Returns:
        Nuevo precio. Un descuento puede dar 0 (porcentaje grande o precio de $100 o
        menos): quien llama debe rechazar esos casos antes de guardar.
    """
    signo = Decimal(-1) if tipo_ajuste == "descuento" else Decimal(1)
    nuevo = redondear_centena(precio * (Decimal(1) + signo * porcentaje / Decimal(100)))
    # Un aumento nunca puede dejar el precio igual o más bajo (ni un descuento igual o
    # más alto): si la centena más cercana lo hace, se toma la siguiente en su sentido.
    if signo > 0 and nuevo <= precio:
        nuevo = (precio // _CENTENA + 1) * _CENTENA
    elif signo < 0 and nuevo >= precio:
        nuevo = ((precio - Decimal("0.01")) // _CENTENA) * _CENTENA  # la mayor por debajo
    return nuevo
