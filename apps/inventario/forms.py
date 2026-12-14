import re

from django import forms
from django.core.exceptions import ValidationError
from PIL import Image, UnidentifiedImageError

from .models import Producto, ProductoImagen

_INPUT = "form-control"
_SELECT = "form-select"
_CHECK = "form-check-input"

# La óptica solo vende armazones: Forma y Material son un vocabulario fijo para
# que el buscador/filtro del inventario funcione sin variantes sueltas por
# tipeo (ver migración 0008_normalizar_forma_material para el dato histórico).
FORMAS = [
    ("", "Seleccioná una forma…"),
    ("Rectangular", "Rectangular"),
    ("Cuadrado", "Cuadrado"),
    ("Redondo", "Redondo"),
    ("Ojo de gato", "Ojo de gato"),
    ("Aviador", "Aviador"),
    ("Hexagonal", "Hexagonal"),
    ("Otro", "Otro"),
]

MATERIALES = [
    ("", "Seleccioná un material…"),
    ("Acetato", "Acetato"),
    ("Metal", "Metal"),
    ("Titanio", "Titanio"),
    ("Acetato y metal", "Acetato y metal"),
    ("Inyectado/TR90", "Inyectado/TR90"),
    ("Otro", "Otro"),
]

_MAX_IMAGEN_BYTES = 5 * 1024 * 1024
_EXTS_IMAGEN = {"jpg", "jpeg", "png", "webp"}
_TIPOS_IMAGEN = {"image/jpeg", "image/png", "image/webp"}


def normalizar_marca(valor: str) -> str:
    """
    Clave de comparación para detectar marcas duplicadas que solo difieren en
    mayúsculas, espacios o guiones ("Ray-Ban" / "Rayban" / "ray ban" → lo mismo).
    """
    return re.sub(r"[\s\-]+", "", valor or "").lower()


class VariosArchivosInput(forms.FileInput):
    allow_multiple_selected = True


class ImagenField(forms.ImageField):
    """ImageField que avisa en voseo, y con el nombre, cuando el archivo no es una imagen."""

    formatos = "JPG, PNG o WebP"

    def clean(self, data, initial=None):
        try:
            return super().clean(data, initial)
        except ValidationError as error:
            if {e.code for e in error.error_list} & {"invalid_image", "invalid_extension"}:
                raise ValidationError(
                    f"«{data.name}» no es una imagen válida. Usá {self.formatos}.",
                    code="invalid_image",
                ) from error
            raise


class ImagenVtoField(ImagenField):
    formatos = "PNG"


class VariasImagenesField(ImagenField):
    """Acepta varios archivos y valida cada uno."""

    widget = VariosArchivosInput

    def clean(self, data, initial=None):
        archivos = data if isinstance(data, (list, tuple)) else [data]
        limpiar = super().clean
        limpios = []
        for archivo in filter(None, archivos):
            try:
                limpios.append(limpiar(archivo))
            except ValidationError as error:
                if error.code == "invalid_image":  # el aviso ya nombra el archivo
                    raise
                raise ValidationError(f"{archivo.name}: {error.messages[0]}") from error
        return limpios


class ProductoForm(forms.ModelForm):
    forma = forms.ChoiceField(
        choices=FORMAS, required=False, widget=forms.Select(attrs={"class": _SELECT})
    )
    material = forms.ChoiceField(
        choices=MATERIALES, required=False, widget=forms.Select(attrs={"class": _SELECT})
    )

    # Valores que se veían al abrir el formulario: permiten saber si Gerencia cambió
    # el campo o si lo enviado es simplemente el dato viejo.
    stock_inicial = forms.IntegerField(required=False, widget=forms.HiddenInput)
    precio_inicial = forms.DecimalField(required=False, widget=forms.HiddenInput)

    # Imágenes de catálogo: se guardan como ProductoImagen
    imagenes_nuevas = VariasImagenesField(
        label="Imágenes del catálogo",
        required=False,
        widget=VariosArchivosInput(
            attrs={"class": _INPUT, "accept": "image/jpeg,image/png,image/webp"}
        ),
    )
    # Id de una imagen ya cargada, o "nueva:<posición>" para una de las que se suben
    principal = forms.CharField(label="Imagen principal", required=False)
    quitar = forms.MultipleChoiceField(label="Quitar imágenes", required=False)

    class Meta:
        model = Producto
        fields = [
            "nombre",
            "marca",
            "descripcion",
            "precio",
            "stock_actual",
            "stock_minimo",
            "material",
            "forma",
            "imagen_vto_subida",
            "activo",
        ]
        field_classes = {"imagen_vto_subida": ImagenVtoField}
        widgets = {
            "nombre": forms.TextInput(attrs={"class": _INPUT}),
            "marca": forms.TextInput(
                attrs={"class": _INPUT, "list": "marcas-existentes", "autocomplete": "off"}
            ),
            "descripcion": forms.Textarea(attrs={"class": _INPUT, "rows": 3}),
            "precio": forms.NumberInput(attrs={"class": _INPUT, "step": "0.01"}),
            "stock_actual": forms.NumberInput(attrs={"class": _INPUT, "min": "0"}),
            "stock_minimo": forms.NumberInput(attrs={"class": _INPUT, "min": "0"}),
            "imagen_vto_subida": forms.FileInput(
                attrs={"class": _INPUT, "accept": "image/png"}
            ),
            "activo": forms.CheckboxInput(attrs={"class": _CHECK}),
        }
        error_messages = {
            campo: {"min_value": "El stock no puede ser negativo."}
            for campo in ("stock_actual", "stock_minimo")
        }
        labels = {
            "nombre": "Nombre del producto",
            "stock_actual": "Stock actual",
            "stock_minimo": "Stock mínimo",
            "activo": "Visible en el catálogo",
            "imagen_vto_subida": "Imagen para la prueba virtual (VTO)",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["stock_inicial"].initial = self.instance.stock_actual
            self.fields["precio_inicial"].initial = self.instance.precio
        self.imagenes_actuales = (
            list(self.instance.imagenes.all()) if self.instance.pk else []
        )
        self.fields["quitar"].choices = [(str(i.pk), i.pk) for i in self.imagenes_actuales]
        self.marcas_existentes = list(
            Producto.objects.order_by("marca").values_list("marca", flat=True).distinct()
        )

    def clean(self):
        datos = super().clean()
        self._respetar_cambios_ajenos(
            datos, "stock_actual", "stock_inicial",
            "El stock cambió mientras editabas: ahora hay {}.",
        )
        self._respetar_cambios_ajenos(
            datos, "precio", "precio_inicial",
            "El precio cambió mientras editabas: ahora es ${}.",
        )
        return datos

    def _respetar_cambios_ajenos(self, datos, campo, campo_inicial, aviso):
        """
        Evita que una edición pise lo que cambió por otro lado (una venta, una
        actualización masiva) mientras el formulario estaba abierto.
        """
        visto = datos.get(campo_inicial)
        nuevo = datos.get(campo)
        if not self.instance.pk or visto is None or nuevo is None:
            return
        actual = getattr(self.instance, campo)  # leído de la base, con la fila bloqueada
        if nuevo == visto:
            datos[campo] = actual  # no se tocó: se conserva el de la base
        elif actual != visto:
            # Se quiso cambiar partiendo de un valor que ya no es cierto.
            self.data = self.data.copy()
            self.data[campo] = self.data[campo_inicial] = str(actual)
            self.add_error(campo, aviso.format(actual) + " Revisá el valor y volvé a guardar.")

    def clean_precio(self):
        precio = self.cleaned_data["precio"]
        if precio <= 0:
            raise ValidationError("El precio debe ser mayor que cero.")
        return precio

    def clean_marca(self):
        marca = self.cleaned_data["marca"].strip()
        clave = normalizar_marca(marca)
        otras = (
            Producto.objects.exclude(pk=self.instance.pk)
            .values_list("marca", flat=True)
            .distinct()
        )
        for existente in otras:
            if existente != marca and normalizar_marca(existente) == clave:
                raise ValidationError(
                    f"Ya existe la marca «{existente}» — revisá que no sea la misma marca "
                    f"escrita distinto (mayúsculas, espacios o guiones)."
                )
        return marca

    def _validar_imagen_generica(self, archivo):
        ext = archivo.name.rsplit(".", 1)[-1].lower() if "." in archivo.name else ""
        if ext not in _EXTS_IMAGEN or archivo.content_type not in _TIPOS_IMAGEN:
            raise ValidationError("La imagen debe ser JPG, PNG o WebP.")
        if archivo.size > _MAX_IMAGEN_BYTES:
            raise ValidationError("La imagen no puede superar los 5 MB.")

    def clean_imagenes_nuevas(self):
        archivos = self.cleaned_data.get("imagenes_nuevas") or []
        for archivo in archivos:
            try:
                self._validar_imagen_generica(archivo)
            except ValidationError as error:
                raise ValidationError(f"{archivo.name}: {error.messages[0]}") from error
        return archivos

    def miniaturas(self) -> list[dict]:
        """Imágenes ya cargadas, con las marcas tal como las dejó quien edita."""
        quitar = self["quitar"].value() or []
        elegida = self["principal"].value()
        if elegida not in [str(i.pk) for i in self.imagenes_actuales]:
            elegida = next((str(i.pk) for i in self.imagenes_actuales if i.es_principal), None)
        return [
            {"imagen": i, "principal": str(i.pk) == elegida, "quitar": str(i.pk) in quitar}
            for i in sorted(self.imagenes_actuales, key=lambda i: not i.es_principal)
        ]

    def clean_imagen_vto_subida(self):
        archivo = self.cleaned_data.get("imagen_vto_subida")
        if not archivo or not hasattr(archivo, "content_type"):
            return archivo
        if archivo.content_type != "image/png":
            raise ValidationError("La imagen para la prueba virtual debe ser un PNG.")
        if archivo.size > _MAX_IMAGEN_BYTES:
            raise ValidationError("La imagen no puede superar los 5 MB.")
        try:
            archivo.seek(0)
            with Image.open(archivo) as img:
                img.verify()
            archivo.seek(0)
            with Image.open(archivo) as img:
                tiene_alfa = img.mode in ("RGBA", "LA") or "transparency" in img.info
        except (UnidentifiedImageError, OSError) as exc:
            raise ValidationError("No se pudo leer el archivo como imagen PNG.") from exc
        finally:
            archivo.seek(0)
        if not tiene_alfa:
            raise ValidationError(
                "La imagen para la prueba virtual necesita fondo transparente "
                "(canal alfa) — exportá el PNG sin color de fondo."
            )
        return archivo

    def save(self, commit=True):
        producto = super().save(commit=False)
        if not producto.categoria_id:
            # Única categoría que vende la óptica — no se pide en el formulario.
            from .models import Categoria

            producto.categoria, _ = Categoria.objects.get_or_create(
                nombre="Armazones", defaults={"descripcion": "Armazones ópticos y de sol"}
            )
        if commit:
            producto.save()
            self._guardar_imagenes(producto)
        return producto

    def _guardar_imagenes(self, producto):
        """Agrega las imágenes subidas, aplica la principal elegida y quita las marcadas."""
        orden = max((i.orden for i in self.imagenes_actuales), default=-1) + 1
        nuevas = [
            ProductoImagen.objects.create(producto=producto, archivo=archivo, orden=orden + n)
            for n, archivo in enumerate(self.cleaned_data["imagenes_nuevas"])
        ]
        quitar = self.cleaned_data["quitar"]
        candidatas = {f"nueva:{n}": imagen for n, imagen in enumerate(nuevas)}
        candidatas.update(
            {str(i.pk): i for i in self.imagenes_actuales if str(i.pk) not in quitar}
        )
        elegida = candidatas.get(self.cleaned_data["principal"])
        if elegida:
            elegida.hacer_principal()
        for imagen in self.imagenes_actuales:
            if str(imagen.pk) in quitar:
                imagen.delete()
