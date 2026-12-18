import sys
from pathlib import Path

from decouple import config

BASE_DIR = Path(__file__).resolve().parent.parent.parent

SECRET_KEY = config("DJANGO_SECRET_KEY")
DEBUG = config("DJANGO_DEBUG", default=False, cast=bool)

ALLOWED_HOSTS = []

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # terceros
    "rest_framework",
    # apps del dominio
    "apps.cuentas",
    "apps.inventario",
    "apps.catalogo",
    "apps.vto",
    "apps.pedidos",
    "apps.dashboard",
    "apps.integracion",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Páginas de error amigables (actúa en DEBUG=True; en producción usa handler404/403/500)
    "optica.middleware.FriendlyErrorPagesMiddleware",
]

ROOT_URLCONF = "optica.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "optica.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": config("POSTGRES_DB"),
        "USER": config("POSTGRES_USER"),
        "PASSWORD": config("POSTGRES_PASSWORD"),
        "HOST": config("POSTGRES_HOST", default="db"),
        "PORT": config("POSTGRES_PORT", default="5432"),
    }
}

AUTH_USER_MODEL = "cuentas.CustomUser"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 8},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "apps.cuentas.validators.StrongPasswordValidator"},
]

# Auth URLs
LOGIN_URL = "/cuentas/login/"
LOGIN_REDIRECT_URL = "/catalogo/"
LOGOUT_REDIRECT_URL = "/cuentas/login/"

LANGUAGE_CODE = "es-ar"
TIME_ZONE = "America/Argentina/Cordoba"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_STORAGE = "whitenoise.storage.CompressedManifestStaticFilesStorage"

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# Retención de recetas oftalmológicas (dato de salud sensible, HU-03): cantidad de
# meses que se conservan desde que el pedido queda ENTREGADO o RECHAZADO. Lo aplica
# el comando `purgar_recetas`. Ver también el texto de consentimiento del checkout.
RECETAS_RETENCION_MESES = config("RECETAS_RETENCION_MESES", default=12, cast=int)

# Datos del local, que se muestran en el comprobante del pedido (valores de ejemplo).
OPTICA_DIRECCION = config("OPTICA_DIRECCION", default="Av. Corrientes 1234, CABA")
OPTICA_HORARIO = config(
    "OPTICA_HORARIO", default="Lunes a viernes de 9 a 19 h · Sábados de 9 a 13 h"
)

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Token compartido con n8n para los endpoints internos (/api/interno/). Vacío →
# los endpoints rechazan todo.
TOKEN_INTERNO = config("TOKEN_INTERNO", default="")

# HU-10: horas tras las cuales un pedido sin validar se marca como demorado.
PEDIDO_DEMORADO_HORAS = config("PEDIDO_DEMORADO_HORAS", default=12, cast=int)

# URL base de los webhooks de n8n (vacío → webhooks deshabilitados, tests pasan sin red)
N8N_WEBHOOK_BASE = config("N8N_WEBHOOK_BASE", default="")
# docker-compose define la variable para `web`: al correr tests se anula para que
# no disparen correos reales hacia MailHog.
if sys.argv[1:2] == ["test"]:
    N8N_WEBHOOK_BASE = ""

# Email — sobrescribible por variable de entorno.
# Default: consola (para tests y desarrollo fuera de Docker).
EMAIL_BACKEND = config(
    "EMAIL_BACKEND",
    default="django.core.mail.backends.console.EmailBackend",
)
EMAIL_HOST = config("EMAIL_HOST", default="localhost")
EMAIL_PORT = config("EMAIL_PORT", default=25, cast=int)
EMAIL_HOST_USER = config("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = config("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = config("EMAIL_USE_TLS", default=False, cast=bool)
EMAIL_USE_SSL = config("EMAIL_USE_SSL", default=False, cast=bool)
DEFAULT_FROM_EMAIL = config("DEFAULT_FROM_EMAIL", default="noreply@optica-demo.local")

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
}
