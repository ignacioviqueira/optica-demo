from django.db import migrations


def a_los_renglones(apps, schema_editor):
    """El tipo de lente del pedido pasa a todos sus renglones."""
    Pedido = apps.get_model("pedidos", "Pedido")
    DetallePedido = apps.get_model("pedidos", "DetallePedido")
    con_tipo = Pedido.objects.exclude(tipo_lente="")
    # La migración siguiente borra la columna: sin renglones el dato se perdería
    sin_renglones = list(con_tipo.filter(detalles__isnull=True).values_list("pk", flat=True))
    if sin_renglones:
        raise RuntimeError(f"Pedidos con tipo de lente y sin renglones: {sin_renglones}")
    for tipo in con_tipo.values_list("tipo_lente", flat=True).distinct().order_by():
        DetallePedido.objects.filter(pedido__tipo_lente=tipo).update(tipo_lente=tipo)


def al_pedido(apps, schema_editor):
    """Vuelta atrás: el pedido queda con "con receta" si algún renglón la llevaba."""
    Pedido = apps.get_model("pedidos", "Pedido")
    for pedido in Pedido.objects.prefetch_related("detalles"):
        tipos = [d.tipo_lente for d in pedido.detalles.all() if d.tipo_lente]
        if tipos:
            pedido.tipo_lente = "con_receta" if "con_receta" in tipos else tipos[0]
            pedido.save(update_fields=["tipo_lente"])


class Migration(migrations.Migration):
    dependencies = [("pedidos", "0011_detallepedido_tipo_lente")]

    operations = [migrations.RunPython(a_los_renglones, al_pedido)]
