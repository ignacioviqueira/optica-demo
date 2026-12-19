"""
Mide, SIN navegador, qué tan grande y qué tan alto queda cada armazón del VTO respecto
del rostro: cruza la detección de verificar_deteccion.py (mismo pipeline Haar que
templates/vto/index.html) con el recuadro de contenido de cada PNG de static/productos/.

El recuadro de contenido es el de los píxeles con alfa > UMBRAL_ALFA, igual que el
recorte que hace el navegador (`recuadroConContenido()` en templates/vto/index.html).

Uso (dentro del contenedor, ver docs/demo/README.md):
    python docs/demo/medir_armazones.py foto1.jpg foto2.jpg ... [--k 2.1] [--antes]

--antes calcula lo que dibujaba la versión anterior (K sobre el ancho TOTAL de la imagen,
centro de la imagen 10 % de su alto por debajo de los ojos). Sin --antes calcula lo que
dibuja la actual (K sobre el ancho VISIBLE, centro del recuadro a CENTRO_VIDRIOS de su alto y
bajado DESPLAZAMIENTO_Y_IPD × IPD).
"""
import argparse
import glob
import os
import statistics
import sys

from PIL import Image

sys.path.insert(0, os.path.dirname(__file__))
from verificar_deteccion import K as K_ACTUAL  # noqa: E402
from verificar_deteccion import evaluar  # noqa: E402

UMBRAL_ALFA = 20
# Posición vertical del centro de los cristales dentro del recuadro, desde arriba
# (debe coincidir con CENTRO_VIDRIOS de templates/vto/index.html)
CENTRO_VIDRIOS = 0.50
# Corrección vertical por defecto, hacia abajo, en fracción del IPD (debe coincidir con
# DESPLAZAMIENTO_Y_IPD de templates/vto/index.html)
DESPLAZAMIENTO_Y_IPD = 0.06
MODELOS_BAJOS = ("hugoboss_1040", "oakley_pitchman", "rayban_rx7047", "rayban_rx6335")


def recuadro_contenido(path, umbral=UMBRAL_ALFA):
    """(x0, y0, x1, y1, ancho, alto): recuadro de píxeles con alfa > umbral."""
    img = Image.open(path).convert("RGBA")
    caja = img.getchannel("A").point(lambda a: 255 if a > umbral else 0).getbbox()
    w, h = img.size
    return (*caja, w, h)


def medir(foto, frames, k, antes):
    r = evaluar(foto)
    if "ipd_px" not in r:
        return None
    ipd, (_, _, fw_cara, _) = r["ipd_px"], r["face"]
    filas = []
    for path in frames:
        x0, y0, x1, y1, w, h = recuadro_contenido(path)
        visible = (x1 - x0) / w  # fracción del ancho que ocupa el armazón
        if antes:
            ancho_visible = ipd * k * visible  # K se aplicaba al ancho total
            centro_recuadro = (y0 + y1) / 2 / h  # fracción del alto de la imagen
            # Antes: los ojos caían al 40 % del alto de la imagen (drawImage(.., -fh*0.40))
            desfase = (centro_recuadro - 0.40) * (h / w) / visible
        else:
            ancho_visible = ipd * k
            # Por construcción ya no depende del PNG: solo la corrección por defecto, que baja
            # el armazón DESPLAZAMIENTO_Y_IPD × IPD (el centro del recuadro queda un poco por
            # debajo del centro de los ojos)
            desfase = (0.5 - CENTRO_VIDRIOS) + DESPLAZAMIENTO_Y_IPD * ipd / ancho_visible
        filas.append(
            {
                "modelo": os.path.basename(path).replace("_opt_vto.png", "").replace("_vto.png", ""),
                "visible": visible,
                "ratio": ancho_visible / fw_cara,
                # cuánto queda el centro del recuadro por debajo de los ojos, en % del ancho visible
                "desfase": desfase,
                "m_sup": y0 / h,
                "m_inf": (h - y1) / h,
            }
        )
    return r, filas


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("fotos", nargs="+")
    ap.add_argument("--k", type=float, default=None, help="por defecto, 2.1 con --antes y K actual si no")
    ap.add_argument("--antes", action="store_true")
    ap.add_argument("--frames", default="/app/static/productos/*_vto.png")
    args = ap.parse_args()
    frames = sorted(glob.glob(args.frames))
    args.k = args.k or (2.1 if args.antes else K_ACTUAL)

    print(f"K = {args.k}  ({'ancho TOTAL de la imagen' if args.antes else 'ancho VISIBLE'}), "
          f"{len(frames)} armazones\n")
    print(f"{'foto':<24}{'IPD px':>8}{'rostro px':>11}{'IPD/rostro':>12}"
          f"{'ancho/rostro (mín · media · máx)':>38}")
    detalle = {}
    for foto in args.fotos:
        m = medir(foto, frames, args.k, args.antes)
        nombre = os.path.basename(foto)
        if m is None:
            print(f"{nombre:<24}  sin detección válida")
            continue
        r, filas = m
        ratios = [f["ratio"] for f in filas]
        print(f"{nombre:<24}{r['ipd_px']:>8}{r['face'][2]:>11}{r['ipd_ratio']:>12}"
              f"{min(ratios):>14.2f} · {statistics.mean(ratios):.2f} · {max(ratios):.2f}")
        detalle[nombre] = filas

    if detalle:
        print("\nPor armazón (media entre las fotos):")
        print(f"{'modelo':<22}{'ancho visible':>14}{'margen sup':>12}{'margen inf':>12}"
              f"{'ancho/rostro':>14}{'centro vs ojos':>16}")
        por_modelo = {}
        for filas in detalle.values():
            for f in filas:
                por_modelo.setdefault(f["modelo"], []).append(f)
        for modelo, fs in por_modelo.items():
            marca = " ◄" if modelo in MODELOS_BAJOS else ""
            print(f"{modelo:<22}{fs[0]['visible']:>13.0%} {fs[0]['m_sup']:>11.0%} {fs[0]['m_inf']:>11.0%}"
                  f"{statistics.mean(f['ratio'] for f in fs):>14.2f}"
                  f"{statistics.mean(f['desfase'] for f in fs):>+15.0%}{marca}")


if __name__ == "__main__":
    main()
