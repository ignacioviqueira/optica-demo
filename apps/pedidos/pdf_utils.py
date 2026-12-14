"""
Generación de la Orden de Trabajo Técnica (HU-11).
Usa reportlab para el PDF y qrcode+Pillow para el código QR.
"""

import io

import qrcode
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    HRFlowable,
    Image,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from apps.inventario.templatetags.inventario_extras import precio_ar


def _qr_image(data: str, size: int = 110) -> Image:
    """
    Genera un código QR como objeto Image de ReportLab listo para insertar en el PDF.

    ERROR_CORRECT_M (15 % de redundancia) tolera pequeños daños o suciedad en la
    impresión sin perder el dato codificado.
    """
    qr = qrcode.QRCode(
        version=1, box_size=3, border=2, error_correction=qrcode.constants.ERROR_CORRECT_M
    )
    qr.add_data(data)
    qr.make(fit=True)
    pil_img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    pil_img.save(buf, format="PNG")
    buf.seek(0)
    return Image(buf, width=size, height=size)


def _con_coma(valor, formato: str = "") -> str:
    """Decimal con coma, como lo muestra el resto del sistema."""
    return format(valor, formato).replace(".", ",")


def generar_orden_trabajo(
    pedido, pedido_url: str, receta_imagen_url: str | None = None
) -> bytes:
    """
    Genera el PDF de la Orden de Trabajo Técnica para un Pedido (HU-11).

    El PDF contiene:
      - Encabezado con número de pedido, fecha y QR para abrirlo en el sistema.
      - Datos del cliente.
      - Tabla de productos con medidas del armazón, precios unitarios y total.
      - Tabla de prescripción óptica (OD, OI, DNP) si está digitalizada. Si no,
        según el caso: receta anonimizada, tipo de lente que no la requiere,
        enlace a la imagen o aviso de receta faltante.
      - Control de taller: renglones para completar a mano (armado y control final).
      - Líneas de firma para técnico y control de calidad.

    El QR codifica solo `pedido_url`, la URL absoluta del detalle en el panel
    operativo: no lleva datos personales y abrirla exige sesión de Ventas o Gerencia.

    Devuelve los bytes del PDF listo para servir como HttpResponse.
    """
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=2 * cm,
        rightMargin=2 * cm,
        topMargin=1.5 * cm,
        bottomMargin=1.5 * cm,
        title=f"Orden de trabajo #{pedido.pk:05d}",
    )

    styles = getSampleStyleSheet()
    h1 = ParagraphStyle(
        "h1", parent=styles["Heading1"], alignment=TA_CENTER, fontSize=18, spaceAfter=4
    )
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], fontSize=13, spaceBefore=12, spaceAfter=4)
    body = ParagraphStyle("body", parent=styles["Normal"], fontSize=10, leading=14)
    center = ParagraphStyle("center", parent=styles["Normal"], alignment=TA_CENTER, fontSize=9)
    label = ParagraphStyle(
        "label", parent=styles["Normal"], fontSize=9, textColor=colors.HexColor("#555555")
    )

    elements = []

    # ── Encabezado ───────────────────────────────────────────────────────────
    elements.append(Paragraph("ÓPTICA DEMO", h1))
    elements.append(
        Paragraph(
            "ORDEN DE TRABAJO TÉCNICA",
            ParagraphStyle(
                "sub",
                parent=styles["Normal"],
                alignment=TA_CENTER,
                fontSize=12,
                textColor=colors.HexColor("#1a73e8"),
                spaceBefore=0,
                spaceAfter=8,
            ),
        )
    )
    elements.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#1a73e8")))
    elements.append(Spacer(1, 0.3 * cm))

    # Número de pedido + QR en la misma fila
    from django.utils.timezone import localtime

    fecha_str = localtime(pedido.fecha).strftime("%d/%m/%Y %H:%M")
    qr_img = _qr_image(pedido_url, size=76)

    leyenda = Paragraph(
        "Escaneá para abrir el pedido en el sistema (requiere sesión de Ventas o Gerencia).",
        ParagraphStyle("qr", parent=center, fontSize=7, leading=8.5),
    )
    datos = [
        Paragraph(f"<b>N° de Pedido:</b> #{pedido.pk:05d}", body),
        Paragraph(f"<b>Fecha:</b> {fecha_str}", body),
        Paragraph(f"<b>Estado:</b> {pedido.get_estado_display()}", body),
    ]
    header_data = [[datos, [qr_img, leyenda]]]
    header_tbl = Table(header_data, colWidths=[11.5 * cm, 5 * cm])
    header_tbl.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ALIGN", (1, 0), (1, 0), "CENTER"),
            ]
        )
    )
    elements.append(header_tbl)
    elements.append(Spacer(1, 0.3 * cm))
    elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.grey))
    elements.append(Spacer(1, 0.2 * cm))

    # ── Datos del cliente ────────────────────────────────────────────────────
    elements.append(Paragraph("DATOS DEL CLIENTE", h2))
    cliente = pedido.usuario
    nombre = cliente.get_full_name() or "—"
    cliente_data = [
        [Paragraph("<b>Nombre:</b>", label), Paragraph(nombre, body)],
        [Paragraph("<b>Email:</b>", label), Paragraph(cliente.email, body)],
    ]
    tbl = Table(cliente_data, colWidths=[3.5 * cm, 13 * cm])
    tbl.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    elements.append(tbl)

    # ── Productos ────────────────────────────────────────────────────────────
    elements.append(Spacer(1, 0.3 * cm))
    elements.append(Paragraph("PRODUCTOS", h2))

    prod_header = [
        Paragraph("<b>Producto</b>", label),
        Paragraph("<b>Marca</b>", label),
        Paragraph("<b>Medidas</b>", label),
        Paragraph("<b>Cant.</b>", label),
        Paragraph("<b>P. Unit.</b>", label),
        Paragraph("<b>Subtotal</b>", label),
    ]
    prod_rows = [prod_header]
    for d in pedido.detalles.all():
        prod_rows.append(
            [
                Paragraph(
                    d.producto.nombre
                    + (
                        f"<br/><font size='7.5'>Lente: {d.get_tipo_lente_display()}</font>"
                        if d.tipo_lente
                        else ""
                    ),
                    body,
                ),
                Paragraph(d.producto.marca, body),
                Paragraph(d.producto.medidas or "—", body),
                Paragraph(str(d.cantidad), body),
                Paragraph(f"${precio_ar(d.precio_unitario)}", body),
                Paragraph(f"${precio_ar(d.subtotal)}", body),
            ]
        )
    # Total row
    prod_rows.append(
        [
            Paragraph("", body),
            Paragraph("", body),
            Paragraph("", body),
            Paragraph("", body),
            Paragraph("<b>TOTAL:</b>", ParagraphStyle("bold_right", parent=body, alignment=2)),
            Paragraph(f"<b>${precio_ar(pedido.total)}</b>", body),
        ]
    )

    prod_tbl = Table(prod_rows, colWidths=[3.7 * cm, 2.2 * cm, 3.9 * cm, 1.3 * cm, 2.7 * cm, 2.7 * cm])
    prod_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8f0fe")),
                ("GRID", (0, 0), (-1, -2), 0.4, colors.HexColor("#cccccc")),
                ("LINEABOVE", (0, -1), (-1, -1), 1, colors.HexColor("#1a73e8")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, colors.HexColor("#f8f9fa")]),
            ]
        )
    )
    elements.append(prod_tbl)

    # ── Prescripción / Receta ────────────────────────────────────────────────
    elements.append(Spacer(1, 0.3 * cm))
    elements.append(Paragraph("PRESCRIPCIÓN ÓPTICA", h2))

    receta = pedido.receta
    if receta:
        rx_header = [
            Paragraph("<b></b>", label),
            Paragraph("<b>Esfera</b>", label),
            Paragraph("<b>Cilindro</b>", label),
            Paragraph("<b>Eje</b>", label),
        ]
        rx_data = [
            rx_header,
            [
                Paragraph("<b>OD</b>", body),
                Paragraph(f"{_con_coma(receta.esfera_od, '+.2f')} D", body),
                Paragraph(f"{_con_coma(receta.cilindro_od, '+.2f')} D", body),
                Paragraph(f"{receta.eje_od}°", body),
            ],
        ]
        if receta.tiene_oi:
            rx_data.append(
                [
                    Paragraph("<b>OI</b>", body),
                    Paragraph(f"{_con_coma(receta.esfera_oi, '+.2f')} D", body),
                    Paragraph(f"{_con_coma(receta.cilindro_oi, '+.2f')} D", body),
                    Paragraph(f"{receta.eje_oi}°", body),
                ]
            )
        rx_data.append(
            [
                Paragraph("DNP", body),
                Paragraph(f"{_con_coma(receta.dnp)} mm", body),
                Paragraph("Fecha emis.", body),
                Paragraph(receta.fecha_emision.strftime("%d/%m/%Y"), body),
            ]
        )

        rx_tbl = Table(rx_data, colWidths=[2.5 * cm, 4.3 * cm, 4.3 * cm, 5.4 * cm])
        rx_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8f0fe")),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cccccc")),
                    (
                        "ROWBACKGROUNDS",
                        (0, 1),
                        (-1, -1),
                        [colors.white, colors.HexColor("#f8f9fa")],
                    ),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ]
            )
        )
        elements.append(rx_tbl)
    elif pedido.receta_anonimizada_en:
        elements.append(Paragraph("Receta anonimizada por política de retención.", body))
    elif receta_imagen_url:
        elements.append(
            Paragraph(
                f"Receta adjunta como imagen. Ver en el sistema (requiere acceso autorizado): "
                f"{receta_imagen_url}",
                ParagraphStyle("warn", parent=body, textColor=colors.HexColor("#1a73e8")),
            )
        )
    elif pedido.requiere_receta:
        elements.append(
            Paragraph(
                "ATENCION: Receta no digitalizada. Adjuntar receta fisica al pedido.",
                ParagraphStyle("warn", parent=body, textColor=colors.HexColor("#c0392b")),
            )
        )
    elif not pedido.tipos_lente:  # sin tipo de lente cargado: mismo texto que el detalle
        elements.append(Paragraph("El cliente no adjuntó receta.", body))
    for nota in pedido.notas_sin_receta:
        elements.append(Paragraph(nota, body))

    # ── Control de taller ────────────────────────────────────────────────────
    casillas = "[&nbsp;&nbsp;&nbsp;] OK &nbsp;&nbsp;&nbsp; [&nbsp;&nbsp;&nbsp;] Observado"
    control_tbl = Table(
        [
            [Paragraph("<b>Armado por:</b>", body), ""],
            [Paragraph("<b>Fecha de armado:</b>", body), ""],
            [Paragraph("<b>Control final:</b>", body), Paragraph(casillas, body)],
            [Paragraph("<b>Observaciones:</b>", body), ""],
            ["", ""],
        ],
        colWidths=[3.8 * cm, 12.7 * cm],
        rowHeights=[0.65 * cm] * 5,
    )
    control_tbl.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
                # Renglones para escribir: "Control final" lleva casillas en su lugar
                ("LINEBELOW", (1, 0), (1, 1), 0.5, colors.grey),
                ("LINEBELOW", (1, 3), (1, 3), 0.5, colors.grey),
                ("LINEBELOW", (0, 4), (-1, -1), 0.5, colors.grey),
            ]
        )
    )
    # ── Firma ────────────────────────────────────────────────────────────────
    firma_data = [
        [
            Paragraph("_______________________", center),
            Paragraph("_______________________", center),
        ],
        [
            Paragraph("Técnico Óptico", center),
            Paragraph("Control de Calidad", center),
        ],
    ]
    firma_tbl = Table(firma_data, colWidths=[8.25 * cm, 8.25 * cm])
    # Ni el título ni las firmas pueden quedar solos en otra página
    elements.append(
        KeepTogether(
            [
                Paragraph("CONTROL DE TALLER (completar a mano)", h2),
                control_tbl,
                Spacer(1, 0.6 * cm),
                firma_tbl,
            ]
        )
    )

    doc.build(elements)
    buf.seek(0)
    return buf.read()
