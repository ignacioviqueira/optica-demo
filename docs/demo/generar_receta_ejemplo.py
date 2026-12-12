"""
Genera docs/demo/receta-ejemplo.jpg: una receta oftalmológica FICTICIA (datos
inventados, ninguna persona real) para cargar en el checkout durante la demo.
No corre en producción ni en tests — es un script de preparación, una sola vez.

La fecha de emisión es de dos meses antes del día en que se genera, así que
conviene volver a correrlo si la imagen quedó vieja.

Uso (requiere Pillow, ya incluido en requirements.txt):
    docker compose run --rm web python docs/demo/generar_receta_ejemplo.py
"""

import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).parent / "receta-ejemplo.jpg"
EMISION = datetime.date.today() - datetime.timedelta(days=61)

FONT_DIR = Path("/usr/local/lib/python3.12/site-packages/reportlab/fonts")
FONT_REG = str(FONT_DIR / "Vera.ttf")
FONT_BOLD = str(FONT_DIR / "VeraBd.ttf")

W, H = 1000, 1400
BG = (255, 255, 255)
INK = (20, 20, 20)
MUTED = (110, 110, 110)
LINE = (190, 190, 190)
STAMP = (190, 40, 40)

img = Image.new("RGB", (W, H), BG)
draw = ImageDraw.Draw(img, "RGBA")


def font(path, size):
    return ImageFont.truetype(path, size)


f_title = font(FONT_BOLD, 32)
f_sub = font(FONT_REG, 16)
f_h2 = font(FONT_BOLD, 22)
f_body = font(FONT_REG, 20)
f_body_b = font(FONT_BOLD, 20)
f_small = font(FONT_REG, 15)

margin = 60
y = 50

draw.text((margin, y), "Consultorio Oftalmológico — Dra. M. Beltrán", font=f_title, fill=INK)
y += 46
draw.text(
    (margin, y),
    "Av. Siempre Viva 742, Córdoba — Mat. Prof. 12.345 (consultorio y profesional ficticios)",
    font=f_sub,
    fill=MUTED,
)
y += 50
draw.line([(margin, y), (W - margin, y)], fill=LINE, width=2)
y += 30

draw.text((margin, y), "RECETA ÓPTICA", font=f_h2, fill=INK)
y += 40

campos = [
    ("Paciente:", "Paciente de Ejemplo (demo)"),
    ("Fecha de emisión:", f"{EMISION:%d/%m/%Y}"),
    ("Profesional:", "Dra. Marisa Beltrán (M.P. 12.345, ficticia)"),
]
for label, value in campos:
    draw.text((margin, y), label, font=f_body_b, fill=INK)
    draw.text((margin + 230, y), value, font=f_body, fill=INK)
    y += 34

y += 20
draw.line([(margin, y), (W - margin, y)], fill=LINE, width=1)
y += 30

# ── Tabla OD/OI ──────────────────────────────────────────────────────────────
col_x = [margin, margin + 160, margin + 340, margin + 520]
headers = ["", "Esfera", "Cilindro", "Eje"]
rows = [
    ("OD (derecho)", "-2.50", "-0.75", "170°"),
    ("OI (izquierdo)", "-2.25", "-0.50", "175°"),
]

for cx, h in zip(col_x, headers):
    draw.text((cx, y), h, font=f_body_b, fill=INK)
y += 32
draw.line([(margin, y), (W - margin, y)], fill=LINE, width=1)
y += 14

for row in rows:
    for cx, val in zip(col_x, row):
        draw.text((cx, y), val, font=f_body, fill=INK)
    y += 38

y += 20
draw.line([(margin, y), (W - margin, y)], fill=LINE, width=1)
y += 30

draw.text((margin, y), "DNP (distancia naso-pupilar):", font=f_body_b, fill=INK)
draw.text((margin + 360, y), "64 mm", font=f_body, fill=INK)
y += 60

draw.line([(margin, y), (W - margin, y)], fill=LINE, width=1)
y += 50

draw.text((margin, y), "_______________________________", font=f_body, fill=INK)
y += 28
draw.text((margin, y), "Firma y sello (ficticio)", font=f_small, fill=MUTED)

# ── Pie: aclaración de documento ficticio ────────────────────────────────────
pie = (
    "Documento generado exclusivamente para la demo del TFG — Sistema Web de Gestión\n"
    "Comercial y Prueba Virtual para Ópticas. Datos y persona ficticios, sin validez clínica."
)
y2 = H - 110
for i, line in enumerate(pie.split("\n")):
    draw.text((margin, y2 + i * 22), line, font=f_small, fill=MUTED)

# ── Marca de agua diagonal "EJEMPLO" ─────────────────────────────────────────
stamp_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
stamp_draw = ImageDraw.Draw(stamp_layer)
f_stamp = font(FONT_BOLD, 150)
text = "EJEMPLO"
bbox = stamp_draw.textbbox((0, 0), text, font=f_stamp)
tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
stamp_draw.text(((W - tw) / 2, (H - th) / 2), text, font=f_stamp, fill=(*STAMP, 110))
stamp_layer = stamp_layer.rotate(28, resample=Image.BICUBIC, expand=False, fillcolor=(0, 0, 0, 0))
img.paste(stamp_layer, (0, 0), stamp_layer)

# Banda superior e inferior bien visibles con "EJEMPLO — SIN VALIDEZ CLÍNICA"
draw = ImageDraw.Draw(img, "RGBA")
band_h = 36
draw.rectangle([(0, 0), (W, band_h)], fill=(*STAMP, 230))
draw.rectangle([(0, H - band_h), (W, H)], fill=(*STAMP, 230))
banner = "EJEMPLO — SIN VALIDEZ CLÍNICA — SOLO PARA DEMO"
f_banner = font(FONT_BOLD, 20)
bbox = draw.textbbox((0, 0), banner, font=f_banner)
bw = bbox[2] - bbox[0]
draw.text(((W - bw) / 2, 6), banner, font=f_banner, fill=(255, 255, 255))
draw.text(((W - bw) / 2, H - band_h + 6), banner, font=f_banner, fill=(255, 255, 255))

img = img.convert("RGB")
img.save(OUT, "JPEG", quality=90)
print(f"Guardado: {OUT} ({img.size[0]}x{img.size[1]})")
