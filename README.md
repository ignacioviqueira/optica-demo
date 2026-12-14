# Sistema de Gestión Óptica — Demo

Prototipo del **Sistema Web de Gestión Comercial y Prueba Virtual para Ópticas**, desarrollado como
Trabajo Final de Graduación en la Universidad Siglo 21 (Ingeniería en Software) por Ignacio Federico
Viqueira. El sistema digitaliza una óptica minorista de extremo a extremo: los clientes navegan el
catálogo, prueban armazones virtualmente con su propia cámara (VTO con OpenCV.js), generan pedidos y
hacen el seguimiento del estado; el personal de ventas valida recetas y avanza el pedido por una
máquina de estados; gerencia opera el inventario y consulta un dashboard analítico con KPIs, gráficos
de ventas y métricas de conversión del VTO. Toda la orquestación de notificaciones se canaliza vía
n8n, y los correos de demo son capturados por MailHog en lugar de salir a Internet.

> Ver [INSTRUCTIVO.md](INSTRUCTIVO.md) para el recorrido detallado del demo y las instrucciones para
> el evaluador, o [docs/GUION_DEMO.md](docs/GUION_DEMO.md) para el guion cronometrado de la demo en
> vivo (login, VTO, pedido con receta, validación, PDF, entrega).

---

## Índice

1. [Stack](#stack)
2. [Levantar el proyecto](#levantar-el-proyecto)
3. [URLs y credenciales](#urls-y-credenciales)
4. [Arquitectura](#arquitectura)
5. [Apps Django y Historias de Usuario](#apps-django-y-historias-de-usuario)
6. [Datos sembrados](#datos-sembrados)
7. [Guion de demo en vivo](#guion-de-demo-en-vivo)
8. [Privacidad y retención de recetas](#privacidad-y-retención-de-recetas)
9. [Tests](#tests)

---

## Stack

| Capa | Tecnología |
|---|---|
| **Backend / Negocio** | Django 5 · Python 3.12 |
| **Base de datos** | PostgreSQL 16 |
| **Frontend** | HTML · CSS · Bootstrap 5 · JS vanilla |
| **Prueba Virtual (VTO)** | OpenCV.js (WASM) + clasificadores Haar |
| **Visualización** | Chart.js 4 |
| **Integración** | n8n (webhooks, flujos automatizados) |
| **Correo (demo)** | MailHog — captura SMTP sin envío real |
| **Orquestación** | Docker Compose |
| **PDF** | ReportLab |

---

## Levantar el proyecto

```bash
# 1. Clonar el repositorio
git clone <repo-url> optica-demo && cd optica-demo

# 2. Copiar variables de entorno (los valores por defecto son suficientes)
cp .env.example .env

# 3. Levantar el stack completo
#    Migraciones, datos de demo y flujos de n8n se cargan solos.
docker compose up --build
```

El sistema está listo cuando aparece `[entrypoint] Iniciando servidor...`
(~2 min la primera vez, por la descarga de imágenes Docker).

> **Windows:** ejecutá `--build` desde una ruta con la unidad en mayúscula (`C:\...`). Con
> `c:\...` (habitual en la terminal de VS Code) Docker Compose puede fallar con
> `additional privileges requested`.

### Apagar, volver a levantar y reiniciar

| Comando | Qué hace |
|---|---|
| `docker compose stop` | Apaga los servicios y **conserva** todos los datos. |
| `docker compose up` | Vuelve a levantar con los datos como estaban. |
| `docker compose down -v` | **Borra** la base, las imágenes subidas y los datos de n8n. El próximo `up` **reinicia los datos de demo**. |

Los datos de demo se siembran solo cuando la base está vacía, así que reiniciar no pisa los
pedidos ni los cambios de inventario.

### Otros comandos útiles

```bash
# Correr la suite de tests
docker compose run --rm web python manage.py test

# Restaurar los datos sembrados sin borrar la base. Ojo: pisa los productos del seed,
# da de baja los creados a mano y recrea los pedidos de los clientes de demo.
docker compose run --rm web python manage.py seed_demo
```

### Levantar sin conexión a internet (demo offline)

Todos los assets de frontend (Bootstrap, Chart.js, OpenCV.js y los clasificadores Haar) están
servidos localmente desde `static/vendor/` y `static/vto/`, no hay llamadas a CDNs externos en
tiempo de ejecución. La tipografía Google Fonts (Inter) se quitó directamente en vez de
vendorizarla — el CSS cae al fallback del sistema (`system-ui, -apple-system, sans-serif`), que no
necesita red y es visualmente casi idéntico. Lo único que requiere red es la **construcción de la
imagen Docker** (`apt-get`, `pip install`).

Para demostrar sin internet:

1. Con conexión, en cualquier momento antes de la demo, construí la imagen una vez:
   ```bash
   docker compose up --build
   ```
   Esto descarga también las imágenes de `postgres`, `n8n` y `mailhog` y las deja cacheadas
   localmente (Docker no las vuelve a descargar mientras no se borren).
2. Para las corridas siguientes —con o sin red— **no uses `--build`**:
   ```bash
   docker compose up
   ```
   Docker reutiliza la imagen ya construida y los contenedores levantan sin tocar la red.

> Si cambiás `requirements.txt` o el `Dockerfile`, vas a necesitar red de nuevo para reconstruir.

Qué se verificó sin internet, y qué no, está al final de
[docs/GUION_DEMO.md](docs/GUION_DEMO.md#qué-se-revisó-cierre-previo-a-la-defensa).

---

## URLs y credenciales

### Servicios

| Servicio | URL | Descripción |
|---|---|---|
| **Aplicación** | http://localhost:8000 | Interfaz principal |
| **Admin Django** | http://localhost:8000/admin | Solo rol Gerencia |
| **n8n** | http://localhost:5678 | Editor visual de flujos |
| **MailHog** | http://localhost:8025 | Bandeja de correos de demo |

### Cuentas de demo

| Rol | Email | Contraseña | Redirige a |
|---|---|---|---|
| **Gerencia** | `gerencia@optica.demo` | `Gerencia@123` | Dashboard gerencial |
| **Ventas** | `ventas@optica.demo` | `Ventas@123` | Panel operativo de pedidos |
| **Cliente** | `cliente@optica.demo` | `Cliente@123` | Catálogo |

> La cuenta de Gerencia tiene `is_staff=True` para acceder al admin de Django.

---

## Arquitectura

El sistema sigue una arquitectura de 4 capas según la tesis:

```
┌─────────────────────────────────────────────────────────────┐
│  1. PRESENTACIÓN  (navegador)                               │
│     HTML/CSS/JS + Bootstrap 5                               │
│     OpenCV.js (WASM) — VTO corre 100 % en el cliente       │
└──────────────────────────┬──────────────────────────────────┘
                           │ HTTP / Django templates
┌──────────────────────────▼──────────────────────────────────┐
│  2. NEGOCIO  (contenedor web — Django 5)                    │
│     API REST + vistas · autenticación + roles               │
│     máquina de estados del pedido · generación de PDF       │
└────────────┬─────────────────────────────┬──────────────────┘
             │ SQL                         │ HTTP webhooks
┌────────────▼──────────┐   ┌─────────────▼──────────────────┐
│  4. DATOS             │   │  3. INTEGRACIÓN  (n8n)          │
│  PostgreSQL 16        │   │  workflows: pedido validado →   │
│  (contenedor db)      │   │  email simulado, stock crítico  │
└───────────────────────┘   │  → alerta                       │
                            │                                 │
                            │  MailHog captura el SMTP        │
                            └─────────────────────────────────┘
```

### Flujo principal de un pedido

```
Cliente                Ventas                Gerencia          n8n / MailHog
   │                     │                     │                    │
   ├─ Catálogo / VTO ──► │                     │                    │
   ├─ Carrito            │                     │                    │
   ├─ Checkout ──────────►                     │                    │
   │  (crea pedido)      │                     │                    │
   │                     ├─ Validar ──────────►│                    │
   │                     │  o Rechazar         │  ◄── webhook ──────┤
   │                     │                     │  (email simulado)  │
   │                     │                     ├─ Listo p/Retirar   │
   │                     │                     │  ◄── webhook ──────┤
   │                     │                     │  (mail al cliente) │
   │                     ├─ Marcar Entregado   │                    │
   │                     │                     │  ◄── webhook ──────┤
   │                     │                     │  (alerta stock)    │
```

### Auto-provisión de n8n

Al arrancar el contenedor `n8n`, el entrypoint importa y activa automáticamente todos los flujos
JSON de `n8n/workflows/`. No hace falta configurar nada manualmente. Los correos se visualizan
en **MailHog** (http://localhost:8025).

| Flujo | Disparador | Qué hace |
|---|---|---|
| Pedido validado | Webhook | Correo al cliente |
| `pedido-listo` | Webhook | Correo al cliente con el saldo a abonar |
| Stock crítico | Webhook | Alerta a Gerencia |
| `purga-recetas` | Programado, todos los días a las 03:00 (hora de Córdoba) | Llama a `POST /api/interno/purgar-recetas/` |

---

## Apps Django y Historias de Usuario

```
optica-demo/
├── apps/
│   ├── cuentas/        # Autenticación y roles
│   ├── inventario/     # Catálogo de productos y stock
│   ├── catalogo/       # Vistas de catálogo público
│   ├── vto/            # Prueba Virtual (VTO) — eventos de prueba
│   ├── pedidos/        # Pedidos, recetas, PDF de orden de trabajo
│   ├── dashboard/      # KPIs gerenciales, gráficos, exportación CSV
│   └── integracion/    # Webhooks hacia n8n y endpoints internos
├── n8n/workflows/      # Flujos n8n (auto-provisionados al levantar)
├── templates/          # Templates HTML por app
├── static/             # CSS, JS, imágenes, modelos OpenCV.js
└── optica/             # Configuración Django (settings, URLs raíz, middleware)
```

### Mapeo apps ↔ Historias de Usuario

| App | Responsabilidad principal | Historias de Usuario |
|---|---|---|
| `cuentas` | Login/registro con email, roles, bloqueo por intentos fallidos | HU-01 |
| `inventario` | CRUD de productos, control de stock mínimo, buscador/filtros/orden/paginación, carga de imágenes por archivo y actualización masiva de precios con selección manual | HU-02 |
| `catalogo` | Grilla de productos con filtros (marca, categoría, precio, forma, material) | HU-04, HU-05 |
| `vto` | Prueba Virtual 2D con OpenCV.js: detección facial Haar, overlay del armazón, calibración IPD, métricas de pruebas virtuales | HU-06, HU-07, HU-13 |
| `pedidos` | Carrito → checkout (tipo de lente por armazón, con o sin receta) → comprobante; máquina de estados; PDF de orden de trabajo | HU-03, HU-08, HU-09, HU-10, HU-11, HU-15 |
| `dashboard` | KPIs de ventas, gráficos Chart.js, alertas de stock crítico, exportación CSV | HU-12, HU-14 |
| `integracion` | Webhooks fire-and-forget a n8n (pedido validado, pedido listo para retirar, stock crítico) y endpoint interno de purga de recetas | — |

### Funcionalidades implementadas

| Funcionalidad | Descripción | HU |
|---|---|---|
| Autenticación | Login/registro con roles, bloqueo tras 5 intentos fallidos (15 min), aviso "Todos los campos son obligatorios" si falta alguno | HU-01 |
| Inventario | Alta/edición de armazones sin rutas a mano (forma y material con opciones fijas, marca con sugerencias y sin duplicados, imágenes del catálogo y del VTO por archivo, guardadas en `media/productos/`), edición que no pisa las ventas ni los precios cambiados mientras el formulario estaba abierto, baja lógica con confirmación, buscador y filtros por marca/forma/material/stock, orden por columna, paginación, y actualización masiva de precios por selección manual (redondeo a la centena más cercana sin ir nunca contra el ajuste, vista previa + confirmación atómica de un solo uso, historial con detalle por armazón) | HU-02 |
| Recetas | Carga de imagen en checkout con consentimiento obligatorio, acceso protegido (dueño/Ventas/Gerencia), visualización en panel operativo y PDF, retención y purga diaria desde n8n | HU-03 |
| Catálogo | Grilla con filtros laterales combinables | HU-04, HU-05 |
| **Prueba Virtual (VTO)** | OpenCV.js: detección facial Haar, overlay del armazón a escala, controles de ajuste manual; solo acepta fotos JPG o PNG, al elegirlas o al arrastrarlas | HU-06, HU-07 |
| Carrito | Gestión en `localStorage`, badge animado, persistencia entre páginas | HU-08 |
| Checkout / Pago simulado | Creación del pedido con precios tomados siempre de la base (si cambiaron respecto del carrito, se avisa y se reconfirma), descuento de stock atómico (dos clientes no pueden comprar la última unidad), comprobante con timeline. Cada armazón lleva su propio tipo de lente; si alguno es "Con receta", se carga una sola receta y la seña es el 40 % del total del pedido | HU-09 |
| Panel operativo | Validar / Rechazar (repone el stock una sola vez) / Marcar Listo / Entregar; recetas adjuntas; registrar seña; alerta de pedidos demorados (pendientes de validación hace más de 12 horas, configurable con `PEDIDO_DEMORADO_HORAS`): aviso, filtro y filas resaltadas | HU-10 |
| PDF orden de trabajo | Generado con ReportLab, incluye medidas de cada armazón, graduación, DNP, un QR que abre el pedido en el panel operativo y renglones de control de taller; un pedido "Con receta" sin esos datos completos no genera la orden y se indica qué falta. Los pedidos sin receta indican el tipo de lente y que no la requiere, y los ya purgados, que la receta se anonimizó | HU-11 |
| Aviso de pedido listo | Al pasar a "Listo para Retirar" se envía un correo al cliente (n8n → MailHog) con el saldo a abonar en el local | HU-11 |
| Dashboard gerencial | KPIs (ventas, ticket promedio, clientes nuevos, tasa de rechazo), 3 gráficos, productos más vendidos, armazones con bajo movimiento, alertas de stock, exportación CSV. Solo Gerencia: Ventas y Cliente vuelven a su pantalla de inicio con un aviso | HU-12, HU-14 |
| Métricas VTO | Tasa de conversión VTO → pedido, ranking de los 10 modelos más probados y comparación de pruebas virtuales contra unidades vendidas por modelo (también en el CSV), por período | HU-13 |
| Historial | Cliente ve sus pedidos; Gerencia ve todos con búsqueda por email | HU-15 |
| Volver a comprar | Desde "Mis pedidos" o el comprobante propio, agrega al carrito los armazones del pedido que sigan activos y con stock (cantidades limitadas al stock, precio actual) y avisa cuáles quedaron afuera | HU-15 |

---

## Datos sembrados

El comando `seed_demo` (que corre automáticamente al levantar) carga:

- **Usuarios**: 1 de Gerencia, 1 de Ventas y unos 185 clientes (el de demo, clientes con compras
  y otros que solo usaron el probador), con fechas de registro repartidas en el último año y
  anteriores a su primer pedido, para que "Clientes nuevos" cambie según el período
- **1 categoría** — Armazones — con **30 productos** de marcas reales (Ray-Ban, Oakley, Gucci,
  Tom Ford, etc.), imágenes de catálogo y PNGs de overlay VTO; 3 en stock crítico para
  disparar alertas HU-14
- **Unos 133 pedidos**: 120 históricos en los últimos 11 meses (máximo 3 por día, sin domingos;
  60 % en los 6 meses más recientes) y el resto recientes, para recorrer la máquina de estados y
  que "Hoy" y "Semana" tengan datos. La mayoría lleva un armazón y algunos dos, con tipos de
  lente combinados (p. ej. con receta + filtro azul). Los motivos de rechazo corresponden al tipo de lente, las
  recetas tienen graduaciones plausibles (ambos ojos parecidos) y la seña es anterior a la entrega
- **Unas 800 pruebas virtuales** en sesiones (un cliente prueba de 2 a 6 modelos el mismo día).
  Parte de los pedidos está precedida por una sesión con el mismo armazón y el resto de las
  sesiones no termina en compra: cada modelo tiene más pruebas que unidades vendidas y la
  conversión queda entre 20 % y 45 % (HU-13)

Las semillas son fijas, pero las fechas son relativas al día en que se cargan: para una
presentación conviene regenerar la base ese mismo día (`docker compose down -v` y volver a
levantar).

Al levantar, el seed corre solo si la base está vacía. El comando es **idempotente**: ejecutarlo más de una vez no duplica registros. Los pedidos con
algún armazón "Con receta" quedan con `consentimiento_receta_en` cargado (misma fecha que el
pedido) para que el seed sea coherente con la regla real del checkout, y los pedidos ya
Entregados/Rechazados quedan con `finalizado_en` seteado — así `purgar_recetas` tiene datos
reales sobre los que actuar en la demo. Además, siempre queda un pedido "Con receta"
**Pendiente de Validación** dedicado (datos OD/OI + imagen + consentimiento, sin seña
pagada) a nombre de `cliente@optica.demo`, para mostrar la validación administrativa sin
depender de crear el pedido en vivo.

---

## Guion de demo en vivo

[docs/GUION_DEMO.md](docs/GUION_DEMO.md) tiene el paso a paso con tiempos (9 minutos) del
recorrido: cliente → catálogo → detalle → prueba virtual → pedido "Con receta" → validación
de Ventas → mail en MailHog → orden de trabajo PDF → entrega → inventario y precios →
dashboard. Incluye qué clickear y decir, las credenciales y un "plan B".

[docs/demo/](docs/demo/) tiene los archivos auxiliares para subir a mano durante el
recorrido:

- 3 fotos de rostro de frente (`foto-rostro-1.jpg`, `-2.jpg`, `-3.jpg`) para el probador
  virtual — licencia y fuente de cada una documentadas en [docs/demo/README.md](docs/demo/README.md),
  y verificadas contra los mismos clasificadores Haar que usa la app
  (`docs/demo/verificar_deteccion.py`).
- Una receta oftalmológica ficticia (`receta-ejemplo.jpg`, marcada "EJEMPLO — SIN VALIDEZ
  CLÍNICA") para cargar en el checkout "Con receta".

---

## Privacidad y retención de recetas

Las recetas oftalmológicas son un dato de salud sensible (HU-03). El sistema las protege en
tres frentes:

### 1. Acceso a la imagen de receta

`/media/recetas/` **no se expone por URL pública**: `optica/urls.py` no registra
`static(settings.MEDIA_URL, ...)` completo, solo el subdirectorio público de fotos de producto
(`/media/productos/`, ver más abajo), así que no existe ninguna ruta que sirva `media/recetas/`. La imagen se sirve exclusivamente a través de
`GET /pedidos/<pedido_id>/receta-imagen/` (`apps.pedidos.views.receta_imagen`), que exige
sesión iniciada y, además, que el usuario sea el cliente dueño del pedido, Ventas o Gerencia
(403 para cualquier otro cliente). `pedido_detalle.html`, `comprobante.html` y el PDF de
Orden de Trabajo Técnica usan esta vista en vez de enlazar `receta_imagen.url` directamente.

### 2. Consentimiento en el checkout

Cuando el cliente elige "Con receta" para al menos un armazón, el checkout exige tildar:

> "Autorizo el uso de mi receta exclusivamente para la fabricación de mis lentes. Se
> conservará durante **12** meses desde la entrega y luego se eliminará."

El número de meses no está hardcodeado: el checkout lo toma de
`settings.RECETAS_RETENCION_MESES` (ver más abajo), así que el texto que firma el cliente
siempre coincide con la política que después aplica `purgar_recetas` (12 es el valor por
defecto).

Sin el checkbox, el pedido no se confirma (mensaje de error, sin crear el pedido). Al
confirmar, se guarda `Pedido.consentimiento_receta_en` con la fecha/hora exacta. El panel
operativo (`pedido_detalle.html`) y el comprobante del cliente (`comprobante.html`) muestran
"Consentimiento otorgado el dd/mm/aaaa".

### 3. Retención y purga

`RECETAS_RETENCION_MESES` (`optica/settings/base.py`, variable de entorno del mismo nombre,
default **12**) define cuántos meses se conserva la receta después de que el pedido queda
ENTREGADO o RECHAZADO (`Pedido.finalizado_en`, seteado por las vistas de transición de
estado). El comando:

```bash
# Ver qué se purgaría, sin modificar nada
docker compose run --rm web python manage.py purgar_recetas --dry-run

# Purgar de verdad
docker compose run --rm web python manage.py purgar_recetas
```

en todo pedido Entregado/Rechazado cuyo `finalizado_en` supere la retención configurada,
**elimina la imagen** de la receta del storage y **anonimiza los datos de graduación**: la
receta queda desvinculada del cliente y del pedido. Se conservan esfera, cilindro, eje y DNP en
un registro sin usuario, con un id aleatorio (uno correlativo permitiría deducir de qué pedido
salió) y, de la fecha de emisión, solo el año. En cada corrida se reescriben todas las
recetas anónimas juntas y en orden aleatorio, para que tampoco los datos internos de PostgreSQL
indiquen de qué pedido salió cada una.

Límite conocido: como los valores de graduación se conservan exactos, si el mismo cliente tiene
otra receta vigente con esos mismos valores, quien tenga acceso a la base podría relacionarlas. El `Pedido` y sus `DetallePedido` **se
conservan** como historial de venta. En las pantallas del pedido se avisa "Receta anonimizada por política
de retención".

**Ejecución automática.** El flujo `purga-recetas` de n8n
(`n8n/workflows/PurgaRecetas4Kd9.json`) corre todos los días a las 03:00 y llama a
`POST /api/interno/purgar-recetas/`, que aplica la misma lógica que el comando y responde
cuántos pedidos purgó (`{"recetas_purgadas": N}`). El endpoint no usa la sesión de ningún
usuario: exige el encabezado `X-Token-Interno` con el valor de `TOKEN_INTERNO` (403 si falta
o no coincide, y también si la variable está vacía). `docker-compose.yml` la define para
`web` y `n8n` con un valor de demo; fuera de la demo hay que cambiarlo en `.env`. Para que el
flujo pueda leerla, n8n corre con `N8N_BLOCK_ENV_ACCESS_IN_NODE=false`.

Si el equipo está apagado a las 03:00, esa corrida se saltea; la siguiente purga todo lo que
esté vencido. El comando manual sigue disponible.

### 4. Imágenes de producto (públicas)

Las fotos del catálogo y los PNG del probador virtual **no son datos sensibles**, y por eso
viven separadas de las recetas: Gerencia las sube como archivo desde el formulario de
producto (JPG/PNG/WebP, máx. 5 MB; la del VTO debe ser un PNG con canal alfa) y se guardan en
`media/productos/` y `media/productos/vto/`, que `optica/urls.py` sirve públicamente. El
volumen `media_data` de `docker-compose.yml` las conserva entre reinicios.

Cada producto admite **varias imágenes de catálogo** (`ProductoImagen`), con una sola
principal: es la que muestran el catálogo y el inventario, y la primera de la galería de la
ficha. Si se quita, pasa a serlo la siguiente; sin imágenes se muestra la imagen por defecto.
La del VTO sigue siendo una sola. Los productos sembrados usan sus archivos de
`static/productos/`: el modelo (`imagen_url`, `imagenes_galeria`, `imagen_vto_url`) resuelve
el origen de cada uno, y ningún template ni serializer lee las rutas directamente.

---

## Tests

La suite cubre los módulos críticos del sistema:

```bash
docker compose run --rm web python manage.py test
```

```
Ran 550 tests — OK (0 failures, 0 errors; ~6 min)
```

| Módulo | Qué se prueba |
|---|---|
| `cuentas` | Login, registro, bloqueo de cuenta, redirección por rol |
| `inventario` | CRUD, descuento/reposición de stock, filtros por forma/material, orden y paginación, marca duplicada, subida y validación de imágenes (tipo, tamaño, PNG con alfa), imágenes static vs. media, selección manual de precios (solo cambian los IDs enviados), redondeo a la centena en el sentido del ajuste, confirmación de un solo uso, edición con ventas simultáneas, varias imágenes por producto con una principal (y su migración), historial con detalle, precio de pedidos intacto, normalización de datos y seed |
| `pedidos` | Máquina de estados, cálculo de seña, validación/rechazo, PDF, consentimiento de receta, acceso protegido a `receta_imagen`, comando `purgar_recetas` y endpoint interno de purga, coherencia del seed, precio tomado de la base en el checkout, pedidos demorados, medidas y datos obligatorios en la orden de trabajo, aviso de pedido listo, volver a comprar, línea de tiempo, concurrencia de stock con hilos reales (última unidad, rechazo doble, validar contra rechazar, deadlock) |
| `vto` | Registro de eventos VTO, métricas de conversión |
| `dashboard` | KPIs, cálculo de tasa de rechazo, exportación CSV, redirección sin rol Gerencia, bajo movimiento, ranking y comparación de pruebas virtuales, etiquetas de estado |
| `integracion` | Webhook fire-and-forget (timeout, error de conexión) |
| `optica` | Middleware de páginas de error (404, 403, 500) |
