# Assets para la demo en vivo

Este directorio contiene los archivos auxiliares para recorrer la demo completa
(ver [docs/GUION_DEMO.md](../GUION_DEMO.md)). No se cargan automáticamente por ningún
comando: el presentador los sube a mano en el navegador durante el recorrido.

## Fotos de rostro (prueba virtual)

| Archivo | Persona / foto original | Fotógrafo/a | Licencia |
|---|---|---|---|
| `foto-rostro-1.jpg` | ["A man in a white shirt looking at the camera"](https://unsplash.com/photos/a-man-in-a-white-shirt-looking-at-the-camera-0szhmTrnSnY) | ihor ([@ishlpnk](https://unsplash.com/@ishlpnk)) | Unsplash License |
| `foto-rostro-2.jpg` | ["Closeup portrait of young smiling and cheerful woman looking into camera on blue background"](https://unsplash.com/photos/a-smiling-woman-with-long-brown-hair-against-blue-wall-ui2jwKpbcBU) | Vitaly Gariev ([@silverkblack](https://unsplash.com/@silverkblack)) | Unsplash License |
| `foto-rostro-3.jpg` | ["Woman in white shirt taking selfie"](https://unsplash.com/photos/woman-in-white-shirt-taking-selfie-uvnApE6gmnM) | Hamid Tajik ([@hamidtajikph](https://unsplash.com/@hamidtajikph)) | Unsplash License |

**Unsplash License** (https://unsplash.com/license): uso libre, incluso comercial,
para descargar, copiar, modificar y redistribuir, sin necesidad de permiso ni de
atribuir al autor. Se cita igualmente por buena práctica y para que quede trazado
el origen de cada imagen.

No son fotos de clientes reales de la óptica ni de nadie vinculado al proyecto:
son fotos de stock de uso libre, elegidas únicamente porque muestran un rostro de
frente, bien iluminado, sin lentes de sol.

### Verificación de detección

El VTO (`templates/vto/index.html`) usa OpenCV.js con los mismos clasificadores Haar
vendorizados en `static/vto/cascades/`. Para confirmar que las 3 fotos funcionan con
esa detección **sin depender del navegador**, `verificar_deteccion.py` reimplementa en
Python (`cv2`, que no es una dependencia del proyecto — se instala solo para esta
verificación puntual) el mismo pipeline que corre `_detectar()` en el cliente: escalado
a 860px de ancho máximo, `detectMultiScale` de rostro y de ojos con los mismos
parámetros, y la misma validación geométrica (IPD 22–60 % del ancho del rostro, ángulo
ocular < 18°).

```bash
docker compose run --rm web bash -c "
  pip install --quiet 'opencv-python-headless==4.10.0.84' numpy
  python docs/demo/verificar_deteccion.py docs/demo/foto-rostro-1.jpg docs/demo/foto-rostro-2.jpg docs/demo/foto-rostro-3.jpg
"
```

Resultado (3/3 OK):

```
=== docs/demo/foto-rostro-1.jpg ===
  ok: True        ipd_ratio: 0.406   angulo_deg: 8.17°   ojos detectados: 4

=== docs/demo/foto-rostro-2.jpg ===
  ok: True        ipd_ratio: 0.449   angulo_deg: 3.70°   ojos detectados: 3

=== docs/demo/foto-rostro-3.jpg ===
  ok: True        ipd_ratio: 0.420   angulo_deg: 3.86°   ojos detectados: 2
```

> Nota: `opencv-python-headless` NO se agrega a `requirements.txt` — es solo una
> herramienta de verificación para este directorio, no una dependencia de la app (el
> VTO corre 100 % en el navegador vía OpenCV.js, nunca en el servidor). Si alguna vez
> se reemplaza una foto, volvé a correr este script contra el archivo nuevo antes de
> usarlo en vivo. Probá también `pip install opencv-python-headless` sin fijar versión:
> la 5.x más reciente reorganizó/quitó la API clásica `cv2.CascadeClassifier`; si el
> script falla con `AttributeError`, fijá la versión a `4.10.0.84` como arriba.

## Receta de ejemplo

`receta-ejemplo.jpg` es una receta oftalmológica **ficticia**, generada para esta demo
(no es la receta de ninguna persona real), marcada claramente como "EJEMPLO" y con
datos inventados pero con el formato típico de una receta óptica (OD/OI: esfera,
cilindro, eje; DNP; fecha de emisión; nombre de profesional ficticio). Se usa para
cargarla como `receta_imagen` en el checkout durante el recorrido de la demo.

Datos que trae (para completar a mano los campos numéricos del checkout si se quiere
mostrar ambos caminos — datos + imagen):

| Campo | OD | OI |
|---|---|---|
| Esfera | −2.50 | −2.25 |
| Cilindro | −0.75 | −0.50 |
| Eje | 170° | 175° |
| DNP | 64 mm | |
| Fecha de emisión | 12/10/2026 | |

La fecha es de dos meses antes del día en que se generó la imagen. Si la demo es mucho más
adelante (a partir de un año la receta se ve vencida), regenerala y actualizá la fecha de esta
tabla y la del [guion](../GUION_DEMO.md):

```bash
docker compose run --rm web python docs/demo/generar_receta_ejemplo.py
```

### Calibración del armazón (tamaño y altura)

El navegador recorta cada PNG de `static/productos/*_vto.png` a su recuadro con contenido
(píxeles con alfa > 20, `recuadroConContenido()` en `templates/vto/index.html`), una sola
vez por URL, y dibuja solo ese recorte. Así el tamaño y el centro no dependen de los
márgenes transparentes de cada archivo (algunos modelos tenían un 31–42 % de margen arriba).

- **Tamaño:** `K = 2.4` se aplica al ancho **visible** del armazón (ancho = IPD × K).
- **Altura:** el centro del recorte (`CENTRO_VIDRIOS = 0.5`) se alinea con el centro de los ojos y
  se baja por defecto `DESPLAZAMIENTO_Y_IPD = 0.06` × IPD, igual para todos los modelos. Sale de que,
  en la foto de calibración (IPD 134,6 px), el armazón quedaba bien bajándolo 8 px con el slider
  Vertical: 8 / 134,6 = 0,059. El slider Vertical sigue arrancando en 0.
- **Escala:** el slider va de 0.7 a 1.3 (paso 0.01), con 1.00× en el medio.

`medir_armazones.py` mide, sin navegador, el IPD y el ancho de rostro detectados en cada foto
y cuánto del rostro ocupa cada armazón. `--antes` reproduce el cálculo anterior (K = 2.1 sobre
el ancho total de la imagen) para comparar:

```bash
docker compose run --rm --no-deps --entrypoint "" web bash -c "
  pip install --quiet 'opencv-python-headless==4.10.0.84' numpy
  python docs/demo/medir_armazones.py docs/demo/foto-rostro-1.jpg docs/demo/foto-rostro-2.jpg docs/demo/foto-rostro-3.jpg
"
```

Resultado (ancho del armazón / ancho de rostro Haar): antes 0,72–0,94 (media 0,84); ahora 0,98 /
1,08 / 1,01 en las tres fotos de stock y 0,92 en la de calibración (la IPD es entre el 38 % y el
45 % del rostro según la foto, así que ningún K deja las cuatro dentro de 0,95–1,05).

`docs/demo/foto-calibracion.jpeg` es una foto personal usada para calibrar: está en `.gitignore`
y no se sube. La posición vertical se verificó a ojo, superponiendo el armazón con la fórmula
del navegador (con el desplazamiento por defecto) sobre las cuatro fotos, con Boss 1313, Pitchman R,
RX7047, RX6335 y RX5228, y antes con Carrera 8868,
Wayfarer, Holbrook y Persol 3007.

La función de recorte vive en el navegador (JS) y el proyecto no tiene un runner de JS; su réplica
pura en Python, `recuadro_con_contenido()` de `apps/vto/vto_math.py`, tiene tests en
`apps/vto/tests.py` (`RecorteDelArmazonTest`).
