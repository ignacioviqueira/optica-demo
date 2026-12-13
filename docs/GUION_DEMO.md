# Guion de demo en vivo (9 minutos)

Recorrido: cliente → catálogo/filtros → detalle → prueba virtual → pedido "Con receta" →
Ventas valida la receta → seña → mail en MailHog → orden de trabajo PDF → listo → entregado →
inventario y precios → dashboard.

| # | Tramo | Duración | Reloj al terminar |
|---|---|---|---|
| 1 | Login cliente | 0:20 | 0:20 |
| 2 | Catálogo y filtros | 0:40 | 1:00 |
| 3 | Detalle de producto | 0:25 | 1:25 |
| 4 | **Prueba virtual** | 1:50 | 3:15 |
| 5 | Pedido con receta | 1:20 | 4:35 |
| 6 | Ventas valida | 1:15 | 5:50 |
| 7 | Mail en MailHog | 0:20 | 6:10 |
| 8 | Orden de trabajo, listo y mail | 0:55 | 7:05 |
| 9 | Entregado | 0:15 | 7:20 |
| 10 | Inventario y precios | 1:10 | 8:30 |
| 11 | Dashboard y cierre | 0:30 | **9:00** |

> Los tiempos son el presupuesto de cada tramo, con la explicación hablada incluida. Los clics
> solos, automatizados, llevan menos de 2 minutos. Ensayalo con cronómetro y ajustá.
>
> **Si vas atrasado** (más de 6:20 al llegar al tramo 7): salteá MailHog o el PDF, y en el
> inventario mostrá solo el historial de la actualización.

## Antes de arrancar

1. **Con internet, días antes:** `docker compose up --build` para construir la imagen y
   descargar `postgres`, `n8n` y `mailhog`. Ejecutalo desde una terminal parada en `C:\...`
   con **mayúscula**: con `c:\...` el build falla con `additional privileges requested`.
2. **El día de la defensa, para empezar con datos limpios** (un rato antes, y ese mismo día: las
   fechas sembradas son relativas al momento de la carga, así que con una base de días anteriores
   "Hoy" queda vacío y aparecen más pedidos demorados):
   ```bash
   docker compose down -v
   docker compose up        # sin --build
   ```
   Esperá `[entrypoint] Iniciando servidor...`. Si tenés que apagar la máquina, usá
   `docker compose stop` y después `docker compose up`: los datos se conservan.
3. Desconectá la red y mencionalo al empezar: todo funciona sin internet.
4. Chrome o Edge, zoom 100 %, con estas pestañas:
   - `http://localhost:8000` — la app.
   - `http://localhost:8025` — MailHog.
   - Un explorador de archivos en `docs/demo/` (fotos y receta de ejemplo).
5. Credenciales:

   | Rol | Email | Contraseña |
   |---|---|---|
   | Cliente | `cliente@optica.demo` | `Cliente@123` |
   | Ventas | `ventas@optica.demo` | `Ventas@123` |
   | Gerencia | `gerencia@optica.demo` | `Gerencia@123` |

6. **Plan B** (si falla la creación del pedido en vivo): el seed deja un pedido "Con receta"
   **Pendiente de Validación**, con imagen, consentimiento y sin seña, a nombre de
   `cliente@optica.demo`. Saltá al tramo 6 y buscalo por ese email.

---

## 1. Cliente — login (0:20)

- `http://localhost:8000` → **Iniciar sesión** con `cliente@optica.demo`.
- Decí: *"Cada rol aterriza en su pantalla; el cliente entra al catálogo."*

## 2. Catálogo y filtros (0:40)

- Panel lateral: filtrá por marca **Ray-Ban** → "8 modelos". Mencioná los demás filtros
  (forma, material, precio). HU-04 / HU-05.

## 3. Detalle de producto (0:25)

- Abrí **Wayfarer Ease** ($121.000). Mostrá la ficha técnica y las fotos.
- Señalá **Prueba Virtual** y **Añadir al carrito**.

## 4. Prueba virtual — VTO (1:50, el corazón de la demo)

- Clic en **Prueba Virtual**. La carga está **deshabilitada** hasta aceptar el consentimiento.
- Resumí el aviso: es orientativa, no reemplaza la medición óptica, y la foto se procesa
  **solo en el navegador**, nunca se sube al servidor.
- Tildá el consentimiento y subí `docs/demo/foto-rostro-3.jpg` (la más frontal; `-1` y `-2`
  de repuesto). Esperá el cartel **"Rostro y ojos detectados"**.
- Explicá: detección Haar de rostro y ojos → escala por distancia interpupilar y rotación por
  el eje ocular (HU-06 / HU-07). Mové un poco los sliders de ajuste fino.
- Probá otro armazón desde las miniaturas de la derecha, y volvé a **Wayfarer Ease**.
- Cada modelo que se dibuja sobre la foto queda registrado como prueba virtual (HU-13), una
  vez por modelo y por foto.
- **Añadir al carrito**.

## 5. Pedido "Con receta" (1:20)

- **Carrito** → **Confirmar pedido**.
- Cada armazón tiene su propio selector de tipo de lente: elegí **Con receta**. Si en el carrito
  hay dos, podés combinar (ej.: el otro con **Filtro de luz azul**): la receta se carga una sola
  vez y la seña es el 40 % del total del pedido. Completá:

  | | Esfera | Cilindro | Eje |
  |---|---|---|---|
  | OD | -2.50 | -0.75 | 170 |
  | OI | -2.25 | -0.50 | 175 |

  DNP **64**, fecha de emisión **12/10/2026** (la que figura en la imagen; si la regeneraste,
  usá la nueva, ver [docs/demo/README.md](demo/README.md)).
- Subí `docs/demo/receta-ejemplo.jpg`.
- Tildá la autorización de uso de la receta: sin eso el pedido no se confirma.
- Si preguntan por el precio: *"se toma siempre de la base al confirmar; si cambió desde que
  entró al carrito, el sistema avisa y pide confirmar de nuevo."*
- Confirmá → comprobante con estado **Pendiente de Validación**, seña del 40 % y
  "Consentimiento otorgado el …". **Anotá el número de pedido.**
- Señalá el botón **Volver a comprar** (HU-15; también está en *Mis pedidos*), sin clickearlo.
- Completá todos los datos OD/OI y la DNP: sin ellos no se puede generar la orden de trabajo.

## 6. Ventas valida la receta (1:15)

- Salir → entrar con `ventas@optica.demo` → **panel operativo**.
- Arriba está el aviso **"Hay 2 pedidos pendientes hace más de 12 horas"** (HU-10): clic en
  **Ver solo demorados**, mostrá las filas resaltadas con la etiqueta *Demorado* y volvé con
  **Ver todos**.
- Buscá por `cliente@optica.demo` y abrí el pedido.
- Mostrá los datos OD/OI, la **imagen de la receta** (vista protegida: solo el dueño, Ventas y
  Gerencia) y el consentimiento.
- **Registrar seña en efectivo** (pago simulado) → **Validar pedido → En Proceso**.
- Decí: *"Al confirmar el pedido el stock se descuenta de forma atómica; dos clientes no
  pueden llevarse la última unidad."*

## 7. Mail en MailHog (0:20)

- Pestaña de MailHog → correo *"Tu pedido #… está en proceso"*. Lo dispara el webhook a n8n.

## 8. Orden de trabajo, listo y mail (0:55)

- Salir → entrar con `gerencia@optica.demo` → **Pedidos** → el mismo pedido.
- **Generar orden de trabajo (PDF)**: QR, datos del cliente, medidas del armazón y
  prescripción con DNP (HU-11).
- Volvé a la pestaña del pedido → **Marcar como Listo para Retirar**.
- En MailHog aparece *"Tu pedido #… está listo para retirar"*, con el saldo a abonar en el
  local (HU-11).

## 9. Entregado (0:15)

- **Marcar como Entregado** (Gerencia también puede) → la línea de tiempo queda completa.

## 10. Inventario y actualización de precios (1:10)

- **Inventario** → buscá **Ray-Ban**: "8 productos encontrados". Nombrá filtros, orden por
  columna y paginación.
- **Actualizar precios** (se lleva los filtros):
  1. Con Ray-Ban filtrado, tildá la casilla del encabezado → "8 armazones seleccionados".
  2. Cambiá la marca a **Oakley**: la selección no se pierde. Tildá uno → "9".
  3. **Aumento**, porcentaje **10**. En pantalla se lee *"Los precios se redondean a la
     centena más cercana"*: no hay nada que elegir.
- **Vista previa** (todavía no se guarda nada) → **Confirmar** → "Se actualizaron 9 precios".
- Volvé a **Actualizar precios** → "Últimas actualizaciones" → **Ver detalle**: precio
  anterior y nuevo de cada armazón.
- Remate: *"El pedido que acabamos de entregar sigue diciendo $121.000: el precio queda
  congelado al momento de la venta."*

## 11. Dashboard y cierre (0:30)

- **Dashboard**: ventas, pedidos, ticket promedio, clientes nuevos, conversión del VTO,
  gráfico de ventas, productos más vendidos y **con bajo movimiento** (HU-12), los **10 modelos
  más probados** con sus ventas (HU-13) y alertas de stock crítico. El filtro de período
  afecta a todos esos datos.
- Si preguntan qué es una "prueba virtual": un armazón superpuesto sobre una foto con rostro
  detectado; cuenta una vez por modelo y por foto, se añada o no al carrito.

> Después de la demo quedan precios y pedidos modificados. Para repetirla desde cero:
> `docker compose down -v` y `docker compose up`.

---

## Qué se revisó (cierre previo a la defensa)

Sobre una instancia recién creada con `docker compose down -v`:

- **Recorrido en Chrome (headless, todos los dominios externos bloqueados):** los 11 tramos,
  con la detección facial real sobre las 3 fotos de `docs/demo/`, la carga de la receta, el
  PDF, MailHog (pedido en proceso y listo para retirar), el aviso de demorados, volver a comprar,
  la actualización de precios, los gráficos y las tablas del dashboard. No hubo pedidos de red fuera de
  `localhost` ni excepciones de JavaScript.
- **Casos de borde en el navegador:** carrito con un precio viejo (avisa y pide confirmar de
  nuevo), pedido sin receta, "atrás" y confirmar otra vez una actualización de precios, y
  guardar un producto, abrir un comprobante viejo con cosas en el carrito, arrastrar al probador
  un archivo que no es JPG ni PNG, entrar al dashboard sin ser Gerencia y enviar el acceso y el
  registro con campos vacíos.
- **Lado servidor con la red de Docker aislada** (`internal: true`): login, pedido con receta,
  acceso protegido a la imagen, seña, validación, webhook → n8n → MailHog, PDF, entrega,
  inventario, dashboard y los flujos de n8n por webhook (pedido validado, pedido listo y stock
  crítico). El flujo programado que purga recetas vencidas (03:00) no forma parte del recorrido.
- **No se probó:** arrastrar y soltar con el mouse (se simuló el evento), la cámara,
  ni `up --build` con la red física desconectada. Por eso el día de la defensa conviene
  `docker compose up` sin `--build`.
- Las interfaces de MailHog y n8n son de terceros y están en inglés.
