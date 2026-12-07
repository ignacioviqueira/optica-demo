# INSTRUCTIVO — Puesta en marcha del demo

> **Para el evaluador / tribunal:** cómo levantar el sistema desde cero.
> El recorrido paso a paso está en [docs/GUION_DEMO.md](docs/GUION_DEMO.md).

## Prerrequisitos

| Herramienta | Versión mínima |
|---|---|
| Docker Desktop | 24+ |
| Docker Compose (plugin) | v2.20+ |
| Navegador web | Chrome o Edge |

## Levantar el stack

```bash
git clone <repo-url> optica-demo
cd optica-demo
cp .env.example .env          # los valores por defecto alcanzan para el demo
docker compose up --build     # la primera vez necesita internet
```

En Windows, ejecutá `--build` desde una ruta con la unidad en mayúscula (`C:\...`).

Cuando aparece `[entrypoint] Iniciando servidor...` el sistema está listo. Las
migraciones, los datos de demo y los flujos de n8n se cargan solos.

| Servicio | URL |
|---|---|
| Aplicación | http://localhost:8000 |
| MailHog (correos simulados) | http://localhost:8025 |
| n8n | http://localhost:5678 |
| Admin de Django (solo Gerencia) | http://localhost:8000/admin |

## Credenciales de demo

| Rol | Email | Contraseña |
|---|---|---|
| Gerencia | `gerencia@optica.demo` | `Gerencia@123` |
| Ventas | `ventas@optica.demo` | `Ventas@123` |
| Cliente | `cliente@optica.demo` | `Cliente@123` |

## Apagar, volver a levantar y reiniciar

```bash
docker compose stop           # apaga y conserva todos los datos
docker compose up             # vuelve a levantar (sin internet, sin --build)
docker compose down -v        # BORRA los datos: al levantar vuelve la demo original
```

## Tests

```bash
docker compose run --rm web python manage.py test
```

## Limitaciones conocidas del prototipo

| Limitación | Detalle |
|---|---|
| **Pago simulado** | No hay pasarela de pago real; la seña se registra a mano. |
| **Email simulado** | Los correos quedan en MailHog; no sale ninguno a internet. |
| **VTO 2D** | Superposición sobre una foto subida; no hay 3D ni seguimiento en tiempo real. |
| **HTTPS** | El demo corre en HTTP local; en producción se requeriría HTTPS. |
| **Servidor de desarrollo** | Corre con `runserver` y `DEBUG=True`; no está preparado para producción. |
| **Carga** | La concurrencia de stock está testeada; no se hicieron pruebas de carga. |
