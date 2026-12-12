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
