"""
Vistas de autenticación y registro (HU-01).

Implementa:
- Login con email + contraseña y bloqueo temporal tras MAX_INTENTOS fallidos.
- Redirección post-login según rol (gerencia → dashboard, ventas → operativo, cliente → catálogo).
- Registro de clientes con validación de contraseña segura.
"""

from datetime import timedelta
from math import ceil

from django.contrib.auth import authenticate, get_user_model, login
from django.contrib.auth.views import LogoutView as DjangoLogoutView
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from .forms import LoginForm, RegisterForm

User = get_user_model()

# Política de seguridad (HU-01): 5 intentos fallidos → bloqueo de 15 minutos
MAX_INTENTOS = 5
BLOQUEO_MINUTOS = 15


# ── Helpers ───────────────────────────────────────────────────────────────────


def redirigir_por_rol(user):
    if user.rol == User.Rol.GERENCIA:
        return redirect("dashboard:index")
    if user.rol == User.Rol.VENTAS:
        return redirect("pedidos:operativo")
    return redirect("catalogo:index")


# ── Login ─────────────────────────────────────────────────────────────────────


def login_view(request):
    """
    POST /cuentas/login/  — autentica por email (HU-01).

    El flujo implementa la política de seguridad:
    1. Si la cuenta está bloqueada, muestra el tiempo restante y corta.
    2. Si el bloqueo expiró, limpia el contador antes de intentar autenticar.
    3. Contraseña correcta → resetea contador, hace login, redirige por rol.
    4. Contraseña incorrecta → incrementa contador; al llegar a MAX_INTENTOS aplica el bloqueo.
    """
    if request.user.is_authenticated:
        return redirigir_por_rol(request.user)

    form = LoginForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"].lower()
        password = form.cleaned_data["password"]

        try:
            user = User.objects.get(email=email)
        except User.DoesNotExist:
            form.add_error(None, "Correo o contraseña incorrectos.")
            return render(request, "cuentas/login.html", {"form": form})

        # Bloqueo vigente
        if user.is_locked:
            mins = ceil((user.locked_until - timezone.now()).total_seconds() / 60)
            unidad = "minuto" if mins == 1 else "minutos"
            form.add_error(
                None,
                f"Cuenta bloqueada temporalmente. Intentá de nuevo en {mins} {unidad}.",
            )
            return render(request, "cuentas/login.html", {"form": form})

        # Bloqueo expirado: resetear contador
        if user.locked_until and not user.is_locked:
            user.failed_login_attempts = 0
            user.locked_until = None
            user.save(update_fields=["failed_login_attempts", "locked_until"])

        auth_user = authenticate(request, username=email, password=password)

        if auth_user is not None:
            auth_user.failed_login_attempts = 0
            auth_user.locked_until = None
            auth_user.save(update_fields=["failed_login_attempts", "locked_until"])
            login(request, auth_user)
            next_url = request.GET.get("next")
            # Solo rutas de este sitio: un ?next= externo se ignora (open redirect)
            # La barra inicial evita que redirect() lo tome como nombre de vista
            if next_url and next_url.startswith("/") and url_has_allowed_host_and_scheme(
                next_url,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            ):
                return redirect(next_url)
            return redirigir_por_rol(auth_user)

        # Contraseña incorrecta
        user.failed_login_attempts += 1
        if user.failed_login_attempts >= MAX_INTENTOS:
            user.locked_until = timezone.now() + timedelta(minutes=BLOQUEO_MINUTOS)
            form.add_error(
                None,
                f"Demasiados intentos fallidos. Cuenta bloqueada por {BLOQUEO_MINUTOS} minutos.",
            )
        else:
            restantes = MAX_INTENTOS - user.failed_login_attempts
            form.add_error(
                None,
                f"Correo o contraseña incorrectos. "
                f"Intentos restantes antes del bloqueo: {restantes}.",
            )
        user.save(update_fields=["failed_login_attempts", "locked_until"])

    return render(request, "cuentas/login.html", {"form": form})


# ── Registro ──────────────────────────────────────────────────────────────────


def registro_view(request):
    """
    Registro de nuevos clientes (HU-01).
    Delega la validación de contraseña segura (mayúscula, minúscula, número, símbolo)
    a RegisterForm; tras el registro hace login automático y redirige al catálogo.
    """
    if request.user.is_authenticated:
        return redirigir_por_rol(request.user)

    form = RegisterForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        return redirect("catalogo:index")

    return render(request, "cuentas/registro.html", {"form": form})


# ── Logout ────────────────────────────────────────────────────────────────────


class LogoutView(DjangoLogoutView):
    """POST-only logout que redirige al login."""

    next_page = "cuentas:login"
