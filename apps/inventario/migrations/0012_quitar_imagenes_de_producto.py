from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [("inventario", "0011_migrar_imagenes_a_galeria")]

    operations = [
        migrations.RemoveField(model_name="producto", name="imagen"),
        migrations.RemoveField(model_name="producto", name="imagen_subida"),
    ]
