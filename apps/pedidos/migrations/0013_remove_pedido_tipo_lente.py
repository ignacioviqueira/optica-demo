from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("pedidos", "0012_copiar_tipo_lente_a_los_renglones")]

    operations = [migrations.RemoveField(model_name="pedido", name="tipo_lente")]
