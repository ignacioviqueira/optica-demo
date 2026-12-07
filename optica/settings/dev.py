from .base import *  # noqa: F401, F403

DEBUG = True
ALLOWED_HOSTS = ["*"]

STATICFILES_STORAGE = "django.contrib.staticfiles.storage.StaticFilesStorage"
# Email: configurado en base.py vía variables de entorno.
# Sin env vars → consola (default); con EMAIL_BACKEND=smtp → MailHog.
