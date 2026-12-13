"""
Comando `python manage.py seed_demo` — carga el conjunto de datos de demostración.

Genera un estado inicial rico para mostrar todas las funcionalidades del sistema
sin necesidad de carga manual de datos.  Es completamente idempotente: se puede
correr múltiples veces sin duplicar registros; las entidades que ya existen se
omiten (get_or_create) o se borran y recrean (pedidos y eventos VTO).

Qué genera:
  - 3 usuarios principales (gerencia, ventas, cliente) con contraseñas conocidas.
  - Unos 175 clientes con fecha de alta repartida en el último año: una parte compra
    y el resto solo usa el probador.
  - 30+ armazones de marcas reales con imágenes y datos de VTO.
  - 120 pedidos históricos y 13 recientes, numerados en orden cronológico, con
    recetas, seña, entrega y motivo de rechazo coherentes entre sí.
  - Pruebas virtuales en sesiones (una foto, de 2 a 6 modelos). Una parte precede
    a una compra; el resto no termina en pedido.

Invariantes que el dashboard muestra y los tests verifican, en Hoy, Semana, Mes y
Todo: cada modelo vendido tiene más pruebas que unidades vendidas y la conversión
VTO queda entre 20 % y 45 %.

Las fechas son relativas al momento de sembrar (semillas fijas): para que "Hoy"
tenga datos conviene regenerar la base el mismo día de la demo.
"""

import datetime
import io
import random
from collections import Counter
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from apps.inventario.models import Categoria, Producto, ProductoImagen
from apps.pedidos.models import DetallePedido, Pedido, Receta

User = get_user_model()

# ── Credenciales de demo ──────────────────────────────────────────────────────
USUARIOS = [
    {
        "email": "gerencia@optica.demo",
        "username": "gerencia",
        "password": "Gerencia@123",
        "first_name": "Laura",
        "last_name": "Gómez",
        "rol": "gerencia",
        "is_staff": True,
        "is_superuser": False,
    },
    {
        "email": "ventas@optica.demo",
        "username": "ventas",
        "password": "Ventas@123",
        "first_name": "Marcos",
        "last_name": "Pereyra",
        "rol": "ventas",
        "is_staff": False,
        "is_superuser": False,
    },
    {
        "email": "cliente@optica.demo",
        "username": "cliente",
        "password": "Cliente@123",
        "first_name": "Ana",
        "last_name": "Rodríguez",
        "rol": "cliente",
        "is_staff": False,
        "is_superuser": False,
    },
]

# ── Catálogo de productos ──────────────────────────────────────────────────────
PRODUCTOS = {
    "Armazones": [
        {
            "slug": "rayban_clubmaster",
            "nombre": "Clubmaster Optics",
            "marca": "Ray-Ban",
            "descripcion": "El clásico browline que convirtió a Ray-Ban en la marca icónica que es. Con sus patillas finas y su audaz montura semi-rimless, sigue dejando su huella día a día.",
            "precio": Decimal("142000.00"),
            "stock_actual": 8,
            "stock_minimo": 3,
            "material": "Acetato y metal",
            "forma": "Otro",
            "color": "Negro",
            "medidas": "4,9 – 2,1 – 14,0 cm",
            "caracteristicas": ["Diseño browline", "Montura semi-rimless", "Plaquetas ajustables"],
            "imagen": "productos/rayban_clubmaster_1.png",
            "imagen_vto": "productos/rayban_clubmaster_vto.png",
        },
        {
            "slug": "rayban_aviator",
            "nombre": "Aviator Optics",
            "marca": "Ray-Ban",
            "descripcion": "El armazón en forma de gota del Ray-Ban Aviator es un giro distintivo sobre el clásico estilo aviador. Con su doble puente y su montura fina pero resistente, va igual de bien para pasear en moto que para volar a gran altura.",
            "precio": Decimal("135000.00"),
            "stock_actual": 6,
            "stock_minimo": 3,
            "material": "Metal",
            "forma": "Aviador",
            "color": "Dorado",
            "medidas": "5,8 – 1,4 – 13,5 cm",
            "caracteristicas": ["Doble puente", "Plaquetas ajustables", "Lentes en gota"],
            "imagen": "productos/rayban_aviator_1.png",
            "imagen_vto": "productos/rayban_aviator_vto.png",
        },
        {
            "slug": "rayban_wayfarer",
            "nombre": "Wayfarer Ease",
            "marca": "Ray-Ban",
            "descripcion": "Un clásico Wayfarer que nunca pasa de moda. Hecho en acetato flexible, luce elegantes remaches plateados y patillas finas de tonalidad rica y multicapa.",
            "precio": Decimal("121000.00"),
            "stock_actual": 12,
            "stock_minimo": 4,
            "material": "Acetato",
            "forma": "Cuadrado",
            "color": "Negro brillante",
            "medidas": "5,0 – 2,2 – 15,0 cm",
            "caracteristicas": ["Acetato flexible", "Remaches plateados", "Plaquetas integradas"],
            "imagen": "productos/rayban_wayfarer_1.png",
            "imagen_vto": "productos/rayban_wayfarer_vto.png",
        },
        {
            "slug": "rayban_round",
            "nombre": "Round Metal Optics",
            "marca": "Ray-Ban",
            "descripcion": "Un armazón perfectamente redondo con el diseño icónico de Ray-Ban. Construido en metal liviano, luce patillas estilizadas y un estilo audaz que no pasa desapercibido.",
            "precio": Decimal("128000.00"),
            "stock_actual": 5,
            "stock_minimo": 3,
            "material": "Metal",
            "forma": "Redondo",
            "color": "Dorado",
            "medidas": "5,0 – 2,1 – 14,5 cm",
            "caracteristicas": ["Forma redonda", "Plaquetas ajustables", "Patillas estilizadas"],
            "imagen": "productos/rayban_round_1.png",
            "imagen_vto": "productos/rayban_round_vto.png",
        },
        {
            "slug": "oakley_holbrook",
            "nombre": "Holbrook RX",
            "marca": "Oakley",
            "descripcion": "La versión óptica de uno de los estilos insignia de Oakley. Apariencia cuadrada y audaz, con puente tipo llave, patillas estilizadas y plaquetas moldeadas.",
            "precio": Decimal("112000.00"),
            "stock_actual": 9,
            "stock_minimo": 4,
            "material": "Inyectado/TR90",
            "forma": "Cuadrado",
            "color": "Negro",
            "medidas": "5,6 – 1,8 – 13,7 cm",
            "caracteristicas": [
                "Puente tipo llave",
                "Plaquetas integradas",
                "Bisagras con resorte",
            ],
            "imagen": "productos/oakley_holbrook_1.png",
            "imagen_vto": "productos/oakley_holbrook_vto.png",
        },
        {
            "slug": "oakley_crosslink",
            "nombre": "Crosslink",
            "marca": "Oakley",
            "descripcion": "Un armazón auténticamente cool, fabricado a mano en O-Matter liviano y resistente. Patillas robustas y ajustables para un calce óptimo, con terminaciones Unobtainium antideslizantes.",
            "precio": Decimal("118000.00"),
            "stock_actual": 3,
            "stock_minimo": 4,
            "material": "Inyectado/TR90",
            "forma": "Rectangular",
            "color": "Negro",
            "medidas": "5,6 – 1,6 – 13,8 cm",
            "caracteristicas": [
                "O-Matter resistente",
                "Patillas ajustables",
                "Unobtainium antideslizante",
            ],
            "imagen": "productos/oakley_crosslink_1.png",
            "imagen_vto": "productos/oakley_crosslink_vto.png",
        },
        {
            "slug": "oakley_airdrop",
            "nombre": "Airdrop",
            "marca": "Oakley",
            "descripcion": "Un armazón de estética futurista, fabricado a mano en O-Matter ultraresistente y liviano, con patillas robustas y un diseño angular.",
            "precio": Decimal("108000.00"),
            "stock_actual": 7,
            "stock_minimo": 4,
            "material": "Inyectado/TR90",
            "forma": "Rectangular",
            "color": "Negro",
            "medidas": "5,7 – 1,8 – 14,3 cm",
            "caracteristicas": [
                "O-Matter ultraresistente",
                "Plaquetas integradas",
                "Diseño angular",
            ],
            "imagen": "productos/oakley_airdrop_1.png",
            "imagen_vto": "productos/oakley_airdrop_vto.png",
        },
        # ── 23 armazones sumados en la segunda carga del catálogo ────────────
        {
            "slug": "armani_ea3099_opt",
            "nombre": "EA3099",
            "marca": "Emporio Armani",
            "descripcion": "Un armazón femenino y a la moda, con un cautivante diseño ojo de gato en acetato multicolor. Pensado para el uso diario.",
            "precio": Decimal("138000.00"),
            "stock_actual": 6,
            "stock_minimo": 3,
            "material": "Acetato",
            "forma": "Ojo de gato",
            "color": "Multicolor / Rosa",
            "medidas": "5,4 – 1,6 – 14,0 cm",
            "caracteristicas": ["Diseño ojo de gato", "Montura full-rim", "Acetato multicolor"],
            "imagen": "productos/armani_ea3099_opt_1.png",
            "imagen_vto": "productos/armani_ea3099_opt_vto.png",
        },
        {
            "slug": "burberry_be2073_opt",
            "nombre": "BE2073",
            "marca": "Burberry",
            "descripcion": "Un estilo atemporal con un toque de elegancia moderna. En acetato liviano, con puente tipo silla, un tono lustroso y bisagras con resorte para un calce cómodo.",
            "precio": Decimal("175000.00"),
            "stock_actual": 5,
            "stock_minimo": 3,
            "material": "Acetato",
            "forma": "Rectangular",
            "color": "Negro",
            "medidas": "5,3 – 1,6 – 13,5 cm",
            "caracteristicas": ["Acetato liviano", "Bisagras con resorte", "Plaquetas integradas"],
            "imagen": "productos/burberry_be2073_opt_1.png",
            "imagen_vto": "productos/burberry_be2073_opt_vto.png",
        },
        {
            "slug": "calvinklein_ck22_opt",
            "nombre": "CK22540",
            "marca": "Calvin Klein",
            "descripcion": "Un armazón full-rim con sutil encanto femenino. En acetato, con una caída browline elegante, detalles de marca en las patillas y plaquetas esculpidas para un calce firme.",
            "precio": Decimal("98000.00"),
            "stock_actual": 9,
            "stock_minimo": 4,
            "material": "Acetato",
            "forma": "Cuadrado",
            "color": "Gris / Cristal",
            "medidas": "5,1 – 1,6 – 14,0 cm",
            "caracteristicas": [
                "Detalles de marca en patillas",
                "Plaquetas esculpidas",
                "Acetato",
            ],
            "imagen": "productos/calvinklein_ck22_opt_1.png",
            "imagen_vto": "productos/calvinklein_ck22_opt_vto.png",
        },
        {
            "slug": "carrera_8868_opt",
            "nombre": "8868",
            "marca": "Carrera",
            "descripcion": "Un armazón rectangular con aire ejecutivo. En acetato de alta calidad, con un tono rico, patillas de titanio y plaquetas esculpidas para un calce firme.",
            "precio": Decimal("115000.00"),
            "stock_actual": 7,
            "stock_minimo": 4,
            "material": "Acetato y metal",
            "forma": "Rectangular",
            "color": "Marrón / Carey",
            "medidas": "5,7 – 1,6 – 14,5 cm",
            "caracteristicas": ["Acetato de alta calidad", "Patillas de titanio", "Liviano"],
            "imagen": "productos/carrera_8868_opt_1.png",
            "imagen_vto": "productos/carrera_8868_opt_vto.png",
        },
        {
            "slug": "coach_hc6065_opt",
            "nombre": "HC6065",
            "marca": "Coach",
            "descripcion": "Un armazón geométrico full-rim en acetato premium. Con colores vivos, curvas seductoras y detalles dorados que se roban las miradas.",
            "precio": Decimal("132000.00"),
            "stock_actual": 6,
            "stock_minimo": 3,
            "material": "Acetato",
            "forma": "Ojo de gato",
            "color": "Carey / Marrón",
            "medidas": "5,1 – 1,7 – 13,5 cm",
            "caracteristicas": ["Acetato premium", "Detalles dorados", "Montura full-rim"],
            "imagen": "productos/coach_hc6065_opt_1.png",
            "imagen_vto": "productos/coach_hc6065_opt_vto.png",
        },
        {
            "slug": "gucci_gg0027o_opt",
            "nombre": "GG0027O",
            "marca": "Gucci",
            "descripcion": "Un elegante armazón redondo con un toque retro. En acetato premium, con puente tipo llave, patillas flexibles y una terminación glossy para un calce cómodo y con estilo.",
            "precio": Decimal("205000.00"),
            "stock_actual": 4,
            "stock_minimo": 3,
            "material": "Acetato",
            "forma": "Redondo",
            "color": "Carey",
            "medidas": "5,0 – 2,0 – 14,0 cm",
            "caracteristicas": ["Puente tipo llave", "Patillas flexibles", "Terminación glossy"],
            "imagen": "productos/gucci_gg0027o_opt_1.png",
            "imagen_vto": "productos/gucci_gg0027o_opt_vto.png",
        },
        {
            "slug": "gucci_gg0634o_opt",
            "nombre": "GG0634O",
            "marca": "Gucci",
            "descripcion": "Un armazón full-rim refinado y de presencia innegable. En acetato de alta calidad, con una browline pronunciada, los clásicos íconos doble-G y plaquetas esculpidas.",
            "precio": Decimal("210000.00"),
            "stock_actual": 3,
            "stock_minimo": 3,
            "material": "Acetato",
            "forma": "Ojo de gato",
            "color": "Rojo",
            "medidas": "5,5 – 1,4 – 14,5 cm",
            "caracteristicas": ["Browline pronunciada", "Íconos doble-G", "Plaquetas esculpidas"],
            "imagen": "productos/gucci_gg0634o_opt_1.png",
            "imagen_vto": "productos/gucci_gg0634o_opt_vto.png",
        },
        {
            "slug": "hugoboss_1040_opt",
            "nombre": "Boss 1313",
            "marca": "Hugo Boss",
            "descripcion": "Un armazón súper estiloso que mezcla materiales y estilos. En acetato de alta calidad, con puente tipo llave, un tono translúcido a la moda y patillas de metal con el nombre de la marca.",
            "precio": Decimal("145000.00"),
            "stock_actual": 8,
            "stock_minimo": 4,
            "material": "Acetato y metal",
            "forma": "Cuadrado",
            "color": "Cristal",
            "medidas": "5,0 – 1,8 – 14,5 cm",
            "caracteristicas": ["Puente tipo llave", "Tono translúcido", "Patillas de metal"],
            "imagen": "productos/hugoboss_1040_opt_1.png",
            "imagen_vto": "productos/hugoboss_1040_opt_vto.png",
        },
        {
            "slug": "michaelkors_mk4067u_opt",
            "nombre": "MK4067U Santa Clara",
            "marca": "Michael Kors",
            "descripcion": "El Santa Clara, pensado para un calce low-bridge. En acetato premium, con puente tipo silla, patillas con núcleo de alambre y el logo de la marca, más plaquetas esculpidas.",
            "precio": Decimal("125000.00"),
            "stock_actual": 7,
            "stock_minimo": 4,
            "material": "Acetato",
            "forma": "Ojo de gato",
            "color": "Cristal",
            "medidas": "5,5 – 1,6 – 14,0 cm",
            "caracteristicas": [
                "Calce low-bridge",
                "Patillas con núcleo de alambre",
                "Logo de marca",
            ],
            "imagen": "productos/michaelkors_mk4067u_opt_1.png",
            "imagen_vto": "productos/michaelkors_mk4067u_opt_vto.png",
        },
        {
            "slug": "oakley_milestone_opt",
            "nombre": "Milestone XS",
            "marca": "Oakley",
            "descripcion": "Un armazón cuadrado en O-Matter, liviano y flexible, con un diseño juvenil y deportivo.",
            "precio": Decimal("89000.00"),
            "stock_actual": 10,
            "stock_minimo": 4,
            "material": "Inyectado/TR90",
            "forma": "Cuadrado",
            "color": "Negro / Rojo",
            "medidas": "4,7 – 1,7 – 13,0 cm",
            "caracteristicas": ["O-Matter liviano", "Diseño flexible", "Estilo deportivo"],
            "imagen": "productos/oakley_milestone_opt_1.png",
            "imagen_vto": "productos/oakley_milestone_opt_vto.png",
        },
        {
            "slug": "oakley_pitchman_opt",
            "nombre": "Pitchman R",
            "marca": "Oakley",
            "descripcion": "Un armazón redondo puro y al grano. Hecho en O-Matter, con la tecnología de bisagras Hollowpoint y patillas de acero livianas.",
            "precio": Decimal("118000.00"),
            "stock_actual": 5,
            "stock_minimo": 3,
            "material": "Inyectado/TR90",
            "forma": "Redondo",
            "color": "Cristal",
            "medidas": "5,0 – 1,9 – 14,0 cm",
            "caracteristicas": ["O-Matter liviano", "Bisagras Hollowpoint", "Patillas de acero"],
            "imagen": "productos/oakley_pitchman_opt_1.png",
            "imagen_vto": "productos/oakley_pitchman_opt_vto.png",
        },
        {
            "slug": "oakley_socket_opt",
            "nombre": "Socket 5.0",
            "marca": "Oakley",
            "descripcion": "Un armazón rectangular moderno de estilo industrial. En aleación C-5 liviana, con patillas finas pero resistentes, plaquetas de silicona y terminaciones Unobtainium.",
            "precio": Decimal("122000.00"),
            "stock_actual": 6,
            "stock_minimo": 3,
            "material": "Metal",
            "forma": "Rectangular",
            "color": "Negro / Azul",
            "medidas": "5,5 – 1,7 – 13,8 cm",
            "caracteristicas": [
                "Aleación C-5 liviana",
                "Plaquetas de silicona",
                "Terminaciones Unobtainium",
            ],
            "imagen": "productos/oakley_socket_opt_1.png",
            "imagen_vto": "productos/oakley_socket_opt_vto.png",
        },
        {
            "slug": "persol_3007_opt",
            "nombre": "PO3007V",
            "marca": "Persol",
            "descripcion": "Un armazón redondo full-rim con un sutil toque ojo de gato. En acetato premium, con puente tipo llave retro y patillas elegantes de terminación glossy. Clásico y atemporal.",
            "precio": Decimal("155000.00"),
            "stock_actual": 5,
            "stock_minimo": 3,
            "material": "Acetato",
            "forma": "Redondo",
            "color": "Gris",
            "medidas": "5,0 – 1,9 – 14,5 cm",
            "caracteristicas": [
                "Puente tipo llave retro",
                "Terminación glossy",
                "Toque ojo de gato",
            ],
            "imagen": "productos/persol_3007_opt_1.png",
            "imagen_vto": "productos/persol_3007_opt_vto.png",
        },
        {
            "slug": "persol_po3092_opt",
            "nombre": "PO3092V",
            "marca": "Persol",
            "descripcion": "Un armazón estiloso con un diseño redondo moderno, en acetato premium. Pensado para el confort de todo el día.",
            "precio": Decimal("152000.00"),
            "stock_actual": 4,
            "stock_minimo": 3,
            "material": "Acetato",
            "forma": "Redondo",
            "color": "Marrón",
            "medidas": "5,0 – 1,9 – 14,5 cm",
            "caracteristicas": [
                "Diseño redondo moderno",
                "Acetato premium",
                "Confort todo el día",
            ],
            "imagen": "productos/persol_po3092_opt_1.png",
            "imagen_vto": "productos/persol_po3092_opt_vto.png",
        },
        {
            "slug": "polo_ph2083_opt",
            "nombre": "PH2083",
            "marca": "Polo Ralph Lauren",
            "descripcion": "Un armazón estiloso con un diseño redondo moderno en acetato negro. Pensado para el confort de todo el día.",
            "precio": Decimal("128000.00"),
            "stock_actual": 8,
            "stock_minimo": 4,
            "material": "Acetato",
            "forma": "Redondo",
            "color": "Negro",
            "medidas": "5,0 – 2,0 – 14,5 cm",
            "caracteristicas": ["Diseño redondo moderno", "Acetato", "Confort todo el día"],
            "imagen": "productos/polo_ph2083_opt_1.png",
            "imagen_vto": "productos/polo_ph2083_opt_vto.png",
        },
        {
            "slug": "prada_pr16zv_opt",
            "nombre": "PR16ZV",
            "marca": "Prada",
            "descripcion": "Un armazón estiloso con un encantador diseño ojo de gato en acetato carey. Pensado para el confort de todo el día.",
            "precio": Decimal("198000.00"),
            "stock_actual": 4,
            "stock_minimo": 3,
            "material": "Acetato",
            "forma": "Ojo de gato",
            "color": "Carey",
            "medidas": "5,1 – 1,7 – 14,5 cm",
            "caracteristicas": ["Diseño ojo de gato", "Acetato", "Confort todo el día"],
            "imagen": "productos/prada_pr16zv_opt_1.png",
            "imagen_vto": "productos/prada_pr16zv_opt_vto.png",
        },
        {
            "slug": "rayban_rx5228_opt",
            "nombre": "RX5228",
            "marca": "Ray-Ban",
            "descripcion": "La versión más fina del icónico Wayframe. En acetato premium, con patillas elegantes, detalles plateados y un tono rico que sigue dejando huella como en los años 50.",
            "precio": Decimal("124000.00"),
            "stock_actual": 9,
            "stock_minimo": 4,
            "material": "Acetato",
            "forma": "Rectangular",
            "color": "Gris",
            "medidas": "5,3 – 1,7 – 14,0 cm",
            "caracteristicas": ["Acetato premium", "Detalles plateados", "Bisagras con resorte"],
            "imagen": "productos/rayban_rx5228_opt_1.png",
            "imagen_vto": "productos/rayban_rx5228_opt_vto.png",
        },
        {
            "slug": "rayban_rx6335_opt",
            "nombre": "RX6335",
            "marca": "Ray-Ban",
            "descripcion": "Un armazón semi-rimless elegante con aire ejecutivo. Patillas flexibles y plaquetas ajustables para máximo confort.",
            "precio": Decimal("130000.00"),
            "stock_actual": 6,
            "stock_minimo": 3,
            "material": "Metal",
            "forma": "Rectangular",
            "color": "Negro",
            "medidas": "5,4 – 1,7 – 14,5 cm",
            "caracteristicas": [
                "Montura semi-rimless",
                "Patillas flexibles",
                "Plaquetas ajustables",
            ],
            "imagen": "productos/rayban_rx6335_opt_1.png",
            "imagen_vto": "productos/rayban_rx6335_opt_vto.png",
        },
        {
            "slug": "rayban_rx7047_opt",
            "nombre": "RX7047",
            "marca": "Ray-Ban",
            "descripcion": "Un armazón rectangular full-rim en acetato. Ideal para rostros medianos, con un diseño nítido y prolijo.",
            "precio": Decimal("119000.00"),
            "stock_actual": 11,
            "stock_minimo": 4,
            "material": "Acetato",
            "forma": "Rectangular",
            "color": "Cristal",
            "medidas": "5,4 – 1,7 – 14,0 cm",
            "caracteristicas": ["Acetato", "Montura full-rim", "Calce medio"],
            "imagen": "productos/rayban_rx7047_opt_1.png",
            "imagen_vto": "productos/rayban_rx7047_opt_vto.png",
        },
        {
            "slug": "rayban_rx7140_opt",
            "nombre": "RX7140",
            "marca": "Ray-Ban",
            "descripcion": "Un armazón versátil con un diseño redondo moderno en cristal y rosa. Liviano y cómodo para un uso prolongado.",
            "precio": Decimal("121000.00"),
            "stock_actual": 7,
            "stock_minimo": 4,
            "material": "Acetato",
            "forma": "Redondo",
            "color": "Cristal / Rosa",
            "medidas": "5,1 – 2,0 – 15,0 cm",
            "caracteristicas": ["Diseño redondo moderno", "Liviano", "Confort prolongado"],
            "imagen": "productos/rayban_rx7140_opt_1.png",
            "imagen_vto": "productos/rayban_rx7140_opt_vto.png",
        },
        {
            "slug": "tomford_tf5701b_opt",
            "nombre": "TF5701-B",
            "marca": "Tom Ford",
            "descripcion": "Un armazón ovalado con lujo sofisticado. En metal de alta calidad, con un tono lustroso, patillas refinadas, plaquetas ajustables y filtro de luz azul.",
            "precio": Decimal("215000.00"),
            "stock_actual": 3,
            "stock_minimo": 3,
            "material": "Metal",
            "forma": "Otro",
            "color": "Negro / Dorado",
            "medidas": "5,5 – 1,9 – 14,0 cm",
            "caracteristicas": [
                "Metal de alta calidad",
                "Filtro de luz azul",
                "Plaquetas ajustables",
            ],
            "imagen": "productos/tomford_tf5701b_opt_1.png",
            "imagen_vto": "productos/tomford_tf5701b_opt_vto.png",
        },
        {
            "slug": "versace_ve3368u_opt",
            "nombre": "VE3368U",
            "marca": "Versace",
            "descripcion": "Un armazón estiloso con un diseño cuadrado moderno en acetato negro, con los herrajes característicos de la marca. Pensado para el confort de todo el día.",
            "precio": Decimal("185000.00"),
            "stock_actual": 5,
            "stock_minimo": 3,
            "material": "Acetato",
            "forma": "Cuadrado",
            "color": "Negro",
            "medidas": "5,5 – 1,7 – 14,0 cm",
            "caracteristicas": ["Diseño cuadrado moderno", "Herrajes Versace", "Acetato"],
            "imagen": "productos/versace_ve3368u_opt_1.png",
            "imagen_vto": "productos/versace_ve3368u_opt_vto.png",
        },
        {
            "slug": "vogue_vo5276_opt",
            "nombre": "VO5276",
            "marca": "Vogue",
            "descripcion": "Un armazón ojo de gato full-rim con un toque retro. En propionato liviano, con puente tipo llave, remaches de metal y plaquetas esculpidas.",
            "precio": Decimal("96000.00"),
            "stock_actual": 9,
            "stock_minimo": 4,
            "material": "Otro",
            "forma": "Ojo de gato",
            "color": "Marrón / Cristal",
            "medidas": "5,3 – 1,7 – 14,0 cm",
            "caracteristicas": ["Puente tipo llave", "Remaches de metal", "Propionato liviano"],
            "imagen": "productos/vogue_vo5276_opt_1.png",
            "imagen_vto": "productos/vogue_vo5276_opt_vto.png",
        },
    ],
}

# ── Clientes demo adicionales ─────────────────────────────────────────────────
CLIENTES_DEMO = [
    {
        "email": "sofia.fernandez@demo.com",
        "username": "sofia_f",
        "first_name": "Sofía",
        "last_name": "Fernández",
    },
    {
        "email": "mateo.gonzalez@demo.com",
        "username": "mateo_g",
        "first_name": "Mateo",
        "last_name": "González",
    },
    {
        "email": "valentina.lopez@demo.com",
        "username": "valentina_l",
        "first_name": "Valentina",
        "last_name": "López",
    },
    {
        "email": "lucas.martinez@demo.com",
        "username": "lucas_m",
        "first_name": "Lucas",
        "last_name": "Martínez",
    },
    {
        "email": "camila.perez@demo.com",
        "username": "camila_p",
        "first_name": "Camila",
        "last_name": "Pérez",
    },
    {
        "email": "nicolas.romero@demo.com",
        "username": "nicolas_r",
        "first_name": "Nicolás",
        "last_name": "Romero",
    },
    {
        "email": "agustina.torres@demo.com",
        "username": "agustina_t",
        "first_name": "Agustina",
        "last_name": "Torres",
    },
    {
        "email": "diego.alvarez@demo.com",
        "username": "diego_a",
        "first_name": "Diego",
        "last_name": "Álvarez",
    },
    {
        "email": "florencia.ruiz@demo.com",
        "username": "florencia_r",
        "first_name": "Florencia",
        "last_name": "Ruiz",
    },
    {
        "email": "facundo.garcia@demo.com",
        "username": "facundo_g",
        "first_name": "Facundo",
        "last_name": "García",
    },
    {
        "email": "malena.diaz@demo.com",
        "username": "malena_d",
        "first_name": "Malena",
        "last_name": "Díaz",
    },
    {
        "email": "martin.sanchez@demo.com",
        "username": "martin_s",
        "first_name": "Martín",
        "last_name": "Sánchez",
    },
    {
        "email": "celeste.herrera@demo.com",
        "username": "celeste_h",
        "first_name": "Celeste",
        "last_name": "Herrera",
    },
    {
        "email": "ignacio.acosta@demo.com",
        "username": "ignacio_a",
        "first_name": "Ignacio",
        "last_name": "Acosta",
    },
]

# Clientes que solo usan VTO (sin pedidos)
CLIENTES_VTO_SOLO = [
    {
        "email": "paula.soto@demo.com",
        "username": "paula_s",
        "first_name": "Paula",
        "last_name": "Soto",
    },
    {
        "email": "emilio.vera@demo.com",
        "username": "emilio_v",
        "first_name": "Emilio",
        "last_name": "Vera",
    },
    {
        "email": "carolina.rios@demo.com",
        "username": "carolina_r",
        "first_name": "Carolina",
        "last_name": "Ríos",
    },
    {
        "email": "roberto.luna@demo.com",
        "username": "roberto_l",
        "first_name": "Roberto",
        "last_name": "Luna",
    },
    {
        "email": "marina.ortiz@demo.com",
        "username": "marina_o",
        "first_name": "Marina",
        "last_name": "Ortiz",
    },
    {
        "email": "alejandro.silva@demo.com",
        "username": "alejandro_s",
        "first_name": "Alejandro",
        "last_name": "Silva",
    },
    {
        "email": "natalia.campos@demo.com",
        "username": "natalia_c",
        "first_name": "Natalia",
        "last_name": "Campos",
    },
    {
        "email": "damian.rojas@demo.com",
        "username": "damian_r",
        "first_name": "Damián",
        "last_name": "Rojas",
    },
    {
        "email": "lucia.paredes@demo.com",
        "username": "lucia_p",
        "first_name": "Lucía",
        "last_name": "Paredes",
    },
    {
        "email": "tomas.ibarra@demo.com",
        "username": "tomas_i",
        "first_name": "Tomás",
        "last_name": "Ibarra",
    },
]

# Clientes generados además de los nombrados arriba
NOMBRES = [
    "Julieta", "Bruno", "Micaela", "Joaquín", "Rocío", "Franco", "Antonella", "Ezequiel",
    "Daniela", "Gonzalo", "Victoria", "Leandro", "Brenda", "Maximiliano", "Soledad",
    "Federico", "Aldana", "Ramiro", "Pilar", "Cristian", "Guadalupe", "Hernán", "Abril",
    "Sebastián", "Jimena", "Matías", "Lorena", "Esteban", "Carla", "Pablo",
]
APELLIDOS = [
    "Gutiérrez", "Molina", "Castro", "Ortega", "Suárez", "Ramos", "Vega", "Medina",
    "Aguirre", "Cabrera", "Figueroa", "Peralta", "Ledesma", "Ferreyra", "Quiroga",
    "Ojeda", "Bustos", "Maldonado", "Villalba", "Correa",
]
COMPRADORES_EXTRA = 60
VISITANTES_EXTRA = 100
PASSWORD_CLIENTES = "Demo@1234"

# Motivos de rechazo: el rechazo ocurre al validar, antes de fabricar
MOTIVO_ILEGIBLE = "Receta ilegible en la imagen adjunta"
MOTIVO_SIN_EJE = "Datos de receta incompletos (falta el eje del ojo izquierdo)"
MOTIVO_VENCIDA = "Receta vencida (más de un año de antigüedad)"
MOTIVO_GRADUACION = "Graduación no compatible con el armazón elegido"
MOTIVOS_CON_RECETA = [MOTIVO_ILEGIBLE, MOTIVO_SIN_EJE, MOTIVO_VENCIDA, MOTIVO_GRADUACION]
MOTIVOS_SIN_RECETA = [
    "El cliente solicitó cancelar el pedido antes de la fabricación",
    "Datos de contacto del cliente incorrectos",
    "El cliente eligió otro modelo en el local",
]

TIPOS_SIN_RECETA = [
    (Pedido.TipoLente.FILTRO_AZUL, 40),
    (Pedido.TipoLente.RECAMBIO, 20),
    (Pedido.TipoLente.NEUTRO, 15),
]
# Segundo armazón de un pedido con receta (el recambio no se combina con lentes nuevos)
TIPOS_JUNTO_A_RECETA = [
    (Pedido.TipoLente.FILTRO_AZUL, 60),
    (Pedido.TipoLente.CON_RECETA, 25),
    (Pedido.TipoLente.NEUTRO, 15),
]

DIAS_HISTORIA = 340  # por debajo de la retención de recetas (12 meses)
VENTANAS = (0, 6, 29, DIAS_HISTORIA)  # días hacia atrás de Hoy, Semana, Mes y Todo
CONVERSION_MIN, CONVERSION_MAX = 0.24, 0.40
# Marcas que se prueban mucho más de lo que se compran
MUY_PROBADAS = {"Gucci", "Prada", "Tom Ford", "Versace"}

# Peso de popularidad por marca (mayor → más pedidos en el histórico)
BRAND_WEIGHTS = {
    "Ray-Ban": 10,
    "Oakley": 8,
    "Calvin Klein": 6,
    "Vogue": 5,
    "Hugo Boss": 5,
    "Persol": 5,
    "Polo Ralph Lauren": 5,
    "Emporio Armani": 4,
    "Burberry": 4,
    "Carrera": 4,
    "Coach": 4,
    "Michael Kors": 4,
    "Gucci": 3,
    "Prada": 3,
    "Tom Ford": 3,
    "Versace": 3,
}


# ── Fechas ────────────────────────────────────────────────────────────────────


def _momento(dia, hora, minuto):
    return timezone.make_aware(datetime.datetime.combine(dia, datetime.time(hora, minuto)))


def _dia(momento):
    return timezone.localtime(momento).date()


def _hoy_a_las(rng, ahora):
    """Un momento de hoy, nunca en el futuro."""
    medianoche = _momento(ahora.date(), 0, 0)
    transcurrido = max(int((ahora - medianoche).total_seconds()) - 900, 0)
    return medianoche + datetime.timedelta(seconds=rng.randint(transcurrido // 2, transcurrido))


def _paso_en_el_local(rng, fecha, dias_posibles, ahora):
    """
    Momento en que pasó algo en el local (seña, entrega, rechazo) entre los
    `dias_posibles` posteriores al pedido: nunca un domingo ni en el futuro.
    """
    candidatos = [
        fecha.date() + datetime.timedelta(days=d)
        for d in dias_posibles
        if fecha.date() + datetime.timedelta(days=d) <= ahora.date()
    ]
    habiles = [d for d in candidatos if d.weekday() != 6] or candidatos
    if timezone.localtime(ahora).hour < 10:
        # Hoy el local todavía no abrió: solo vale un día anterior
        habiles = [d for d in habiles if d < ahora.date() or d == fecha.date()] or habiles
    if not habiles:
        return None
    dia = rng.choice(habiles)
    if dia == fecha.date():
        momento = fecha + datetime.timedelta(minutes=rng.randint(10, 90))
    else:
        momento = _momento(dia, rng.randint(9, 18), rng.randint(0, 59))
    return min(momento, ahora)


# ── Recetas ───────────────────────────────────────────────────────────────────


def _cuarto(valor):
    """Redondea a pasos de 0,25 dioptrías."""
    return (Decimal(round(valor * 4)) / 4).quantize(Decimal("0.01"))


def _graduacion(rng, alta=False):
    """Graduación base de una persona: ojos parecidos y ejes casi simétricos."""
    od = _cuarto(rng.uniform(-6.5, -4.5) if alta else rng.triangular(-4.0, 2.5, -1.5))
    oi = od + Decimal(rng.choice([-4, -3, -2, -1, -1, 0, 0, 1, 1, 2, 3, 4])) / 4
    cilindros = [Decimal("0.00"), Decimal("0.00")]
    if rng.random() >= 0.45:
        for i in range(2):
            cilindros[i] = -_cuarto(rng.triangular(0.25, 2.0, 0.5))
    eje_od = rng.randint(1, 180)
    eje_oi = min(max(180 - eje_od + rng.randint(-10, 10), 1), 180)
    return {
        "esfera_od": od,
        "cilindro_od": cilindros[0],
        "eje_od": eje_od if cilindros[0] else 0,
        "esfera_oi": _cuarto(float(oi)),
        "cilindro_oi": cilindros[1],
        "eje_oi": eje_oi if cilindros[1] else 0,
        "dnp": Decimal(round(rng.triangular(58, 70, 63) * 2)) / 2,
    }


def _receta_para(rng, graduacion, dia_pedido, motivo, anterior=None):
    """
    Datos de la receta de un pedido; emitida entre 1 y 11 meses antes y nunca
    antes que la del pedido anterior del mismo cliente (`anterior`).
    """
    if motivo == MOTIVO_VENCIDA:
        emision = dia_pedido - datetime.timedelta(days=rng.randint(400, 700))
    else:
        desde = dia_pedido - datetime.timedelta(days=330)
        hasta = dia_pedido - datetime.timedelta(days=31)
        if anterior:
            desde = min(max(desde, anterior), hasta)
        emision = desde + datetime.timedelta(days=rng.randint(0, (hasta - desde).days))
    datos = {**graduacion, "fecha_emision": emision}
    if motivo == MOTIVO_SIN_EJE:
        datos["cilindro_oi"] = datos["cilindro_oi"] or Decimal("-0.75")
        datos["eje_oi"] = None
    return datos


def _imagen_de_receta(tipo, receta):
    """
    Imagen adjunta a partir del ejemplo de docs/demo: borrosa para los rechazos por
    ilegible; en el resto, con la fecha de emisión que tiene la receta cargada.
    """
    origen = settings.BASE_DIR / "docs" / "demo" / "receta-ejemplo.jpg"
    if not origen.exists():
        return None
    imagen = Image.open(origen).convert("RGB")
    if tipo == "ilegible":
        imagen = imagen.filter(ImageFilter.GaussianBlur(9))
    else:
        dibujo = ImageDraw.Draw(imagen)
        dibujo.rectangle((284, 248, 460, 278), fill="white")
        dibujo.text(
            (290, 251),
            f"{receta.fecha_emision:%d/%m/%Y}",
            fill=(20, 20, 20),
            font=ImageFont.load_default(size=20),
        )
    salida = io.BytesIO()
    imagen.save(salida, "JPEG", quality=85)
    return ContentFile(salida.getvalue())


# ── Plan de pedidos ───────────────────────────────────────────────────────────


def _lleva_receta(plan):
    return any(tipo == Pedido.TipoLente.CON_RECETA for _, _, tipo in plan["items"])


def _planear_pedidos(rng, compradores, cliente_demo, armazones, ahora):
    """
    120 pedidos históricos (60 % en los últimos 6 meses, hasta 3 por día, sin
    domingos, 85 % entregados) más los recientes que necesita la demo: estados
    activos, 2 pendientes hace más de 12 horas y pedidos de hoy y de la semana.
    """
    hoy = ahora.date()
    pesos = [BRAND_WEIGHTS.get(p.marca, 4) for p in armazones]
    # Uno de cada 8 clientes tiene una graduación alta
    graduaciones = {c.pk: _graduacion(rng, alta=i % 8 == 0) for i, c in enumerate(compradores)}
    graduacion_alta = [c for i, c in enumerate(compradores) if i % 8 == 0]
    motivos_con = list(MOTIVOS_CON_RECETA)
    motivos_sin = list(MOTIVOS_SIN_RECETA)

    def elegir_items(con_receta, mixto=False):
        """Renglones (armazón, cantidad, tipo de lente): casi siempre uno, a veces dos."""
        dos = mixto or rng.random() < 0.20
        elegidos = dict.fromkeys(rng.choices(armazones, weights=pesos, k=2 if dos else 1))
        while mixto and len(elegidos) < 2:
            elegidos[rng.choices(armazones, weights=pesos)[0]] = None

        items = []
        for i, producto in enumerate(elegidos):
            if con_receta and i == 0:
                tipo = Pedido.TipoLente.CON_RECETA
            elif mixto:
                tipo = Pedido.TipoLente.FILTRO_AZUL
            else:
                opciones = TIPOS_JUNTO_A_RECETA if con_receta else TIPOS_SIN_RECETA
                tipo = rng.choices(*zip(*opciones))[0]
            # Con receta no tiene sentido llevar dos veces el mismo armazón
            repite = tipo != Pedido.TipoLente.CON_RECETA and rng.random() < 0.08
            items.append((producto, 2 if repite else 1, tipo))
        return items

    def siguiente(lista):
        lista.append(lista.pop(0))
        return lista[-1]

    def pedido(cliente, fecha, estado, con_receta, demo=False, mixto=False):
        motivo = ""
        if estado == Pedido.Estado.RECHAZADO:
            motivo = siguiente(motivos_con if con_receta else motivos_sin)
            if motivo == MOTIVO_GRADUACION:
                cliente = rng.choice(graduacion_alta)

        plan = {
            "cliente": cliente,
            "fecha": fecha,
            "estado": estado,
            "motivo": motivo,
            "items": elegir_items(con_receta, mixto),
            "receta": None,
            "imagen": "ilegible" if motivo == MOTIVO_ILEGIBLE else None,
            "sena": None,
            "fin": None,
            "demo": demo,
        }
        fabricado = estado not in (Pedido.Estado.PENDIENTE_VALIDACION, Pedido.Estado.RECHAZADO)
        if con_receta and fabricado:
            # El mismo día o hasta 2 después, y siempre antes de la entrega
            plan["sena"] = _paso_en_el_local(rng, fecha, (0, 0, 0, 1, 2), ahora)
        if estado == Pedido.Estado.ENTREGADO:
            plan["fin"] = _paso_en_el_local(rng, fecha, range(3, 10), ahora)
        elif estado == Pedido.Estado.RECHAZADO:
            plan["fin"] = _paso_en_el_local(rng, fecha, (0, 1), ahora)
        return plan

    def hace(dias):
        return _momento(hoy - datetime.timedelta(days=dias), rng.randint(9, 18), rng.randint(0, 59))

    # ── Históricos ──
    fechas, por_dia = [], Counter()
    while len(fechas) < 120:
        dias = rng.randint(11, 182) if rng.random() < 0.60 else rng.randint(183, DIAS_HISTORIA)
        dia = hoy - datetime.timedelta(days=dias)
        if dia.weekday() == 6 or por_dia[dia] >= 3:
            continue
        por_dia[dia] += 1
        fechas.append(_momento(dia, rng.randint(9, 18), rng.randint(0, 59)))

    pedidos = []
    for fecha in sorted(fechas):
        entregado = rng.random() < 0.85
        estado = Pedido.Estado.ENTREGADO if entregado else Pedido.Estado.RECHAZADO
        pedidos.append(pedido(rng.choice(compradores), fecha, estado, rng.random() < 0.60))

    # ── Recientes ──
    E = Pedido.Estado
    recientes = [
        (E.PENDIENTE_VALIDACION, 3, False),  # demorado (el otro es el de demo)
        (E.EN_PROCESO, 1, False),
        (E.EN_PROCESO, 5, True),
        (E.EN_PROCESO, 6, False),
        (E.LISTO_RETIRAR, 4, True),
        (E.LISTO_RETIRAR, 6, False),
        (E.RECHAZADO, 5, True),
        (E.ENTREGADO, 7, False),
        (E.ENTREGADO, 9, True),
    ]
    for estado, dias, con_receta in recientes:
        # Los de receta en curso llevan dos armazones: con receta + filtro azul
        mixto = con_receta and estado in (E.EN_PROCESO, E.LISTO_RETIRAR)
        pedidos.append(
            pedido(rng.choice(compradores), hace(dias), estado, con_receta, mixto=mixto)
        )
    # Hoy: ya validados, así no pasan a "demorados" mientras dura la demo
    # Antes de las 10 el local no cobró ninguna seña: los de hoy van sin receta
    apertura = _momento(hoy, 9, 0)
    ya_abrio = ahora >= _momento(hoy, 10, 0)
    for con_receta in (ya_abrio, False):
        if con_receta:
            minutos = int((ahora - apertura).total_seconds() // 60) - 15
            fecha = apertura + datetime.timedelta(minutes=rng.randint(0, minutos))
        else:
            fecha = _hoy_a_las(rng, ahora)
        pedidos.append(pedido(rng.choice(compradores), fecha, E.EN_PROCESO, con_receta))

    # ── Cliente de demo ──
    pedidos.append(pedido(cliente_demo, hace(18), E.ENTREGADO, False))
    # "Plan B" del guion: pendiente, con receta e imagen, sin seña
    fecha_demo = _momento(hoy - datetime.timedelta(days=2), 11, 15)
    graduaciones[cliente_demo.pk] = {
        "esfera_od": Decimal("-2.50"),
        "cilindro_od": Decimal("-0.75"),
        "eje_od": 170,
        "esfera_oi": Decimal("-2.25"),
        "cilindro_oi": Decimal("-0.50"),
        "eje_oi": 175,
        "dnp": Decimal("64.00"),
    }
    plan_b = pedido(cliente_demo, fecha_demo, E.PENDIENTE_VALIDACION, True, demo=True)
    plan_b["imagen"] = "legible"
    plan_b["items"] = plan_b["items"][:1]  # el guion lo muestra con un solo armazón
    pedidos.append(plan_b)

    # Las recetas se cargan en orden cronológico: las fechas de emisión de un
    # mismo cliente siguen el orden de sus pedidos
    ultima_emision = {}
    for plan in sorted(pedidos, key=lambda p: p["fecha"]):
        if not _lleva_receta(plan) or plan["motivo"] == MOTIVO_ILEGIBLE:
            continue
        if plan["motivo"] == MOTIVO_VENCIDA and plan["cliente"].pk in ultima_emision:
            # Ya presentó una receta vigente: la vencida es de alguien sin historial
            plan["cliente"] = rng.choice([c for c in compradores if c.pk not in ultima_emision])
        cliente = plan["cliente"].pk
        plan["receta"] = _receta_para(
            rng,
            graduaciones[cliente],
            plan["fecha"].date(),
            plan["motivo"],
            ultima_emision.get(cliente),
        )
        ultima_emision[cliente] = plan["receta"]["fecha_emision"]
    # La del pedido de demo coincide con docs/demo/receta-ejemplo.jpg: dos meses
    plan_b["receta"]["fecha_emision"] = hoy - datetime.timedelta(days=61)
    return pedidos


# ── Plan de pruebas virtuales ─────────────────────────────────────────────────


def _planear_pruebas(rng, usuarios, pedidos, armazones, ahora):
    """
    Lista de (cliente, armazón, momento). Cada sesión es una foto sobre la que se
    prueban de 2 a 6 modelos distintos.
    """
    hoy = ahora.date()
    pesos = [
        BRAND_WEIGHTS.get(p.marca, 4) * (4 if p.marca in MUY_PROBADAS else 1) for p in armazones
    ]
    por_pk = {p.pk: p for p in armazones}
    visitantes = usuarios["visitantes"]
    reservados, visitantes = visitantes[-4:], visitantes[:-4]  # se registran y prueban hoy
    pruebas = []

    def sesion(cliente, inicio, obligatorios=(), limite=ahora):
        modelos = list(dict.fromkeys(obligatorios))[:6]
        objetivo = max(len(modelos), rng.randint(2, 6))
        while len(modelos) < objetivo:
            candidato = rng.choices(armazones, weights=pesos)[0]
            if candidato not in modelos:
                modelos.append(candidato)
        rng.shuffle(modelos)
        momento = inicio
        for modelo in modelos:
            pruebas.append((cliente, modelo, min(momento, limite, ahora)))
            momento += datetime.timedelta(seconds=rng.randint(20, 90))

    def inicio_el(dia):
        if dia == hoy:
            return _hoy_a_las(rng, ahora)
        return _momento(dia, rng.randint(9, 21), rng.randint(0, 59))

    def antes_de(plan):
        atras = 0 if plan["fecha"].date() == hoy else rng.choice([0, 0, 1, 2, 3, 5, 7])
        dia = plan["fecha"].date() - datetime.timedelta(days=atras)
        if dia == plan["fecha"].date():
            previo = plan["fecha"] - datetime.timedelta(minutes=rng.randint(15, 120))
            inicio = max(previo, _momento(dia, 0, 0))
        else:
            inicio = inicio_el(dia)
        sesion(plan["cliente"], inicio, [p for p, _, _ in plan["items"]], limite=plan["fecha"])

    # Compradores: dos de cada tres usan el probador, y lo hacen antes de parte de
    # sus pedidos
    usan = {c.pk for i, c in enumerate(usuarios["compradores"]) if i % 3 != 2}
    for plan in pedidos:
        de_hoy = plan["fecha"].date() == hoy
        if de_hoy or (not plan["demo"] and plan["cliente"].pk in usan and rng.random() < 0.65):
            antes_de(plan)

    # Visitantes: prueban y no compran
    for visitante in visitantes:
        for _ in range(rng.choice([1, 1, 2])):
            if rng.random() < 0.60:
                dias = rng.randint(1, 182)
            else:
                dias = rng.randint(183, DIAS_HISTORIA)
            sesion(visitante, inicio_el(hoy - datetime.timedelta(days=dias)))
    for visitante in reservados:
        sesion(visitante, _hoy_a_las(rng, ahora))

    # ── Ajustes por período, del más corto al más largo ──
    # Cada uno solo agrega sesiones en los días que no son del período anterior.
    validos = [p for p in pedidos if p["estado"] != Pedido.Estado.RECHAZADO]
    primero = 0
    for ventana in VENTANAS:
        desde = hoy - datetime.timedelta(days=ventana)

        def dia_propio():
            return hoy - datetime.timedelta(days=rng.randint(primero, ventana))

        def usuarios_con_prueba():
            return {c.pk: c for c, _, momento in pruebas if _dia(momento) >= desde}

        # 1) Cada modelo vendido tiene más pruebas que unidades vendidas
        vendidas = Counter()
        for plan in validos:
            if plan["fecha"].date() >= desde:
                for producto, cantidad, _ in plan["items"]:
                    vendidas[producto.pk] += cantidad
        probadas = Counter(p.pk for _, p, momento in pruebas if _dia(momento) >= desde)
        faltan = {
            pk: unidades - probadas[pk] + rng.randint(1, 3)
            for pk, unidades in vendidas.items()
            if unidades >= probadas[pk]
        }
        while faltan:
            # Con usuarios que ya probaron en el período: no altera la conversión
            con_prueba = usuarios_con_prueba()
            cliente = con_prueba[rng.choice(sorted(con_prueba))]
            grupo = sorted(faltan)[:4]
            sesion(cliente, inicio_el(dia_propio()), [por_pk[pk] for pk in grupo])
            for pk in grupo:
                faltan[pk] -= 1
                if not faltan[pk]:
                    del faltan[pk]

        # 2) Conversión VTO creíble
        compraron = {p["cliente"].pk: p for p in validos if p["fecha"].date() >= desde}
        con_prueba = set(usuarios_con_prueba())
        libres = [v for v in visitantes if v.pk not in con_prueba]
        while len(con_prueba & compraron.keys()) > CONVERSION_MAX * len(con_prueba) and libres:
            visitante = libres.pop(rng.randrange(len(libres)))
            sesion(visitante, inicio_el(dia_propio()))
            con_prueba.add(visitante.pk)
        sin_prueba = sorted(compraron.keys() - con_prueba)
        while len(con_prueba & compraron.keys()) < CONVERSION_MIN * len(con_prueba) and sin_prueba:
            pk = sin_prueba.pop()
            antes_de(compraron[pk])
            con_prueba.add(pk)

        primero = ventana + 1
    return pruebas


# ── Fechas de alta ────────────────────────────────────────────────────────────


def _fechar_altas(rng, usuarios, pedidos, pruebas, ahora):
    """Cada cliente se registra antes de su primera actividad."""
    primera = {}
    for cliente, momento in [(p["cliente"], p["fecha"]) for p in pedidos] + [
        (c, momento) for c, _, momento in pruebas
    ]:
        primera[cliente.pk] = min(momento, primera.get(cliente.pk, momento))

    for cliente in [*usuarios["compradores"], *usuarios["visitantes"]]:
        inicio = primera.get(cliente.pk)
        if inicio is None:
            alta = ahora - datetime.timedelta(days=rng.randint(30, DIAS_HISTORIA))
        elif inicio.date() == ahora.date() or rng.random() < 0.6:
            alta = inicio - datetime.timedelta(minutes=rng.randint(3, 40))
            if inicio.date() == ahora.date():
                alta = max(alta, _momento(ahora.date(), 0, 0))
        else:
            alta = inicio - datetime.timedelta(days=rng.randint(1, 12))
        User.objects.filter(pk=cliente.pk).update(date_joined=alta)

    # El cliente de demo es un alta reciente
    cliente = usuarios["cliente"]
    alta = min(primera[cliente.pk], ahora) - datetime.timedelta(days=5)
    User.objects.filter(pk=cliente.pk).update(date_joined=alta)


class Command(BaseCommand):
    help = "Carga datos de ejemplo para el demo. Idempotente."

    def add_arguments(self, parser):
        parser.add_argument(
            "--solo-si-vacio",
            action="store_true",
            help="No hace nada si la base ya tiene productos (lo usa el arranque del contenedor).",
        )

    @transaction.atomic  # un seed a medias no debe contar como "base ya sembrada"
    def handle(self, *args, **options):
        """Orquesta los pasos del seed en orden de dependencias."""
        if options["solo_si_vacio"] and Producto.objects.exists():
            self.stdout.write("La base ya tiene datos: se conservan, no se vuelve a sembrar.")
            return

        self.stdout.write(self.style.MIGRATE_HEADING("Sembrando datos de demo..."))

        usuarios = self._seed_usuarios()
        categorias, productos = self._seed_catalogo()
        self._seed_actividad(usuarios)

        self.stdout.write(self.style.SUCCESS("\n✓ Seed completado"))
        self._print_credentials()

    # ── Usuarios ──────────────────────────────────────────────────────────────

    def _seed_usuarios(self):
        """
        Crea los usuarios de demo con contraseñas conocidas.

        Devuelve un dict con "gerencia", "ventas", "cliente" (los principales),
        "compradores" (clientes con pedidos, sin contar al de demo) y "visitantes"
        (solo usan el probador). La fecha de alta se asigna al final, cuando se
        conoce la primera actividad de cada uno.
        """
        self.stdout.write("  → Usuarios...", ending="")
        result = {}
        created_count = 0

        # Usuarios principales (gerencia, ventas, cliente@optica.demo)
        for data in USUARIOS:
            user, created = User.objects.get_or_create(
                email=data["email"],
                defaults={
                    "username": data["username"],
                    "first_name": data["first_name"],
                    "last_name": data["last_name"],
                    "rol": data["rol"],
                    "is_staff": data["is_staff"],
                    "is_superuser": data["is_superuser"],
                },
            )
            if created:
                user.set_password(data["password"])
                user.save()
                created_count += 1
            result[data["rol"]] = user

        # Un solo hash para todos los clientes: calcular uno por cada uno tarda
        clave = make_password(PASSWORD_CLIENTES)
        rng = random.Random(7)
        nombres = [(n, a) for n in NOMBRES for a in APELLIDOS]
        rng.shuffle(nombres)

        def generados(cantidad):
            datos = []
            for _ in range(cantidad):
                nombre, apellido = nombres.pop()
                usuario = f"{nombre}.{apellido}".lower().translate(str.maketrans("áéíóúñ", "aeioun"))
                datos.append(
                    {
                        "email": f"{usuario}@demo.com",
                        "username": usuario,
                        "first_name": nombre,
                        "last_name": apellido,
                    }
                )
            return datos

        def crear(lista):
            nonlocal created_count
            usuarios = []
            for data in lista:
                user, created = User.objects.get_or_create(
                    email=data["email"],
                    defaults={**data, "rol": "cliente", "password": clave},
                )
                created_count += created
                usuarios.append(user)
            return usuarios

        result["compradores"] = crear(CLIENTES_DEMO + generados(COMPRADORES_EXTRA))
        result["visitantes"] = crear(CLIENTES_VTO_SOLO + generados(VISITANTES_EXTRA))

        total = len(USUARIOS) + len(result["compradores"]) + len(result["visitantes"])
        self.stdout.write(
            self.style.SUCCESS(f" {created_count} nuevos, {total - created_count} ya existían")
        )
        return result

    # ── Catálogo ──────────────────────────────────────────────────────────────

    def _seed_catalogo(self):
        """
        Sincroniza el catálogo de productos con los datos definidos en PRODUCTOS.

        Primero desactiva productos que ya no están en la lista (baja lógica),
        luego crea o actualiza cada producto y sus imágenes de galería.
        Los armazones tienen dos imágenes de galería extra ({slug}_2, {slug}_3)
        para la vista de detalle con selector de ángulo.
        """
        self.stdout.write("  → Categorías y productos...", ending="")
        categorias = {}
        productos = {}
        cat_created = prod_created = 0

        # Desactivar productos de categorías que ya no están en el seed
        Producto.objects.exclude(categoria__nombre__in=list(PRODUCTOS.keys())).filter(
            activo=True
        ).update(activo=False)

        # Desactivar productos dentro de categorías activas que ya no están en el seed
        nombres_actuales = [item["nombre"] for items in PRODUCTOS.values() for item in items]
        Producto.objects.filter(categoria__nombre__in=list(PRODUCTOS.keys())).exclude(
            nombre__in=nombres_actuales
        ).update(activo=False)

        for nombre_cat, items in PRODUCTOS.items():
            cat, created = Categoria.objects.get_or_create(
                nombre=nombre_cat,
                defaults={"descripcion": f"Categoría: {nombre_cat}"},
            )
            if created:
                cat_created += 1
            categorias[nombre_cat] = cat

            for item in items:
                prod, created = Producto.objects.get_or_create(
                    nombre=item["nombre"],
                    marca=item["marca"],
                    defaults={
                        "descripcion": item["descripcion"],
                        "precio": item["precio"],
                        "stock_actual": item["stock_actual"],
                        "stock_minimo": item["stock_minimo"],
                        "categoria": cat,
                        "material": item.get("material", ""),
                        "forma": item.get("forma", ""),
                        "color": item.get("color", ""),
                        "medidas": item.get("medidas", ""),
                        "caracteristicas": item.get("caracteristicas", []),
                        "imagen": item.get("imagen", ""),
                        "imagen_vto": item.get("imagen_vto", ""),
                        "activo": True,
                    },
                )
                if created:
                    prod_created += 1
                else:
                    # Re-aplicar todos los campos del seed (idempotente)
                    campos = (
                        "descripcion",
                        "material",
                        "forma",
                        "imagen",
                        "imagen_vto",
                        "color",
                        "medidas",
                        "caracteristicas",
                    )
                    for campo in campos:
                        default = [] if campo == "caracteristicas" else ""
                        setattr(prod, campo, item.get(campo, default))
                    prod.activo = True
                    prod.save(update_fields=[*campos, "activo"])

                # Galería extra: {slug}_2.png y {slug}_3.png para armazones
                slug = item.get("slug")
                if slug and nombre_cat == "Armazones":
                    prod.imagenes.all().delete()
                    ProductoImagen.objects.create(
                        producto=prod,
                        imagen=f"productos/{slug}_2.png",
                        orden=1,
                    )
                    ProductoImagen.objects.create(
                        producto=prod,
                        imagen=f"productos/{slug}_3.png",
                        orden=2,
                    )

                productos[f"{item['marca']}_{item['nombre']}"] = prod

        self.stdout.write(
            self.style.SUCCESS(f" {cat_created} cats · {prod_created} productos nuevos")
        )
        return categorias, productos

    # ── Actividad: pedidos, pruebas virtuales y altas ────────────────────────

    def _seed_actividad(self, usuarios):
        armazones = list(
            Producto.objects.filter(activo=True, categoria__nombre="Armazones").order_by(
                "marca", "nombre"
            )
        )
        if not armazones:
            self.stdout.write(self.style.WARNING("  → sin armazones, no se generan pedidos"))
            return

        ahora = timezone.localtime()
        pedidos = _planear_pedidos(
            random.Random(42), usuarios["compradores"], usuarios["cliente"], armazones, ahora
        )
        self._crear_pedidos(usuarios, pedidos)

        pruebas = _planear_pruebas(random.Random(77), usuarios, pedidos, armazones, ahora)
        self._crear_pruebas(usuarios, pruebas)

        _fechar_altas(random.Random(11), usuarios, pedidos, pruebas, ahora)

    def _crear_pedidos(self, usuarios, pedidos):
        self.stdout.write("  → Pedidos históricos y recientes...", ending="")
        clientes = [usuarios["cliente"], *usuarios["compradores"], *usuarios["visitantes"]]

        # Idempotencia: borrar y recrear. Los archivos de receta_imagen se borran
        # antes (el delete() de Pedido no toca el storage).
        for pedido in Pedido.objects.filter(usuario__in=clientes).exclude(receta_imagen=""):
            pedido.receta_imagen.delete(save=False)
        Receta.objects.filter(usuario__in=clientes).delete()
        Pedido.objects.filter(usuario__in=clientes).delete()

        # En orden cronológico: el número de pedido crece con la fecha
        for plan in sorted(pedidos, key=lambda p: p["fecha"]):
            receta = None
            if plan["receta"]:
                receta = Receta.objects.create(usuario=plan["cliente"], **plan["receta"])
            con_receta = _lleva_receta(plan)
            pedido = Pedido.objects.create(
                usuario=plan["cliente"],
                fecha=plan["fecha"],
                total=sum(prod.precio * cantidad for prod, cantidad, _ in plan["items"]),
                estado=plan["estado"],
                receta=receta,
                # Sin consentimiento no hay receta: se otorga al confirmar el pedido
                consentimiento_receta_en=plan["fecha"] if con_receta else None,
                motivo_rechazo=plan["motivo"],
                sena_pagada=plan["sena"] is not None,
                sena_pagada_en=plan["sena"],
                finalizado_en=plan["fin"],
            )
            # `fecha` es auto_now_add: se corrige después de crear
            Pedido.objects.filter(pk=pedido.pk).update(fecha=plan["fecha"])
            DetallePedido.objects.bulk_create(
                DetallePedido(
                    pedido=pedido,
                    producto=prod,
                    cantidad=cantidad,
                    precio_unitario=prod.precio,
                    tipo_lente=tipo,
                )
                for prod, cantidad, tipo in plan["items"]
            )
            if plan["imagen"]:
                contenido = _imagen_de_receta(plan["imagen"], receta)
                if contenido:
                    pedido.receta_imagen.save("receta-ejemplo.jpg", contenido, save=False)
                    pedido.save(update_fields=["receta_imagen"])

        self.stdout.write(self.style.SUCCESS(f" {len(pedidos)}"))

    def _crear_pruebas(self, usuarios, pruebas):
        from apps.vto.models import EventoVTO

        self.stdout.write("  → Pruebas virtuales...", ending="")
        clientes = [usuarios["cliente"], *usuarios["compradores"], *usuarios["visitantes"]]
        EventoVTO.objects.filter(usuario__in=clientes).delete()

        pruebas = sorted(pruebas, key=lambda e: e[2])
        eventos = EventoVTO.objects.bulk_create(
            [EventoVTO(usuario=cliente, producto=producto) for cliente, producto, _ in pruebas]
        )
        # auto_now_add pone la fecha actual: se corrige con bulk_update
        for evento, (_, _, momento) in zip(eventos, pruebas):
            evento.timestamp = momento
        EventoVTO.objects.bulk_update(eventos, ["timestamp"], batch_size=500)

        self.stdout.write(self.style.SUCCESS(f" {len(eventos)}"))

    # ── Resumen de credenciales ───────────────────────────────────────────────

    def _print_credentials(self):
        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING("Credenciales de acceso:"))
        rows = [
            ("Gerencia", "gerencia@optica.demo", "Gerencia@123"),
            ("Ventas", "ventas@optica.demo", "Ventas@123"),
            ("Cliente", "cliente@optica.demo", "Cliente@123"),
        ]
        for rol, email, pwd in rows:
            self.stdout.write(f"  [{rol:8s}]  {email}  /  {pwd}")
