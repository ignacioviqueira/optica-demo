from rest_framework import serializers

from .models import Categoria, Producto


class CategoriaSerializer(serializers.ModelSerializer):
    class Meta:
        model = Categoria
        fields = ["id", "nombre", "descripcion"]


class ProductoSerializer(serializers.ModelSerializer):
    categoria_nombre = serializers.CharField(source="categoria.nombre", read_only=True)
    imagen_url = serializers.SerializerMethodField()
    imagen_vto_url = serializers.SerializerMethodField()
    stock_critico = serializers.BooleanField(read_only=True)

    class Meta:
        model = Producto
        fields = [
            "id",
            "nombre",
            "marca",
            "descripcion",
            "precio",
            "stock_actual",
            "stock_minimo",
            "stock_critico",
            "categoria",
            "categoria_nombre",
            "material",
            "forma",
            "color",
            "medidas",
            "caracteristicas",
            "imagen_url",
            "imagen_vto_url",
        ]

    def _abs(self, ruta):
        request = self.context.get("request")
        if ruta and request:
            return request.build_absolute_uri(ruta)
        return None

    # La resolución static vs. media vive en Producto.imagen_url / imagen_vto_url.
    def get_imagen_url(self, obj):
        return self._abs(obj.imagen_url)

    def get_imagen_vto_url(self, obj):
        return self._abs(obj.imagen_vto_url)
