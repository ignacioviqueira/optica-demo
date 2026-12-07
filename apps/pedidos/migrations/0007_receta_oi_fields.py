from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("pedidos", "0006_pedido_sena_pagada_pedido_sena_pagada_en"),
    ]

    operations = [
        migrations.AddField(
            model_name="receta",
            name="esfera_oi",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=5, null=True),
        ),
        migrations.AddField(
            model_name="receta",
            name="cilindro_oi",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=5, null=True),
        ),
        migrations.AddField(
            model_name="receta",
            name="eje_oi",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
    ]
