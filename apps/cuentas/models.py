"""
Modelo de usuario con autenticación basada en email y control de acceso por rol (HU-01).

Se extiende AbstractUser en lugar de usar el User de Django directamente para poder:
  - Usar el email como USERNAME_FIELD (identificador único en lugar de username).
  - Agregar el campo rol que determina los permisos y la redirección post-login.
  - Implementar el bloqueo temporal de cuenta tras intentos fallidos.
"""

from django.contrib.auth.models import AbstractUser
from django.db import models


class CustomUser(AbstractUser):
    """
    Usuario del sistema con tres roles excluyentes (HU-01):
      - cliente:  navega el catálogo, usa el VTO, hace pedidos y ve su historial.
      - ventas:   audita pedidos, valida/rechaza, registra señas y entregas.
      - gerencia: acceso completo: inventario, usuarios, dashboard y todas las acciones de ventas.

    El campo `username` existe por herencia de AbstractUser (requerido por Django);
    el identificador real es `email` (USERNAME_FIELD).
    """

    class Rol(models.TextChoices):
        CLIENTE = "cliente", "Cliente"
        VENTAS = "ventas", "Ventas"
        GERENCIA = "gerencia", "Gerencia"

    email = models.EmailField(unique=True)
    rol = models.CharField(max_length=10, choices=Rol.choices, default=Rol.CLIENTE)
    # Opcional: se carga al dar de alta a un cliente en el local
    telefono = models.CharField(max_length=30, blank=True)

    # Bloqueo temporal tras intentos fallidos (HU-01): ver cuentas/views.py para la lógica
    failed_login_attempts = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["username"]

    class Meta:
        verbose_name = "Usuario"
        verbose_name_plural = "Usuarios"

    def __str__(self):
        return self.email

    @property
    def is_locked(self) -> bool:
        """True si la cuenta está bajo bloqueo temporal vigente."""
        from django.utils import timezone

        return self.locked_until is not None and self.locked_until > timezone.now()
