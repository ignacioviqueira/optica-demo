"""
Comando `python manage.py seed_demo` — carga el conjunto de datos de demostración.

Genera un estado inicial rico para mostrar todas las funcionalidades del sistema
sin necesidad de carga manual de datos.  Es completamente idempotente: se puede
correr múltiples veces sin duplicar registros; las entidades que ya existen se
omiten (get_or_create) o se borran y recrean (pedidos y eventos VTO).

Qué genera:
  - 3 usuarios principales (gerencia, ventas, cliente) con contraseñas conocidas.
  - 13 clientes adicionales con pedidos históricos y 10 clientes VTO-solo.
  - 30+ armazones de marcas reales con imágenes y datos de VTO.
  - 120 pedidos históricos en los últimos 12 meses (distribución realista:
    60 % en los 6 meses recientes, máximo 3 pedidos por día, sin domingos).
  - 8 pedidos activos recientes en diferentes estados para el panel operativo.
  - 300 eventos de prueba virtual (VTO) con distribución por popularidad de marca.

Por qué esta distribución:
  El dashboard necesita datos suficientes para mostrar tendencias en los gráficos
  y métricas de conversión VTO no triviales.  Los pedidos activos cubren todos los
  estados de la máquina para que la demo pueda recorrer el flujo completo.
"""

import datetime
import random
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files import File
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import F
from django.utils import timezone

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

# Clientes que solo usan VTO (sin pedidos) — para que la tasa de conversión sea < 100%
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

MOTIVOS_RECHAZO = [
    "Receta ilegible",
    "Cliente no retiró en el plazo indicado",
    "Datos de receta incompletos",
    "Stock del armazón sin reposición",
    "Receta vencida (más de 1 año de antigüedad)",
]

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
        """Orquesta los cuatro pasos del seed en orden de dependencias."""
        if options["solo_si_vacio"] and Producto.objects.exists():
            self.stdout.write("La base ya tiene datos: se conservan, no se vuelve a sembrar.")
            return

        self.stdout.write(self.style.MIGRATE_HEADING("Sembrando datos de demo..."))

        usuarios = self._seed_usuarios()
        categorias, productos = self._seed_catalogo()
        self._seed_pedidos(usuarios["clientes_pedidos"], productos, usuarios["cliente"])
        self._seed_eventos_vto(usuarios["clientes_vto"])

        self.stdout.write(self.style.SUCCESS("\n✓ Seed completado"))
        self._print_credentials()

    # ── Usuarios ──────────────────────────────────────────────────────────────

    def _seed_usuarios(self):
        """
        Crea los usuarios de demo con contraseñas conocidas.

        Devuelve un dict con:
          - result["gerencia"], result["ventas"], result["cliente"]: usuarios principales.
          - result["clientes_pedidos"]: lista de todos los clientes que hacen pedidos.
          - result["clientes_vto"]: lista de todos los clientes que usan el VTO
            (incluye pedidos + VTO-solo, para que la tasa de conversión sea < 100 %).

        CLIENTES_VTO_SOLO existe para que el dashboard muestre una tasa de conversión
        realista: no todos los que prueban el VTO terminan comprando.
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

        # Clientes demo adicionales (pedidos) + clientes VTO-solo
        for data in CLIENTES_DEMO + CLIENTES_VTO_SOLO:
            user, created = User.objects.get_or_create(
                email=data["email"],
                defaults={
                    "username": data["username"],
                    "first_name": data["first_name"],
                    "last_name": data["last_name"],
                    "rol": "cliente",
                    "is_staff": False,
                    "is_superuser": False,
                },
            )
            if created:
                user.set_password("Demo@1234")
                user.save()
                created_count += 1

        emails_pedidos = {"cliente@optica.demo"} | {u["email"] for u in CLIENTES_DEMO}
        emails_vto_solo = {u["email"] for u in CLIENTES_VTO_SOLO}
        result["clientes_pedidos"] = list(User.objects.filter(email__in=emails_pedidos))
        result["clientes_vto"] = list(
            User.objects.filter(email__in=emails_pedidos | emails_vto_solo)
        )

        total = len(USUARIOS) + len(CLIENTES_DEMO) + len(CLIENTES_VTO_SOLO)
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

    # ── Pedidos + Recetas ─────────────────────────────────────────────────────

    def _seed_pedidos(self, todos_clientes, productos, cliente_demo):
        """
        Genera el histórico de pedidos y los 8 pedidos activos para el panel operativo.

        Bloque A — 120 pedidos históricos (últimos 12 meses):
          - 60 % en los últimos 6 meses para simular crecimiento reciente.
          - Máximo 3 pedidos por día para evitar picos artificiales en el gráfico.
          - Sin domingos (la óptica no opera ese día).
          - 60 % con receta, el resto de armazón solo; 85 % terminan ENTREGADO.
          - Semilla RNG fija (42) para reproducibilidad entre corridas de seed.

        Bloque B — 7 pedidos activos recientes, uno por cada combinación relevante
          de estado × con/sin receta, para que el panel operativo muestre acciones
          en todos los estados posibles durante la demo.

        Bloque B2 — 1 pedido de demo dedicado (cliente@optica.demo): pendiente de
          validación, CON_RECETA, con datos OD/OI + imagen de receta + consentimiento,
          y sin seña pagada. Es el "plan B" del guión de demo: si no da el tiempo de
          crear el pedido en vivo, este ya existe para mostrar la validación de Ventas.

        Bloques C y D — Backfill de coherencia:
          C: asigna tipo_lente según si el pedido tiene receta o no.
          D: marca sena_pagada=True para los pedidos con receta ya en fabricación
             o entregados (simula que la seña fue cobrada antes de enviar a laboratorio).
        """
        self.stdout.write("  → Pedidos históricos y activos...", ending="")

        # Idempotencia: borrar y recrear todos los pedidos/recetas de clientes demo.
        # Primero se borran los archivos de receta_imagen (el delete() de Pedido no
        # toca el storage) para no acumular copias huérfanas de receta-ejemplo.jpg
        # en corridas repetidas del seed.
        for pedido in Pedido.objects.filter(usuario__in=todos_clientes).exclude(receta_imagen=""):
            pedido.receta_imagen.delete(save=False)
        Receta.objects.filter(usuario__in=todos_clientes).delete()
        Pedido.objects.filter(usuario__in=todos_clientes).delete()

        rng = random.Random(42)
        today = timezone.now().date()

        # Armazones activos con pesos por popularidad de marca
        armazones = list(
            Producto.objects.filter(activo=True, categoria__nombre="Armazones").select_related(
                "categoria"
            )
        )
        if not armazones:
            self.stdout.write(self.style.WARNING(" sin armazones, se omiten"))
            return

        pesos = [BRAND_WEIGHTS.get(p.marca, 4) for p in armazones]

        # Valores válidos para prescripciones ópticas
        esferas = [Decimal("0.25") * i for i in range(-32, 17)]  # -8.00..+4.00
        cilindros = [Decimal("0.25") * i for i in range(-16, 1)]  # -4.00..0.00
        dnps = [Decimal("0.5") * i for i in range(116, 141)]  # 58.0..70.0

        def pick_items():
            r = rng.random()
            n = 1 if r < 0.73 else (2 if r < 0.93 else 3)
            picked, seen = [], set()
            for p in rng.choices(armazones, weights=pesos, k=n):
                if p.pk not in seen:
                    seen.add(p.pk)
                    picked.append((p, 2 if rng.random() < 0.08 else 1))
            return picked or [(rng.choice(armazones), 1)]

        def make_receta(cliente, ref_date):
            fecha_em = ref_date - datetime.timedelta(days=rng.randint(30, 365))
            return Receta.objects.create(
                usuario=cliente,
                esfera_od=rng.choice(esferas),
                cilindro_od=rng.choice(cilindros),
                eje_od=rng.randint(0, 180),
                esfera_oi=rng.choice(esferas),
                cilindro_oi=rng.choice(cilindros),
                eje_oi=rng.randint(0, 180),
                dnp=rng.choice(dnps),
                fecha_emision=fecha_em,
            )

        def create_pedido(cliente, dt, items, estado, motivo="", receta=None):
            total = sum(p.precio * qty for p, qty in items)
            pedido = Pedido.objects.create(
                usuario=cliente,
                total=total,
                estado=estado,
                receta=receta,
                motivo_rechazo=motivo,
            )
            Pedido.objects.filter(pk=pedido.pk).update(fecha=dt)
            for prod, qty in items:
                DetallePedido.objects.create(
                    pedido=pedido,
                    producto=prod,
                    cantidad=qty,
                    precio_unitario=prod.precio,
                )

        # ── A) ~120 pedidos históricos (últimos 12 meses) ─────────────────────
        # 60 % de fechas en los últimos 6 meses (mayor densidad reciente)
        hist_dates = []
        date_counts: dict = {}
        while len(hist_dates) < 120:
            days_back = rng.randint(2, 182) if rng.random() < 0.60 else rng.randint(183, 364)
            d = today - datetime.timedelta(days=days_back)
            if d.weekday() == 6:  # sin domingos
                continue
            n = date_counts.get(d, 0)
            if n >= 3:
                continue
            date_counts[d] = n + 1
            hist_dates.append(d)
        hist_dates.sort()

        for d in hist_dates:
            cliente = rng.choice(todos_clientes)
            hour = rng.randint(9, 18)
            minute = rng.randint(0, 59)
            dt = timezone.make_aware(datetime.datetime(d.year, d.month, d.day, hour, minute))
            items = pick_items()
            estado = Pedido.Estado.ENTREGADO if rng.random() < 0.85 else Pedido.Estado.RECHAZADO
            motivo = "" if estado == Pedido.Estado.ENTREGADO else rng.choice(MOTIVOS_RECHAZO)
            receta = make_receta(cliente, d) if rng.random() < 0.60 else None
            create_pedido(cliente, dt, items, estado, motivo, receta)

        # ── B) 7 pedidos activos recientes (últimos 10 días) ──────────────────
        activos = [
            (Pedido.Estado.PENDIENTE_VALIDACION, 3, False),
            (Pedido.Estado.EN_PROCESO, 5, True),
            (Pedido.Estado.EN_PROCESO, 6, False),
            (Pedido.Estado.LISTO_RETIRAR, 2, True),
            (Pedido.Estado.LISTO_RETIRAR, 4, False),
            (Pedido.Estado.ENTREGADO, 7, False),
            (Pedido.Estado.ENTREGADO, 9, True),
        ]
        for estado, days_ago, con_receta in activos:
            d = today - datetime.timedelta(days=days_ago)
            dt = timezone.make_aware(
                datetime.datetime(d.year, d.month, d.day, rng.randint(9, 18), rng.randint(0, 59))
            )
            cliente = rng.choice(todos_clientes)
            items = pick_items()
            receta = make_receta(cliente, d) if con_receta else None
            create_pedido(cliente, dt, items, estado, receta=receta)

        # ── B2) Pedido de demo dedicado — ver docstring del método ────────────
        d_demo = today - datetime.timedelta(days=2)
        dt_demo = timezone.make_aware(datetime.datetime(d_demo.year, d_demo.month, d_demo.day, 11, 15))
        receta_demo = Receta.objects.create(
            usuario=cliente_demo,
            esfera_od=Decimal("-2.50"),
            cilindro_od=Decimal("-0.75"),
            eje_od=170,
            esfera_oi=Decimal("-2.25"),
            cilindro_oi=Decimal("-0.50"),
            eje_oi=175,
            dnp=Decimal("64.00"),
            fecha_emision=datetime.date(2026, 1, 15),
        )
        items_demo = pick_items()
        create_pedido(
            cliente_demo, dt_demo, items_demo, Pedido.Estado.PENDIENTE_VALIDACION, receta=receta_demo
        )
        pedido_demo = Pedido.objects.filter(usuario=cliente_demo, receta=receta_demo).first()

        receta_img_path = settings.BASE_DIR / "docs" / "demo" / "receta-ejemplo.jpg"
        if pedido_demo and receta_img_path.exists():
            with open(receta_img_path, "rb") as fh:
                pedido_demo.receta_imagen.save("receta-ejemplo.jpg", File(fh), save=False)
            pedido_demo.save(update_fields=["receta_imagen"])

        total_creados = len(hist_dates) + len(activos) + 1
        self.stdout.write(
            self.style.SUCCESS(
                f" {total_creados} ({len(hist_dates)} históricos + {len(activos)} activos"
                " + 1 demo dedicado)"
            )
        )

        # ── C) Backfill tipo_lente ────────────────────────────────────────────
        # Los pedidos con receta son CON_RECETA y, al igual que en el checkout real,
        # requieren consentimiento: se registra con la misma fecha que el pedido
        # (coherencia del seed: no puede haber receta sin consentimiento otorgado).
        Pedido.objects.filter(usuario__in=todos_clientes, receta__isnull=False).update(
            tipo_lente=Pedido.TipoLente.CON_RECETA,
            consentimiento_receta_en=F("fecha"),
        )

        sin_receta_ids = list(
            Pedido.objects.filter(usuario__in=todos_clientes, receta__isnull=True)
            .order_by()
            .values_list("pk", flat=True)
        )
        tipos_dist = [
            (Pedido.TipoLente.FILTRO_AZUL, 0.40),
            (Pedido.TipoLente.DESCANSO, 0.25),
            (Pedido.TipoLente.RECAMBIO, 0.20),
            (Pedido.TipoLente.NEUTRO, 0.15),
        ]
        rng_tl = random.Random(43)
        rng_tl.shuffle(sin_receta_ids)
        n_sr = len(sin_receta_ids)
        offset_tl = 0
        for tipo, frac in tipos_dist[:-1]:
            chunk_size = round(n_sr * frac)
            chunk = sin_receta_ids[offset_tl : offset_tl + chunk_size]
            if chunk:
                Pedido.objects.filter(pk__in=chunk).update(tipo_lente=tipo)
            offset_tl += chunk_size
        resto_tl = sin_receta_ids[offset_tl:]
        if resto_tl:
            Pedido.objects.filter(pk__in=resto_tl).update(tipo_lente=tipos_dist[-1][0])

        # ── D) Backfill sena_pagada ───────────────────────────────────────────
        # Pedidos con receta ya en fabricación/entregados → seña pagada
        estados_fabricados = [
            Pedido.Estado.EN_PROCESO,
            Pedido.Estado.LISTO_RETIRAR,
            Pedido.Estado.ENTREGADO,
        ]
        Pedido.objects.filter(
            usuario__in=todos_clientes,
            tipo_lente=Pedido.TipoLente.CON_RECETA,
            estado__in=estados_fabricados,
        ).update(sena_pagada=True, sena_pagada_en=timezone.now())
        # Pedidos con receta pendientes → sena_pagada=False (por defecto)
        # Esto permite demostrar el flujo "Registrar seña → Validar" en la defensa.

        # ── E) Backfill finalizado_en ─────────────────────────────────────────
        # Referencia para la retención de recetas (comando purgar_recetas): en el
        # seed, un pedido ENTREGADO/RECHAZADO queda en ese estado final el mismo día
        # en que se creó (no hay transición intermedia simulada), así que
        # finalizado_en = fecha.
        Pedido.objects.filter(
            usuario__in=todos_clientes,
            estado__in=[Pedido.Estado.ENTREGADO, Pedido.Estado.RECHAZADO],
        ).update(finalizado_en=F("fecha"))

    # ── Eventos VTO ──────────────────────────────────────────────────────────

    def _seed_eventos_vto(self, vto_clientes):
        """
        Genera 300 eventos de prueba virtual para las métricas del dashboard (HU-13).

        Los armazones se seleccionan con pesos por popularidad de marca (BRAND_WEIGHTS),
        y los de marcas premium (Ray-Ban, Oakley, Gucci, Tom Ford) tienen el doble de
        peso en el VTO porque son los que se prueban más aunque no siempre se compran.

        Los timestamps se asignan con bulk_update después del bulk_create porque
        auto_now_add impide pasar el campo en la creación.  Se usa una semilla fija (77)
        para que el gráfico de pruebas VTO sea reproducible entre corridas.
        """
        from apps.vto.models import EventoVTO

        self.stdout.write("  → Eventos VTO...", ending="")

        # Idempotencia: borra y recrea
        EventoVTO.objects.filter(usuario__in=vto_clientes).delete()

        rng = random.Random(77)
        today = timezone.now().date()

        armazones = list(
            Producto.objects.filter(activo=True, categoria__nombre="Armazones").select_related(
                "categoria"
            )
        )
        if not armazones:
            self.stdout.write(self.style.WARNING(" sin armazones"))
            return

        _VTO_BOOST = {"Ray-Ban", "Oakley", "Gucci", "Tom Ford"}
        pesos_vto = [
            BRAND_WEIGHTS.get(p.marca, 4) * (2 if p.marca in _VTO_BOOST else 1) for p in armazones
        ]

        # Pre-generar specs (usuario, producto, datetime)
        specs = []
        for _ in range(300):
            cliente = rng.choice(vto_clientes)
            prod = rng.choices(armazones, weights=pesos_vto, k=1)[0]
            days_back = rng.randint(1, 182) if rng.random() < 0.62 else rng.randint(183, 364)
            d = today - datetime.timedelta(days=days_back)
            dt = timezone.make_aware(
                datetime.datetime(d.year, d.month, d.day, rng.randint(9, 22), rng.randint(0, 59))
            )
            specs.append((cliente, prod, dt))

        # Bulk create (auto_now_add pone timestamp actual — lo sobreescribimos)
        events = EventoVTO.objects.bulk_create(
            [EventoVTO(usuario=c, producto=p) for c, p, _ in specs]
        )
        # Override timestamps con bulk_update (saltea auto_now_add)
        for ev, (_, _, dt) in zip(events, specs):
            ev.timestamp = dt
        EventoVTO.objects.bulk_update(events, ["timestamp"])

        self.stdout.write(self.style.SUCCESS(f" {len(events)} eventos"))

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
