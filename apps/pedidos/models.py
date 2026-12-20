"""
Modelos del ciclo de vida de los pedidos (HU-03, HU-08, HU-09, HU-10, HU-11).

Flujo de estados de un pedido:
    PENDIENTE_VALIDACION → EN_PROCESO → LISTO_RETIRAR → ENTREGADO
                        ↘ RECHAZADO (con motivo y reposición de stock)

El tipo de lente determina si se requiere seña y receta; la fabricación
de cristales con prescripción implica un anticipo del 40 % para cubrir
el costo de los lentes antes de la entrega.
"""

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.db import models
from django.utils import timezone

from apps.inventario.models import Producto

# Porcentaje de seña: cambiar solo este valor
_SENA_PORCENTAJE = Decimal("0.40")


def sena_porcentaje() -> int:
    """Porcentaje de seña para mostrar en pantalla (0.40 → 40)."""
    return int((_SENA_PORCENTAJE * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


class Receta(models.Model):
    """
    Prescripción óptica digitalizada al momento del checkout (HU-03).

    Almacena los valores de corrección visual del cliente para que el
    técnico óptico pueda fabricar los lentes sin necesitar la receta
    física en papel.  El OI es opcional para soportar casos de
    prescripción monocular y recetas antiguas que solo registran OD.
    """

    # Vacío en las recetas anonimizadas al vencer la retención (retencion.py)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="recetas",
    )
    # Ojo Derecho (OD): esfera en dioptrías (+/-), cilindro (siempre ≤ 0), eje en grados (0–180)
    esfera_od = models.DecimalField(max_digits=5, decimal_places=2)
    cilindro_od = models.DecimalField(max_digits=5, decimal_places=2)
    eje_od = models.PositiveSmallIntegerField()
    # Ojo Izquierdo (OI) — nullable: puede faltar en prescripciones monoculares o recetas antiguas
    esfera_oi = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    cilindro_oi = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    eje_oi = models.PositiveSmallIntegerField(null=True, blank=True)
    # DNP (distancia naso-pupilar total en mm): determina el centrado de los lentes
    dnp = models.DecimalField(max_digits=5, decimal_places=2)
    fecha_emision = models.DateField()

    class Meta:
        verbose_name = "Receta"
        verbose_name_plural = "Recetas"
        ordering = ["-fecha_emision"]

    def __str__(self):
        return f"Receta #{self.pk} — {self.usuario or 'anonimizada'} ({self.fecha_emision})"

    @property
    def tiene_oi(self) -> bool:
        """True si los tres campos del Ojo Izquierdo están cargados."""
        return (
            self.esfera_oi is not None and self.cilindro_oi is not None and self.eje_oi is not None
        )


class Pedido(models.Model):
    """
    Transacción comercial que agrupa uno o más armazones/cristales (HU-08, HU-09, HU-10).

    La máquina de estados es lineal:
        PENDIENTE → EN_PROCESO → LISTO_RETIRAR → ENTREGADO
    con rama de falla:
        PENDIENTE → RECHAZADO (Ventas lo rechaza con motivo; se repone el stock)

    Los pedidos CON_RECETA generan una seña del 40 % antes de fabricar porque
    el costo de los cristales es irrecuperable si el cliente no retira.
    """

    class Estado(models.TextChoices):
        """Estados del ciclo de vida. El orden coincide con el flujo operativo."""

        PENDIENTE_VALIDACION = "pendiente_validacion", "Confirmado - Pendiente de Validación"
        EN_PROCESO = "en_proceso", "En Proceso de Armado"
        LISTO_RETIRAR = "listo_retirar", "Listo para Retirar"
        ENTREGADO = "entregado", "Entregado"
        RECHAZADO = "rechazado", "Rechazado"

    class Canal(models.TextChoices):
        """Por dónde entró el pedido: la web o una venta cargada en el local."""

        WEB = "web", "Web"
        LOCAL = "local", "Local"

    class TipoLente(models.TextChoices):
        """
        Tipo de lente de cada armazón (se guarda en DetallePedido).
        Si algún renglón es CON_RECETA, el pedido pide receta y seña; los demás
        son ventas de armazón sin graduación.
        """

        CON_RECETA = "con_receta", "Con receta"
        FILTRO_AZUL = "filtro_azul", "Filtro de luz azul"
        # Ya no se ofrece (llevaba graduación sin receta, Ley 17.132): queda
        # solo para mostrar pedidos anteriores
        DESCANSO = "descanso", "Lentes de descanso"
        RECAMBIO = "recambio", "Recambio de armazón"
        NEUTRO = "neutro", "Lente neutro (sin aumento)"

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="pedidos",
    )
    fecha = models.DateTimeField(default=timezone.now)
    canal = models.CharField(max_length=10, choices=Canal.choices, default=Canal.WEB)
    total = models.DecimalField(max_digits=12, decimal_places=2)
    estado = models.CharField(
        max_length=25,
        choices=Estado.choices,
        default=Estado.PENDIENTE_VALIDACION,
    )
    receta = models.ForeignKey(
        Receta,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="pedidos",
    )
    # Foto o PDF de receta en papel: alternativa cuando el cliente no tiene los datos numéricos
    receta_imagen = models.FileField(
        upload_to="recetas/",
        null=True,
        blank=True,
        verbose_name="Imagen de receta",
        validators=[FileExtensionValidator(["jpg", "jpeg", "png", "pdf"])],
    )
    # Seña: anticipo del 40 % cobrado en efectivo antes de enviar a laboratorio
    sena_pagada = models.BooleanField(default=False)
    sena_pagada_en = models.DateTimeField(null=True, blank=True)
    motivo_rechazo = models.TextField(blank=True)
    # Consentimiento del cliente para procesar su receta (dato de salud sensible).
    # Obligatorio en el checkout si algún armazón es CON_RECETA (HU-03).
    consentimiento_receta_en = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Consentimiento de receta otorgado el",
    )
    # Momento en que el pedido llegó a un estado final (ENTREGADO/RECHAZADO).
    # Es la referencia para la política de retención de recetas (purgar_recetas):
    # se cuenta "desde la entrega", no desde la fecha de creación del pedido.
    finalizado_en = models.DateTimeField(null=True, blank=True)
    # Lo marca la purga: distingue una receta anonimizada de una que nunca se adjuntó
    receta_anonimizada_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Pedido"
        verbose_name_plural = "Pedidos"
        ordering = ["-fecha"]

    def __str__(self):
        return f"Pedido #{self.pk} — {self.usuario} [{self.get_estado_display()}]"

    @staticmethod
    def limite_demora():
        """Los pedidos pendientes creados antes de este momento están demorados (HU-10)."""
        return timezone.now() - timedelta(hours=settings.PEDIDO_DEMORADO_HORAS)

    @property
    def demorado(self) -> bool:
        return self.estado == self.Estado.PENDIENTE_VALIDACION and self.fecha < self.limite_demora()

    @property
    def tipos_lente(self) -> list[str]:
        """Tipos de lente distintos del pedido, en el orden de sus renglones."""
        return list(dict.fromkeys(d.tipo_lente for d in self.detalles.all() if d.tipo_lente))

    @property
    def requiere_receta(self) -> bool:
        return self.TipoLente.CON_RECETA in self.tipos_lente

    @property
    def receta_pendiente(self) -> bool:
        """
        Lleva receta y todavía no tiene la graduación cargada (el cliente la trae en
        papel y la carga Ventas). No aplica a pedidos cerrados ni a recetas ya
        anonimizadas por la retención.
        """
        return (
            self.requiere_receta
            and self.receta_id is None
            and self.receta_anonimizada_en is None
            and self.estado not in (self.Estado.ENTREGADO, self.Estado.RECHAZADO)
        )

    @property
    def receta_en_papel(self) -> bool:
        """Receta pendiente sin imagen adjunta: la trae al local."""
        return self.receta_pendiente and not self.receta_imagen

    @property
    def tipo_lente_resumen(self) -> str:
        """Para listados con una sola celda: el tipo, o "Varios" si hay más de uno."""
        tipos = self.tipos_lente
        if len(tipos) > 1:
            return "Varios"
        return self.TipoLente(tipos[0]).label if tipos else ""

    @property
    def detalle_lentes(self) -> str:
        """Tipo de lente renglón por renglón en una línea de texto (CSV y correos)."""
        return "; ".join(
            f"{d.producto.nombre}: {d.get_tipo_lente_display()}"
            for d in self.detalles.all()
            if d.tipo_lente
        )

    @property
    def datos_receta_faltantes(self) -> list[str]:
        """Datos obligatorios para fabricar que faltan (HU-11). Vacío si no lleva receta."""
        if not self.requiere_receta:
            return []
        campos = [
            ("esfera_od", "esfera OD"), ("cilindro_od", "cilindro OD"), ("eje_od", "eje OD"),
            ("esfera_oi", "esfera OI"), ("cilindro_oi", "cilindro OI"), ("eje_oi", "eje OI"),
            ("dnp", "DNP"),
        ]
        return [
            nombre for campo, nombre in campos
            if self.receta is None or getattr(self.receta, campo) is None
        ]

    @property
    def notas_sin_receta(self) -> list[str]:
        """
        Aclaraciones de los armazones sin receta: detalle, comprobante y orden de
        trabajo. Con más de un tipo en el pedido, cada una nombra su armazón.
        """
        notas = [(d.producto.nombre, d.nota_sin_receta) for d in self.detalles.all()]
        if len(self.tipos_lente) > 1:
            return [f"{nombre}: {nota}" for nombre, nota in notas if nota]
        return list(dict.fromkeys(nota for _, nota in notas if nota))

    @property
    def requiere_sena(self) -> bool:
        """Con al menos un armazón con receta hay seña; si no, se paga al retirar."""
        return self.requiere_receta

    @property
    def sena_porcentaje(self) -> int:
        return sena_porcentaje()

    @property
    def sena_monto(self) -> Decimal:
        """
        Seña sobre el total del pedido (todos los armazones), redondeada al peso entero
        (política comercial de la óptica).
        """
        if not self.requiere_sena:
            return Decimal("0")
        return (self.total * _SENA_PORCENTAJE).quantize(Decimal("1"), rounding=ROUND_HALF_UP)

    @property
    def saldo(self) -> Decimal:
        """Monto restante a cobrar al momento de la entrega (total − seña)."""
        return self.total - self.sena_monto

    @property
    def saldo_a_abonar(self) -> Decimal:
        """Lo que el cliente todavía debe: descuenta la seña solo si ya la pagó."""
        return self.saldo if self.sena_pagada else self.total


class DetallePedido(models.Model):
    """
    Línea de un pedido: armazón, cantidad y precio congelado al momento de la venta.

    El precio_unitario se copia del catálogo al crear el pedido para que cambios
    futuros en el precio del producto no alteren el total histórico.
    Se usa PROTECT en el FK de producto para evitar borrar un producto que tiene
    historial de ventas; en cambio se da de baja lógica (activo=False).
    """

    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name="detalles")
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="detalles")
    cantidad = models.PositiveIntegerField()
    precio_unitario = models.DecimalField(max_digits=10, decimal_places=2)
    tipo_lente = models.CharField(
        max_length=20,
        choices=Pedido.TipoLente.choices,
        blank=True,
        default="",
    )

    class Meta:
        verbose_name = "Detalle de Pedido"
        verbose_name_plural = "Detalles de Pedido"
        ordering = ["pk"]

    def __str__(self):
        return f"{self.cantidad}× {self.producto} @ ${self.precio_unitario}"

    @property
    def nota_sin_receta(self) -> str:
        """Aclaración de un armazón sin receta; vacía si lleva receta o no tiene tipo."""
        if self.tipo_lente in ("", Pedido.TipoLente.CON_RECETA):
            return ""
        if self.tipo_lente == Pedido.TipoLente.RECAMBIO:
            criterio = "se colocan los cristales actuales del cliente, sin nueva graduación"
        else:
            criterio = "no requiere receta de graduación"
        return f"{self.get_tipo_lente_display()} — {criterio}."

    @property
    def subtotal(self) -> Decimal:
        return self.cantidad * self.precio_unitario
