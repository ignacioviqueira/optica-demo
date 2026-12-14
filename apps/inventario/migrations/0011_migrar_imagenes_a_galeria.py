"""
Pasa las imágenes de Producto a ProductoImagen. La subida por Gerencia queda como
principal; si no hay, la del seed. No se descarta ninguna.
"""

from django.db import migrations


def a_galeria(apps, schema_editor):
    Producto = apps.get_model("inventario", "Producto")
    ProductoImagen = apps.get_model("inventario", "ProductoImagen")
    for producto in Producto.objects.all():
        subida = producto.imagen_subida.name if producto.imagen_subida else ""
        if subida:
            ProductoImagen.objects.create(producto=producto, archivo=subida, es_principal=True)
        if producto.imagen:
            ProductoImagen.objects.create(
                producto=producto, imagen=producto.imagen, es_principal=not subida
            )
        elif not subida:
            primera = ProductoImagen.objects.filter(producto=producto).order_by("orden", "pk").first()
            if primera:
                primera.es_principal = True
                primera.save(update_fields=["es_principal"])


def a_producto(apps, schema_editor):
    """Devuelve la principal (y la del seed) a los campos de Producto."""
    Producto = apps.get_model("inventario", "Producto")
    ProductoImagen = apps.get_model("inventario", "ProductoImagen")
    for producto in Producto.objects.all():
        imagenes = ProductoImagen.objects.filter(producto=producto)
        principal = imagenes.filter(es_principal=True).first()
        if principal and principal.archivo:
            producto.imagen_subida = principal.archivo.name
        del_seed = imagenes.exclude(imagen="").filter(orden=0).first()
        if del_seed:
            producto.imagen = del_seed.imagen
            del_seed.delete()
        elif principal and principal.imagen:
            producto.imagen = principal.imagen
            principal.delete()
        producto.save(update_fields=["imagen", "imagen_subida"])
    # El esquema anterior no tiene `archivo`: esas filas se verían rotas
    ProductoImagen.objects.filter(imagen="").delete()


class Migration(migrations.Migration):

    dependencies = [("inventario", "0010_productoimagen_archivo_principal")]

    operations = [migrations.RunPython(a_galeria, a_producto)]
