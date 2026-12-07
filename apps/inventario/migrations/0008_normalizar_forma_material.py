"""
Normaliza los valores históricos de `forma` y `material` a las opciones fijas que
ahora ofrece el formulario de alta/edición (ver apps/inventario/forms.py):

  Forma:    Rectangular, Cuadrado, Redondo, Ojo de gato, Aviador, Hexagonal, Otro
  Material: Acetato, Metal, Titanio, Acetato y metal, Inyectado/TR90, Otro

El seed original traía variantes que no entran en ninguna opción tal cual
(formas "Browline"/"Ovalado" sin equivalente exacto, o materiales propios de
marca como "O-Matter"/"Propionato"). Se mapean al valor fijo más parecido, o a
"Otro" cuando no hay un equivalente razonable, para no inventar un dato falso.
"""

from django.db import migrations

FORMA_MAP = {
    "browline": "Otro",
    "ovalado": "Otro",
    # ya coinciden con las opciones fijas, normalizamos mayúsculas/espacios igual
    "rectangular": "Rectangular",
    "cuadrado": "Cuadrado",
    "redondo": "Redondo",
    "redondeado": "Redondo",
    "ojo de gato": "Ojo de gato",
    "aviador": "Aviador",
    "hexagonal": "Hexagonal",
}

MATERIAL_MAP = {
    "o-matter": "Inyectado/TR90",
    "o matter": "Inyectado/TR90",
    "omatter": "Inyectado/TR90",
    "propionato": "Otro",
    "acetato y titanio": "Acetato y metal",
    # ya coinciden con las opciones fijas, normalizamos mayúsculas/espacios igual
    "acetato": "Acetato",
    "metal": "Metal",
    "titanio": "Titanio",
    "acetato y metal": "Acetato y metal",
    "inyectado/tr90": "Inyectado/TR90",
    "inyectado": "Inyectado/TR90",
    "tr90": "Inyectado/TR90",
}


def _normalizar(apps, valor_map, campo):
    Producto = apps.get_model("inventario", "Producto")
    valores_actuales = Producto.objects.exclude(**{campo: ""}).values_list(campo, flat=True).distinct()
    for valor in valores_actuales:
        clave = valor.strip().lower()
        nuevo = valor_map.get(clave)
        if nuevo and nuevo != valor:
            Producto.objects.filter(**{campo: valor}).update(**{campo: nuevo})


def normalizar_forward(apps, schema_editor):
    _normalizar(apps, FORMA_MAP, "forma")
    _normalizar(apps, MATERIAL_MAP, "material")


def normalizar_backward(apps, schema_editor):
    # No hay forma de recuperar el dato original (es una normalización con
    # pérdida: "Browline" y "Ovalado" ya quedaron como "Otro"); no-op.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("inventario", "0007_producto_imagen_subida_producto_imagen_vto_subida_and_more"),
    ]

    operations = [
        migrations.RunPython(normalizar_forward, normalizar_backward),
    ]
