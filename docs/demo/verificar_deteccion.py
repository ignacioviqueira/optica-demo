"""
Replica en Python (cv2) el mismo pipeline de detección que usa templates/vto/index.html
(_detectar() con OpenCV.js) para validar candidatos de fotos de demo SIN navegador.
Uso: python test_deteccion.py archivo1.jpg archivo2.jpg ...
"""
import math
import sys

import cv2

FACE_XML = "/app/static/vto/cascades/haarcascade_frontalface_default.xml"
EYE_XML = "/app/static/vto/cascades/haarcascade_eye.xml"
MAX_W = 860  # igual a MAX_W en cargarImagen() del template
# K = ancho VISIBLE del armazón / IPD (ver el comentario de K en templates/vto/index.html):
# 2,4 deja el armazón en ~100 % del ancho de rostro que detecta Haar. Medido con medir_armazones.py.
K = 2.4


def evaluar(path):
    img = cv2.imread(path)
    if img is None:
        return {"ok": False, "motivo": "no se pudo leer el archivo"}

    h0, w0 = img.shape[:2]
    scale = min(1.0, MAX_W / w0)
    w, h = round(w0 * scale), round(h0 * scale)
    img = cv2.resize(img, (w, h))

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    gray = cv2.equalizeHist(gray)

    face_cascade = cv2.CascadeClassifier(FACE_XML)
    eye_cascade = cv2.CascadeClassifier(EYE_XML)

    min_face = (int(w * 0.12), int(h * 0.12))
    faces = face_cascade.detectMultiScale(gray, 1.1, 7, 0, min_face)
    if len(faces) == 0:
        return {"ok": False, "motivo": "sin rostro detectado", "canvas": (w, h)}

    # rostro más grande
    face = max(faces, key=lambda f: f[2] * f[3])
    fx, fy, fw, fh = face

    eye_roi = gray[fy : fy + int(fh * 0.55), fx : fx + fw]
    max_eye_w = int(fw * 0.46)
    eyes = eye_cascade.detectMultiScale(eye_roi, 1.05, 3, 0, (18, 18), (max_eye_w, max_eye_w))

    if len(eyes) < 2:
        return {
            "ok": False,
            "motivo": f"menos de 2 ojos detectados ({len(eyes)})",
            "canvas": (w, h),
            "face": (int(fx), int(fy), int(fw), int(fh)),
        }

    candidatos = sorted(eyes, key=lambda e: e[0])[:6]
    centros = [(fx + e[0] + e[2] / 2, fy + e[1] + e[3] / 2) for e in candidatos]
    centros.sort(key=lambda c: c[0])
    left_eye, right_eye = centros[0], centros[-1]

    ipd = math.hypot(right_eye[0] - left_eye[0], right_eye[1] - left_eye[1])
    angle = math.atan2(right_eye[1] - left_eye[1], right_eye[0] - left_eye[0])
    ipd_ratio = ipd / fw
    angle_deg = abs(math.degrees(angle))

    valido = 0.22 <= ipd_ratio <= 0.60 and angle_deg < 18
    return {
        "ok": valido,
        "motivo": "OK" if valido else f"fuera de rango (ipd_ratio={ipd_ratio:.3f}, angulo={angle_deg:.1f}°)",
        "canvas": (w, h),
        "face": (int(fx), int(fy), int(fw), int(fh)),
        "ipd_px": round(ipd, 1),
        "ipd_ratio": round(ipd_ratio, 3),
        "angulo_deg": round(angle_deg, 2),
        "num_ojos_detectados": len(eyes),
    }


if __name__ == "__main__":
    for path in sys.argv[1:]:
        r = evaluar(path)
        print(f"\n=== {path} ===")
        for k, v in r.items():
            print(f"  {k}: {v}")
