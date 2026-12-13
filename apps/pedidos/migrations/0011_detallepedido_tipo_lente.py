from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("pedidos", "0010_pedido_receta_anonimizada_en")]

    operations = [
        migrations.AlterModelOptions(
            name="detallepedido",
            options={
                "ordering": ["pk"],
                "verbose_name": "Detalle de Pedido",
                "verbose_name_plural": "Detalles de Pedido",
            },
        ),
        migrations.AddField(
            model_name="detallepedido",
            name="tipo_lente",
            field=models.CharField(
                blank=True, choices=[("con_receta", "Con receta"), ("filtro_azul", "Filtro de luz azul"), ("descanso", "Lentes de descanso"), ("recambio", "Recambio de armazón"), ("neutro", "Lente neutro (sin aumento)")], default="", max_length=20
            ),
        ),
    ]
