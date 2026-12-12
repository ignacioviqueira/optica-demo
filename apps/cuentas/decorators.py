from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect, render

from .views import redirigir_por_rol


def login_requerido(view_func):
    """Redirige al login si el usuario no está autenticado."""

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect(f"{settings.LOGIN_URL}?next={request.path}")
        return view_func(request, *args, **kwargs)

    return wrapper


def rol_requerido(*roles):
    """
    Restringe el acceso a usuarios con alguno de los roles indicados.
    - No autenticado → redirige al login.
    - Autenticado sin rol → 403.
    """

    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect(f"{settings.LOGIN_URL}?next={request.path}")
            if request.user.rol not in roles:
                return render(request, "403.html", status=403)
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def panel_gerencial(view_func):
    """
    Acceso al panel analítico (HU-12, criterio 4).
    - No autenticado → redirige al login.
    - Autenticado sin rol Gerencia → redirige a su vista de inicio con un aviso.
    El resto de las vistas restringidas usa `rol_requerido` (403).
    """

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect(f"{settings.LOGIN_URL}?next={request.path}")
        if request.user.rol != "gerencia":
            messages.error(request, "No tenés permisos para acceder al panel gerencial.")
            return redirigir_por_rol(request.user)
        return view_func(request, *args, **kwargs)

    return wrapper
