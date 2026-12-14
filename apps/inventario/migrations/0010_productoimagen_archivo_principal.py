from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("inventario", "0009_quitar_redondeo_historial")]

    operations = [
        migrations.AlterModelOptions(
            name="productoimagen",
            options={
                "ordering": ["orden", "pk"],
                "verbose_name": "Imagen de producto",
                "verbose_name_plural": "Imágenes de producto",
            },
        ),
        migrations.AlterField(
            model_name="productoimagen",
            name="imagen",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
        migrations.AddField(
            model_name="productoimagen",
            name="archivo",
            field=models.ImageField(blank=True, upload_to="productos/"),
        ),
        migrations.AddField(
            model_name="productoimagen",
            name="es_principal",
            field=models.BooleanField(default=False, verbose_name="principal"),
        ),
        migrations.AddConstraint(
            model_name="productoimagen",
            constraint=models.UniqueConstraint(
                condition=models.Q(("es_principal", True)),
                fields=("producto",),
                name="una_imagen_principal_por_producto",
                violation_error_message="El producto ya tiene una imagen principal.",
            ),
        ),
    ]
