from django.contrib import admin
from django.utils.html import format_html

from .models import (
    ActualizacionPrecioMasiva,
    Categoria,
    DetalleActualizacionPrecio,
    Producto,
)


@admin.register(Categoria)
class CategoriaAdmin(admin.ModelAdmin):
    list_display = ("nombre", "descripcion", "total_productos")
    search_fields = ("nombre",)

    @admin.display(description="Productos")
    def total_productos(self, obj):
        return obj.productos.count()


@admin.register(Producto)
class ProductoAdmin(admin.ModelAdmin):
    list_display = (
        "nombre",
        "marca",
        "categoria",
        "material",
        "forma",
        "precio",
        "stock_actual",
        "stock_minimo",
        "estado_stock",
        "activo",
    )
    list_filter = ("categoria", "marca", "material", "forma", "activo")
    search_fields = ("nombre", "marca")
    list_editable = ("stock_actual", "activo")

    @admin.display(description="Stock")
    def estado_stock(self, obj):
        if obj.stock_critico:
            return format_html(
                '<span style="color:red;font-weight:bold;">⚠ {}/{}</span>',
                obj.stock_actual,
                obj.stock_minimo,
            )
        return format_html(
            '<span style="color:green;">OK {}/{}</span>', obj.stock_actual, obj.stock_minimo
        )


class DetalleActualizacionPrecioInline(admin.TabularInline):
    model = DetalleActualizacionPrecio
    extra = 0
    can_delete = False
    readonly_fields = ("producto", "producto_nombre", "producto_marca", "precio_anterior", "precio_nuevo")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(ActualizacionPrecioMasiva)
class ActualizacionPrecioMasivaAdmin(admin.ModelAdmin):
    list_display = (
        "fecha",
        "usuario",
        "alcance_descripcion",
        "tipo_ajuste",
        "porcentaje",
        "cantidad_productos",
    )
    list_filter = ("tipo_ajuste",)
    inlines = [DetalleActualizacionPrecioInline]
    readonly_fields = [f.name for f in ActualizacionPrecioMasiva._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
