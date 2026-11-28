"""Genera informes IPF/IFF con una estructura cercana a los modelos adjuntos."""

from datetime import datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
import re
from zoneinfo import ZoneInfo

import requests
from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from PIL import Image, ImageOps

from photos import signed_url, validate_image


ZONA_PERU = ZoneInfo("America/Lima")
MAX_FOTO_BYTES = 10 * 1024 * 1024
ANCHO_TABLAS_CM = 15.5  # Todas las tablas del cuerpo alineadas con DESCRIPCIÓN


def texto(valor):
    return "" if valor is None else str(valor)


def fecha_local(valor):
    return datetime.fromisoformat(
        valor.replace("Z", "+00:00")
    ).astimezone(ZONA_PERU)


def potencia_texto(valor):
    """Formatea MW sin añadir ceros que la persona no digitó."""
    if valor is None:
        return ""
    numero = Decimal(str(valor))
    if not numero.is_finite():
        raise ValueError("El informe contiene una potencia no válida.")
    return format(numero.normalize(), "f")


def agregar_parrafo_etiqueta(
    documento,
    etiqueta,
    valor="",
    *,
    espacio_antes=6,
    tamano=11,
):
    parrafo = documento.add_paragraph(style="Body Text")
    parrafo.paragraph_format.space_before = Pt(espacio_antes)
    parrafo.paragraph_format.space_after = Pt(4)
    parrafo.paragraph_format.line_spacing = 1.15
    parrafo.paragraph_format.keep_with_next = True
    parrafo.paragraph_format.tab_stops.add_tab_stop(
        Cm(5.0), WD_TAB_ALIGNMENT.LEFT
    )
    parrafo.paragraph_format.tab_stops.add_tab_stop(
        Cm(5.5), WD_TAB_ALIGNMENT.LEFT
    )
    # Left alignment avoids stretched spaces; fixed tab stops align every
    # colon and every value in the same vertical column.
    parrafo.alignment = WD_ALIGN_PARAGRAPH.LEFT
    parrafo.add_run(etiqueta).bold = True
    if valor:
        parrafo.add_run("\t:\t" + texto(valor))
    else:
        parrafo.add_run("\t:")
    for run in parrafo.runs:
        run.font.name = "Arial"
        run.font.size = Pt(tamano)
    return parrafo



def agregar_datos_generales(documento, campos):
    """Campos generales en columnas fijas, sin bordes y con valores alineados."""
    tabla = documento.add_table(rows=len(campos), cols=3)
    tabla.autofit = False
    tabla.alignment = WD_TABLE_ALIGNMENT.LEFT
    anchos = [Cm(5.25), Cm(0.45), Cm(10.75)]
    for columna, ancho in zip(tabla.columns, anchos):
        columna.width = ancho

    propiedades = tabla._tbl.tblPr
    bordes = OxmlElement("w:tblBorders")
    for lado in ("top", "left", "bottom", "right", "insideH", "insideV"):
        nodo = OxmlElement(f"w:{lado}")
        nodo.set(qn("w:val"), "nil")
        bordes.append(nodo)
    propiedades.append(bordes)

    for fila, (etiqueta, valor) in zip(tabla.rows, campos):
        for celda, ancho in zip(fila.cells, anchos):
            celda.width = ancho
            celda.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            margenes = OxmlElement("w:tcMar")
            for lado, medida in (("top", "35"), ("bottom", "35"), ("start", "0"), ("end", "0")):
                nodo = OxmlElement(f"w:{lado}")
                nodo.set(qn("w:w"), medida)
                nodo.set(qn("w:type"), "dxa")
                margenes.append(nodo)
            celda._tc.get_or_add_tcPr().append(margenes)

        p1, p2, p3 = (celda.paragraphs[0] for celda in fila.cells)
        for parrafo in (p1, p2, p3):
            parrafo.alignment = WD_ALIGN_PARAGRAPH.LEFT
            parrafo.paragraph_format.space_before = Pt(0)
            parrafo.paragraph_format.space_after = Pt(0)
            parrafo.paragraph_format.line_spacing = 1.0
        p1.add_run(etiqueta).bold = True
        p2.add_run(":")
        p3.add_run(texto(valor))
        for parrafo in (p1, p2, p3):
            for run in parrafo.runs:
                run.font.name = "Arial"
                run.font.size = Pt(10.5)

    espacio = documento.add_paragraph()
    espacio.paragraph_format.space_before = Pt(0)
    espacio.paragraph_format.space_after = Pt(5)
    espacio.paragraph_format.line_spacing = 1.0


def agregar_titulo_seccion(documento, titulo, espacio_antes=8):
    parrafo = documento.add_paragraph()
    parrafo.paragraph_format.space_before = Pt(espacio_antes)
    parrafo.paragraph_format.space_after = Pt(4)
    parrafo.paragraph_format.keep_with_next = True
    parrafo.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = parrafo.add_run(titulo)
    run.bold = True
    run.font.name = "Arial"
    run.font.size = Pt(10.5)
    return parrafo

def aplicar_ancho(tabla, anchos_cm):
    tabla.autofit = False
    # Mismo eje izquierdo y derecho para todas las tablas del cuerpo.
    tabla.alignment = WD_TABLE_ALIGNMENT.LEFT
    for columna, ancho in zip(tabla.columns, anchos_cm):
        columna.width = Cm(ancho)
    for fila in tabla.rows:
        for celda, ancho in zip(fila.cells, anchos_cm):
            celda.width = Cm(ancho)
            celda.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER


def estilo_celda(celda, *, negrita=False, fuente="Arial", tamano=9, centrado=False):
    propiedades = celda._tc.get_or_add_tcPr()
    margenes = propiedades.first_child_found_in("w:tcMar")
    if margenes is None:
        margenes = OxmlElement("w:tcMar")
        propiedades.append(margenes)
    for lado, valor in (("top", "90"), ("bottom", "90"), ("start", "90"), ("end", "90")):
        nodo = margenes.find(qn(f"w:{lado}"))
        if nodo is None:
            nodo = OxmlElement(f"w:{lado}")
            margenes.append(nodo)
        nodo.set(qn("w:w"), valor)
        nodo.set(qn("w:type"), "dxa")

    for parrafo in celda.paragraphs:
        if centrado:
            parrafo.alignment = WD_ALIGN_PARAGRAPH.CENTER
        parrafo.paragraph_format.space_after = Pt(0)
        parrafo.paragraph_format.line_spacing = 1.15
        for run in parrafo.runs:
            run.font.name = fuente
            run.font.size = Pt(tamano)
            run.bold = negrita


def tabla_con_encabezados(documento, encabezados, anchos_cm, *, fuente="Arial", tamano=9):
    tabla = documento.add_table(rows=1, cols=len(encabezados))
    tabla.style = "Table Grid"
    aplicar_ancho(tabla, anchos_cm)
    for celda, encabezado in zip(tabla.rows[0].cells, encabezados):
        celda.text = encabezado
        estilo_celda(
            celda,
            negrita=True,
            fuente=fuente,
            tamano=tamano,
            centrado=True,
        )
    return tabla


def agregar_fila(
    tabla,
    valores,
    *,
    fuente="Arial",
    tamano=9,
    primera_centrada=False,
    todas_centradas=False,
):
    celdas = tabla.add_row().cells
    for indice, (celda, valor) in enumerate(zip(celdas, valores)):
        celda.text = texto(valor)
        estilo_celda(
            celda,
            fuente=fuente,
            tamano=tamano,
            centrado=todas_centradas or (primera_centrada and indice == 0),
        )


def agregar_titulo_informe(documento, tipo, numero, fecha, hora_elaboracion):
    # La ficha de número, fecha y hora ocupa el mismo ancho que el encabezado
    # institucional y queda centrada en la página.
    tabla = documento.add_table(rows=1, cols=2)
    tabla.style = "Table Grid"
    aplicar_ancho(tabla, [8.9, 7.6])
    tabla.alignment = WD_TABLE_ALIGNMENT.CENTER
    izquierda, derecha = tabla.rows[0].cells
    numero_visible = numero or "S/N"
    if numero_visible != "S/N" and "-" not in numero_visible:
        numero_visible = f"{numero_visible}–{fecha.year}"
    izquierda.text = f"{tipo} N° {numero_visible}"
    derecha.text = f"FECHA: {fecha:%d/%m/%Y}\nHORA: {hora_elaboracion}"
    estilo_celda(izquierda, negrita=True, tamano=12, centrado=True)
    estilo_celda(derecha, tamano=9, centrado=False)
    espacio = documento.add_paragraph()
    espacio.paragraph_format.space_before = Pt(0)
    espacio.paragraph_format.space_after = Pt(10)
    espacio.paragraph_format.line_spacing = 1.0



def descargar_foto(url):
    with requests.get(url, stream=True, timeout=(15, 60)) as respuesta:
        respuesta.raise_for_status()

        contenido = bytearray()

        for bloque in respuesta.iter_content(chunk_size=65536):
            if bloque:
                contenido.extend(bloque)

            if len(contenido) > MAX_FOTO_BYTES:
                raise ValueError(
                    "Una fotografía supera el límite de 10 MB."
                )

    if not contenido:
        raise ValueError("Cloudinary devolvió una fotografía vacía.")

    try:
        with Image.open(BytesIO(bytes(contenido))) as imagen:
            # Decodificar completamente la imagen.
            imagen.load()

            # Corregir orientación de la fotografía.
            imagen = ImageOps.exif_transpose(imagen)

            # Normalizar a RGB.
            imagen = imagen.convert("RGB")

            # Crear una imagen PNG nueva.
            salida = BytesIO()
            imagen.save(
                salida,
                format="PNG",
                optimize=True
            )

            salida.seek(0)
            return salida.getvalue()

    except Exception as exc:
        raise ValueError(
            f"Error al procesar fotografía de Cloudinary: {exc}"
        ) from exc



def configurar_encabezado_y_pie(seccion, tipo):
    """Coloca el banner correspondiente al tipo de informe solo en el encabezado."""
    tipo = texto(tipo).strip().upper()
    nombre_imagen = (
        "informe_preliminar.png" if tipo == "IPF" else "informe_final.png"
    )
    imagen = Path(__file__).parent / "assets" / nombre_imagen

    # El banner ocupa el ancho útil de la página y aparece solo arriba.
    ancho_banner = Cm(16.5)

    encabezado = seccion.header
    encabezado.distance = Cm(0.35)
    parrafo = encabezado.paragraphs[0]
    parrafo.alignment = WD_ALIGN_PARAGRAPH.CENTER
    parrafo.paragraph_format.space_before = Pt(0)
    parrafo.paragraph_format.space_after = Pt(0)
    parrafo.add_run().add_picture(str(imagen), width=ancho_banner)



def generar_word(datos, secrets):
    """Construye el documento desde la captura autorizada por Supabase."""
    documento = Document()
    seccion = documento.sections[0]
    seccion.page_width = Cm(21)
    seccion.page_height = Cm(29.7)
    # Espacio reservado para el banner institucional solo en el encabezado.
    seccion.top_margin = Cm(3.0)
    seccion.bottom_margin = Cm(1.5)
    seccion.left_margin = Cm(2.5)
    seccion.right_margin = Cm(2.0)
    tipo = texto(datos.get("tipo_informe")).upper() or "IFF"
    configurar_encabezado_y_pie(seccion, tipo)

    normal = documento.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(10)
    normal.paragraph_format.line_spacing = 1.15
    normal.paragraph_format.space_after = Pt(6)
    body = documento.styles["Body Text"]
    body.font.name = "Arial"
    body.font.size = Pt(11)
    body.paragraph_format.line_spacing = 1.15

    fecha = fecha_local(datos["ocurrido_en"])
    numero = texto(datos.get("numero_informe"))
    instalacion = texto(datos.get("instalacion"))

    agregar_titulo_informe(documento, tipo, numero, fecha, datos.get("hora_elaboracion", ""))

    agregar_datos_generales(
        documento,
        [
            ("1.   FECHA", fecha.strftime("%d/%m/%Y")),
            ("2.   HORA INICIO", fecha.strftime("%H:%M horas")),
            ("3.   INSTALACION", instalacion),
            ("4.   UNIDAD DE NEGOCIO", datos.get("unidad_negocio")),
            ("5.   CAUSA DE LA FALLA", datos.get("causa_confirmada") or datos.get("causa_inicial") or ""),
        ],
    )
    agregar_titulo_seccion(documento, "6.   CONFIGURACION PRE- FALLA:", espacio_antes=5)
    prefalla = tabla_con_encabezados(
        documento,
        ["INSTALACIÓN ELÉCTRICA", "P (MW)"],
        [6.5, 3.0],
        fuente="Courier New",
        tamano=9,
    )
    prefalla.alignment = WD_TABLE_ALIGNMENT.CENTER
    for grupo in datos.get("prefalla") or []:
        estado = texto(grupo.get("estado_previo")).strip().upper()
        if estado == "PARALIZADO":
            potencia = "PARALIZADO"
        elif estado == "SIN_COMPLETAR":
            potencia = ""
        else:
            # El texto original tiene prioridad sobre el valor NUMERIC(14,6).
            potencia_original = grupo.get("potencia_previa_texto")
            potencia = (
                str(potencia_original)
                if potencia_original is not None and str(potencia_original) != ""
                else potencia_texto(grupo.get("potencia_previa_mw"))
            )
        agregar_fila(
            prefalla,
            [grupo.get("codigo"), potencia],
            fuente="Courier New",
            tamano=9,
            todas_centradas=True,
        )

    documento.add_paragraph()
    agregar_titulo_seccion(documento, "7.   DESCRIPCION:", espacio_antes=8)
    # Tabla de dos columnas igual al modelo del informe:
    # hora de ocurrencia centrada verticalmente y descripción completa a la derecha.
    tabla_descripcion = documento.add_table(rows=1, cols=2)
    tabla_descripcion.style = "Table Grid"
    tabla_descripcion.alignment = WD_TABLE_ALIGNMENT.LEFT
    aplicar_ancho(tabla_descripcion, [2.7, 12.8])
    celda_hora, celda_detalle = tabla_descripcion.rows[0].cells

    celda_hora.text = fecha.strftime("%H:%M")
    celda_hora.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    estilo_celda(celda_hora, tamano=10, centrado=True)

    # Se respetan los saltos de línea guardados para que cada GH, GT,
    # PCR y señalización aparezca en una línea separada.
    # La hora ya se muestra en la columna izquierda; eliminar únicamente
    # el prefijo horario repetido al comienzo de la descripción.
    descripcion = texto(datos.get("descripcion"))
    descripcion = re.sub(
        r"^\s*" + re.escape(fecha.strftime("%H:%M")) + r"[ \t]*(?:[-–—:][ \t]*)?",
        "",
        descripcion,
        count=1,
    )
    celda_detalle.text = descripcion
    celda_detalle.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    estilo_celda(celda_detalle, tamano=10)
    for parrafo in celda_detalle.paragraphs:
        parrafo.alignment = WD_ALIGN_PARAGRAPH.LEFT
        parrafo.paragraph_format.space_before = Pt(0)
        parrafo.paragraph_format.space_after = Pt(0)
        parrafo.paragraph_format.line_spacing = 1.0

    agregar_titulo_seccion(documento, "8.   SEÑALIZACION DE LAS PROTECCIONES:", espacio_antes=9)
    protecciones = tabla_con_encabezados(
        documento,
        ["INSTALACIONES", "RELE", "SEÑALIZACION", "INTERRUPTOR", "ESTADO"],
        [3.1, 2.6, 3.3, 3.3, 3.2],
        tamano=9,
    )
    lista_protecciones = datos.get("protecciones") or []
    if not lista_protecciones:
        lista_protecciones = [{}]
    for fila in lista_protecciones:
        agregar_fila(
            protecciones,
            [
                instalacion,
                fila.get("rele"),
                fila.get("senalizacion"),
                fila.get("interruptor"),
                fila.get("estado_interruptor"),
            ],
            tamano=9,
            todas_centradas=True,
        )

    documento.add_page_break()
    agregar_titulo_seccion(documento, "9.   MANIOBRAS REALIZADAS PARA NORMALIZAR EL SERVICIO:", espacio_antes=2)
    maniobras = sorted(
        datos.get("maniobras") or [],
        key=lambda fila: (
            fecha_local(fila["ocurrido_en"]),
            fila.get("secuencia", 0),
        ),
    )
    por_fecha = {}
    for maniobra in maniobras:
        instante = fecha_local(maniobra["ocurrido_en"])
        por_fecha.setdefault(instante.date(), []).append((instante, maniobra))

    for dia, filas in por_fecha.items():
        if len(por_fecha) > 1 or dia != fecha.date():
            parrafo = documento.add_paragraph(dia.strftime("%d/%m/%Y"))
            parrafo.paragraph_format.space_before = Pt(4)
            parrafo.paragraph_format.space_after = Pt(2)
        tabla_maniobras = documento.add_table(rows=0, cols=2)
        tabla_maniobras.style = "Table Grid"
        aplicar_ancho(tabla_maniobras, [2.3, ANCHO_TABLAS_CM - 2.3])
        tabla_maniobras.alignment = WD_TABLE_ALIGNMENT.LEFT
        for instante, maniobra in filas:
            agregar_fila(
                tabla_maniobras,
                [instalacion, f"A las {instante:%H:%M} horas, {texto(maniobra.get('accion'))}"],
                tamano=10,
            )
            estilo_celda(tabla_maniobras.rows[-1].cells[0], negrita=True, tamano=9, centrado=True)
            tabla_maniobras.rows[-1].cells[1].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.LEFT
        if len(tabla_maniobras.rows) > 1:
            celda_central = tabla_maniobras.cell(0, 0).merge(tabla_maniobras.cell(len(tabla_maniobras.rows) - 1, 0))
            celda_central.text = instalacion
            estilo_celda(celda_central, negrita=True, tamano=9, centrado=True)
    if not por_fecha:
        tabla_vacia = documento.add_table(rows=1, cols=2)
        tabla_vacia.style = "Table Grid"
        aplicar_ancho(tabla_vacia, [2.33, ANCHO_TABLAS_CM - 2.33])

    agregar_titulo_seccion(documento, "10.   OBSERVACIONES:", espacio_antes=12)
    observaciones = texto(datos.get("observaciones"))
    if observaciones:
        documento.add_paragraph(observaciones)

    fotos = datos.get("fotos") or []
    if fotos:
        if not all(
            secrets.get(clave)
            for clave in (
                "CLOUDINARY_CLOUD_NAME",
                "CLOUDINARY_API_KEY",
                "CLOUDINARY_API_SECRET",
            )
        ):
            raise ValueError("Faltan las credenciales de Cloudinary para incluir las fotografías.")
        ancho = Cm(9.01)
        for foto in fotos:
            if foto.get("proveedor", "cloudinary") != "cloudinary":
                raise ValueError("El informe contiene una evidencia de un proveedor no compatible.")
            documento.add_picture(
                BytesIO(descargar_foto(signed_url(foto, secrets))),
                width=ancho,
            )
            if foto.get("descripcion"):
                documento.add_paragraph(texto(foto["descripcion"]))

    recomendacion = texto(datos.get("recomendaciones")).strip() or "Ninguno"
    agregar_parrafo_etiqueta(
        documento,
        "11.   RECOMENDACIONES",
        espacio_antes=6,
    )
    parrafo_recomendacion = documento.add_paragraph(style="Body Text")
    parrafo_recomendacion.paragraph_format.left_indent = Cm(0.65)
    parrafo_recomendacion.paragraph_format.space_before = Pt(0)
    parrafo_recomendacion.paragraph_format.space_after = Pt(6)
    parrafo_recomendacion.add_run(recomendacion).font.size = Pt(11)

    elaborado = documento.add_paragraph()
    elaborado.paragraph_format.space_before = Pt(6)
    elaborado.add_run("Elaborado por : Ing. ").bold = True
    elaborado.add_run(texto(datos.get("elaborado_por_nombre")))
    revisado = documento.add_paragraph()
    revisado.add_run("Revisado por : Ing. ").bold = True
    revisado.add_run(texto(datos.get("revisado_por_nombre")))

    salida = BytesIO()
    documento.save(salida)
    return salida.getvalue()
