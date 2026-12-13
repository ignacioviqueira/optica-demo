# Capa de integración — n8n

Este documento describe cómo funciona la integración entre Django y n8n en el
demo y qué flujos de trabajo se pueden demostrar.

## Arquitectura

```
Django (web:8000)
    │
    │  POST /webhook/pedido-validado  {pedido_id, usuario_email, total, estado, lentes}
    │  POST /webhook/stock-critico    {producto_id, nombre, stock_actual, …}
    ▼
n8n (n8n:5678)  ←→  interfaz en http://localhost:5678
    │
    └─ flujos de demostración: correo simulado vía SMTP → MailHog
```

Django llama a n8n de forma **fire-and-forget con timeout de 3 segundos**.
Si n8n no responde o no está levantado, se registra un warning y el flujo
principal de Django continúa sin errores.

## Cuándo se disparan los webhooks

| Evento | Webhook | Vista de Django |
|---|---|---|
| Ventas/Gerencia valida un pedido | `pedido-validado` | `ValidarPedidoView` |
| Stock de un producto cae al mínimo tras un checkout | `stock-critico` | `checkout` |

## Levantar el stack completo

```bash
docker compose up --build
```

- Django: http://localhost:8000  
- n8n: http://localhost:5678 (sin autenticación en modo demo)

## Flujos: se cargan solos

No hay que importar nada a mano. Al arrancar el contenedor `n8n`,
`n8n/docker-entrypoint.sh` importa las credenciales SMTP y los flujos de
`n8n/workflows/` y los publica (activa). En http://localhost:5678 se ven en la
lista de Workflows, y cada disparo queda registrado en **Executions**.

Para probar un webhook manualmente:

```bash
curl -X POST http://localhost:5678/webhook/pedido-validado \
  -H "Content-Type: application/json" \
  -d '{"pedido_id": 1, "usuario_email": "test@demo.com", "total": "25.000", "estado": "En Proceso de Armado", "usuario_nombre": "Test User", "lentes": "Aviator: Con receta"}'
```

## Flujos disponibles

| Flujo | Trigger | Qué hace |
|---|---|---|
| `pedido-validado` | `POST /webhook/pedido-validado` | Envía al cliente el correo "Tu pedido #N está en proceso" |
| `stock-critico` | `POST /webhook/stock-critico` | Envía a gerencia el correo de alerta de stock crítico |

Los correos son simulados: salen por SMTP interno hacia **MailHog**
(http://localhost:8025), nunca a internet.

## Configuración Django

El setting `N8N_WEBHOOK_BASE` controla la URL base. Se inyecta desde
`docker-compose.yml`:

```yaml
environment:
  N8N_WEBHOOK_BASE: "http://n8n:5678/webhook"
```

Si la variable está vacía (por ejemplo en tests o desarrollo local sin Docker),
los webhooks se omiten silenciosamente.

## Extensión para producción

Para convertir estos flujos de demo en producción bastaría:

1. Apuntar el nodo de email a un SMTP real (hoy apunta a MailHog).
2. Activar autenticación en n8n (`N8N_BASIC_AUTH_ACTIVE=true`).
3. Configurar `N8N_WEBHOOK_BASE` con la URL pública de n8n.
4. Agregar la cabecera `X-Webhook-Secret` en Django y verificarla en n8n.
