"""
Modelos del catálogo de productos (HU-02, HU-04, HU-05).

Producto es la entidad central del catálogo: armazones, cristales y accesorios.
La categoría determina qué productos aparecen en el VTO (solo "Armazones" tienen
imagen_vto) y cómo se filtra el catálogo.  La baja lógica (activo=False) preserva
el historial de ventas sin exponer productos discontinuados al público.

Hoy la óptica solo vende armazones: el panel de Gerencia (apps/inventario) ya no
expone la categoría (se asigna "Armazones" automáticamente al crear un producto),
pero el campo y el modelo Categoria se conservan tal cual para no romper el
catálogo del cliente ni el VTO, que sí filtran por categoría.
"""

from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.db import models, transaction
from django.templatetags.static import static


class Categoria(models.Model):
    """Agrupación de productos para filtrado y navegación del catálogo (HU-04, HU-05)."""

    nombre = models.CharField(max_length=100, unique=True)
    descripcion = models.TextField(blank=True)

    class Meta:
        verbose_name = "Categoría"
        verbose_name_plural = "Categorías"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


class Producto(models.Model):
    """
    Artículo del catálogo (armazón, cristal, accesorio) con inventario (HU-02, HU-04).

    Los campos de búsqueda y filtrado (marca, material, forma) alimentan la API
    de catálogo (HU-05).  imagen_vto es un PNG con fondo transparente usado
    exclusivamente por el módulo de prueba virtual para superponerlo sobre el
    rostro del cliente (HU-06).

    Imágenes:
      - De catálogo: filas de `ProductoImagen`, una de ellas marcada como principal.
      - Para la prueba virtual (una sola): `imagen_vto` (ruta en `static/`, seed) o
        `imagen_vto_subida` (archivo cargado por Gerencia en `MEDIA_ROOT`).
    Los templates y serializers usan `imagen_url`, `imagenes_galeria` e
    `imagen_vto_url`, que resuelven el origen de cada archivo.
    """

    nombre = models.CharField(max_length=200)
    marca = models.CharField(max_length=100)
    descripcion = models.TextField(blank=True)
    precio = models.DecimalField(max_digits=10, decimal_places=2)
    stock_actual = models.PositiveIntegerField(default=0)
    stock_minimo = models.PositiveIntegerField(default=5)
    categoria = models.ForeignKey(Categoria, on_delete=models.PROTECT, related_name="productos")
    imagen_vto = models.CharField(max_length=200, blank=True, default="")
    # Carga real desde el formulario de Gerencia — públicas, no son dato sensible
    # (no confundir con la vista protegida de recetas en apps.pedidos).
    imagen_vto_subida = models.ImageField(
        upload_to="productos/vto/",
        blank=True,
        null=True,
        validators=[FileExtensionValidator(["png"])],
    )
    material = models.CharField(max_length=100, blank=True)
    forma = models.CharField(max_length=100, blank=True)
    color = models.CharField(max_length=100, blank=True)
    medidas = models.CharField(max_length=100, blank=True)
    caracteristicas = models.JSONField(default=list, blank=True)
    # Baja lógica: oculta del catálogo pero conserva el histórico (HU-02)
    activo = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Producto"
        verbose_name_plural = "Productos"
        ordering = ["categoria", "marca", "nombre"]

    def __str__(self):
        return f"{self.marca} — {self.nombre}"

    @property
    def nombre_completo(self) -> str:
        """"Marca Modelo" (p. ej. "Carrera 8868"), como se muestra en pedidos."""
        return f"{self.marca} {self.nombre}".strip()

    @property
    def stock_critico(self) -> bool:
        """True cuando el stock llegó al mínimo o lo superó (dispara alerta HU-14)."""
        return self.stock_actual <= self.stock_minimo

    @property
    def imagenes_galeria(self) -> list:
        """Imágenes de catálogo: primero la principal y después las demás, en orden."""
        return sorted(self.imagenes.all(), key=lambda i: not i.es_principal)

    @property
    def imagen_url(self) -> str | None:
        """
        URL de la imagen principal. None si el producto no tiene imágenes: el template
        muestra entonces la imagen por defecto, nunca una imagen rota.
        En listados conviene `prefetch_related("imagenes")`.
        """
        galeria = self.imagenes_galeria
        return galeria[0].url if galeria else None

    @property
    def imagen_vto_url(self) -> str | None:
        """URL del PNG transparente que usa el VTO."""
        if self.imagen_vto_subida:
            return self.imagen_vto_subida.url
        if self.imagen_vto:
            return static(self.imagen_vto)
        return None

    def descontar_stock(self, cantidad: int) -> None:
        """
        Descuenta stock al confirmar una venta (HU-08). Lanza ValueError si es insuficiente.

        La verificación y la resta son un único UPDATE condicional (stock >= cantidad):
        la base bloquea la fila y reevalúa la condición, así dos pedidos simultáneos
        no pueden llevarse la misma última unidad aunque ambos hayan leído stock = 1.
        """
        descontadas = Producto.objects.filter(pk=self.pk, stock_actual__gte=cantidad).update(
            stock_actual=models.F("stock_actual") - cantidad
        )
        self.refresh_from_db(fields=["stock_actual"])
        if not descontadas:
            raise ValueError(
                f"Stock insuficiente para «{self}»: "
                f"{self.stock_actual} disponible(s), se requieren {cantidad}."
            )

    def reponer_stock(self, cantidad: int) -> None:
        """
        Devuelve unidades al stock al rechazar un pedido (inverso de descontar_stock).
        También usa F() para actualización atómica.
        """
        self.stock_actual = models.F("stock_actual") + cantidad
        self.save(update_fields=["stock_actual"])
        self.refresh_from_db(fields=["stock_actual"])


class ActualizacionPrecioMasiva(models.Model):
    """
    Historial de cambios de precio (HU-02): quién, cuándo, sobre qué armazones y con
    qué porcentaje. Los hay masivos (pantalla de actualización) e individuales (un
    cambio de precio al editar un producto). Es solo auditoría — no participa
    en el cálculo de ningún precio vigente. El detalle de qué productos cambiaron
    (y su precio anterior/nuevo) vive en `DetalleActualizacionPrecio`.
    """

    class TipoAjuste(models.TextChoices):
        AUMENTO = "aumento", "Aumento"
        DESCUENTO = "descuento", "Descuento"

    class Origen(models.TextChoices):
        MASIVA = "masiva", "Masiva"
        INDIVIDUAL = "individual", "Individual"

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="actualizaciones_precio",
    )
    fecha = models.DateTimeField(auto_now_add=True)
    alcance_descripcion = models.CharField(max_length=255)
    tipo_ajuste = models.CharField(max_length=10, choices=TipoAjuste.choices)
    origen = models.CharField(max_length=10, choices=Origen.choices, default=Origen.MASIVA)
    # Holgado: un cambio individual puede pasar de $100 a $100.000 (99.900 %)
    porcentaje = models.DecimalField(max_digits=15, decimal_places=2)
    cantidad_productos = models.PositiveIntegerField()

    class Meta:
        ordering = ["-fecha"]
        verbose_name = "Actualización masiva de precios"
        verbose_name_plural = "Actualizaciones masivas de precios"

    def __str__(self):
        signo = "+" if self.tipo_ajuste == self.TipoAjuste.AUMENTO else "-"
        return (
            f"{signo}{self.porcentaje}% — {self.alcance_descripcion} "
            f"({self.cantidad_productos} productos, {self.fecha:%d/%m/%Y %H:%M})"
        )


class DetalleActualizacionPrecio(models.Model):
    """
    Línea de detalle de una actualización masiva: qué producto cambió y a qué
    precio. Guarda nombre/marca como texto además del FK (que puede quedar en
    null si el producto se borra alguna vez) para que el historial siga siendo
    legible — el mismo criterio que `DetallePedido.precio_unitario`.
    """

    actualizacion = models.ForeignKey(
        ActualizacionPrecioMasiva, on_delete=models.CASCADE, related_name="detalles"
    )
    producto = models.ForeignKey(
        Producto, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    producto_nombre = models.CharField(max_length=200)
    producto_marca = models.CharField(max_length=100)
    precio_anterior = models.DecimalField(max_digits=10, decimal_places=2)
    precio_nuevo = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        ordering = ["producto_marca", "producto_nombre"]
        verbose_name = "Detalle de actualización de precio"
        verbose_name_plural = "Detalles de actualización de precio"

    def __str__(self):
        return f"{self.producto_marca} {self.producto_nombre}: ${self.precio_anterior} → ${self.precio_nuevo}"


class ProductoImagen(models.Model):
    """
    Imagen de catálogo de un producto. Puede ser un archivo cargado por Gerencia
    (`archivo`, en media/) o una ruta vendorizada del seed (`imagen`, en static/).

    Cada producto con imágenes tiene exactamente una principal: la restricción
    impide dos, y `save()` / `delete()` se ocupan de que no quede ninguna.
    """

    producto = models.ForeignKey(Producto, on_delete=models.CASCADE, related_name="imagenes")
    imagen = models.CharField(max_length=200, blank=True, default="")
    archivo = models.ImageField(upload_to="productos/", blank=True)
    es_principal = models.BooleanField("principal", default=False)
    orden = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["orden", "pk"]
        verbose_name = "Imagen de producto"
        verbose_name_plural = "Imágenes de producto"
        constraints = [
            models.UniqueConstraint(
                fields=["producto"],
                condition=models.Q(es_principal=True),
                name="una_imagen_principal_por_producto",
                violation_error_message="El producto ya tiene una imagen principal.",
            )
        ]

    def __str__(self):
        return f"{self.producto} — imagen {self.orden}"

    @property
    def url(self) -> str:
        return self.archivo.url if self.archivo else static(self.imagen)

    def save(self, *args, **kwargs):
        otras = ProductoImagen.objects.filter(producto_id=self.producto_id).exclude(pk=self.pk)
        if not otras.filter(es_principal=True).exists():
            self.es_principal = True
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        """Si se quita la principal, pasa a serlo la siguiente."""
        resultado = super().delete(*args, **kwargs)
        restantes = ProductoImagen.objects.filter(producto_id=self.producto_id)
        if not restantes.filter(es_principal=True).exists():
            siguiente = restantes.first()
            if siguiente:
                restantes.filter(pk=siguiente.pk).update(es_principal=True)
        return resultado

    @transaction.atomic
    def hacer_principal(self) -> None:
        # Primero se desmarca la actual: la restricción no admite dos ni por un instante
        ProductoImagen.objects.filter(producto_id=self.producto_id).update(es_principal=False)
        ProductoImagen.objects.filter(pk=self.pk).update(es_principal=True)
        self.es_principal = True
