"""Genera informes IPF/IFF con una estructura cercana a los modelos adjuntos."""

from datetime import datetime
from decimal import Decimal
from io import BytesIO
from zoneinfo import ZoneInfo

import requests
from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt

from photos import signed_url, validate_image


ZONA_PERU = ZoneInfo("America/Lima")
MAX_FOTO_BYTES = 10 * 1024 * 1024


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


def agregar_parrafo_etiqueta(documento, etiqueta, valor=""):
    parrafo = documento.add_paragraph()
    parrafo.paragraph_format.space_after = Pt(2)
    parrafo.paragraph_format.line_spacing = 1.0
    parrafo.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    parrafo.add_run(etiqueta).bold = True
    if valor:
        parrafo.add_run(" : " + texto(valor))
    else:
        parrafo.add_run(" :")
    return parrafo


def aplicar_ancho(tabla, anchos_cm):
    tabla.autofit = False
    for fila in tabla.rows:
        for celda, ancho in zip(fila.cells, anchos_cm):
            celda.width = Cm(ancho)
            celda.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER


def estilo_celda(celda, *, negrita=False, fuente="Arial", tamano=9, centrado=False):
    for parrafo in celda.paragraphs:
        if centrado:
            parrafo.alignment = WD_ALIGN_PARAGRAPH.CENTER
        parrafo.paragraph_format.space_after = Pt(0)
        parrafo.paragraph_format.line_spacing = 1.0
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


def agregar_fila(tabla, valores, *, fuente="Arial", tamano=9, primera_centrada=False):
    celdas = tabla.add_row().cells
    for indice, (celda, valor) in enumerate(zip(celdas, valores)):
        celda.text = texto(valor)
        estilo_celda(
            celda,
            fuente=fuente,
            tamano=tamano,
            centrado=(primera_centrada and indice == 0),
        )


def agregar_titulo_informe(documento, tipo, numero, fecha):
    tabla = documento.add_table(rows=1, cols=2)
    tabla.style = "Table Grid"
    tabla.alignment = 1
    aplicar_ancho(tabla, [8.7, 7.4])
    izquierda, derecha = tabla.rows[0].cells
    izquierda.text = f"{tipo} N.° {numero or 'S/N'} – {fecha.year}"
    derecha.text = (
        f"FECHA: {fecha:%d/%m/%Y}\n"
        f"HORA: {fecha:%H:%M} H"
    )
    estilo_celda(izquierda, negrita=True, tamano=11, centrado=True)
    estilo_celda(derecha, tamano=9, centrado=True)
    documento.add_paragraph().paragraph_format.space_after = Pt(0)


def descargar_foto(url):
    with requests.get(url, stream=True, timeout=(10, 30)) as respuesta:
        respuesta.raise_for_status()
        contenido = bytearray()
        for bloque in respuesta.iter_content(chunk_size=65536):
            if not bloque:
                continue
            contenido.extend(bloque)
            if len(contenido) > MAX_FOTO_BYTES:
                raise ValueError("Una fotografía supera el límite de 10 MB.")
    return validate_image(bytes(contenido))


def generar_word(datos, secrets):
    """Construye el documento desde la captura autorizada por Supabase."""
    documento = Document()
    seccion = documento.sections[0]
    seccion.page_width = Cm(21)
    seccion.page_height = Cm(29.7)
    seccion.top_margin = Cm(1.21)
    seccion.bottom_margin = Cm(1.5)
    seccion.left_margin = Cm(2.5)
    seccion.right_margin = Cm(2.0)

    normal = documento.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(10)
    normal.paragraph_format.line_spacing = 1.0
    normal.paragraph_format.space_after = Pt(2)

    fecha = fecha_local(datos["ocurrido_en"])
    tipo = texto(datos.get("tipo_informe")).upper() or "IFF"
    numero = texto(datos.get("numero_informe"))
    instalacion = texto(datos.get("instalacion"))

    agregar_titulo_informe(documento, tipo, numero, fecha)

    for etiqueta, valor in [
        ("FECHA", fecha.strftime("%d/%m/%Y")),
        ("HORA INICIO", fecha.strftime("%H:%M Horas")),
        ("INSTALACION", instalacion),
        ("UNIDAD DE NEGOCIO", datos.get("unidad_negocio")),
        (
            "CAUSA DE LA FALLA",
            datos.get("causa_confirmada") or datos.get("causa_inicial") or "",
        ),
    ]:
        agregar_parrafo_etiqueta(documento, etiqueta, valor)

    agregar_parrafo_etiqueta(documento, "CONFIGURACIÓN PRE-FALLA")
    prefalla = tabla_con_encabezados(
        documento,
        ["INSTALACIÓN ELÉCTRICA", "P (MW)"],
        [11.5, 4.6],
        fuente="Courier New",
        tamano=9,
    )
    for grupo in datos.get("prefalla") or []:
        estado = texto(grupo.get("estado_previo")).strip().upper()
        if estado == "PARALIZADO":
            potencia = "PARALIZADO"
        elif estado == "SIN_COMPLETAR":
            potencia = ""
        else:
            potencia = potencia_texto(grupo.get("potencia_previa_mw"))
        agregar_fila(
            prefalla,
            [grupo.get("codigo"), potencia],
            fuente="Courier New",
            tamano=9,
            primera_centrada=True,
        )

    documento.add_paragraph()
    agregar_parrafo_etiqueta(documento, "DESCRIPCION")
    documento.add_paragraph(texto(datos.get("descripcion")))

    documento.add_paragraph()
    agregar_parrafo_etiqueta(documento, "SEÑALIZACION DE LAS PROTECCIONES")
    protecciones = tabla_con_encabezados(
        documento,
        ["INSTALACIONES", "RELE", "SEÑALIZACION", "INTERRUPTOR", "ESTADO"],
        [3.4, 2.2, 4.1, 3.1, 3.3],
        tamano=8,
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
            tamano=8,
            primera_centrada=True,
        )

    documento.add_paragraph()
    agregar_parrafo_etiqueta(
        documento,
        "MANIOBRAS REALIZADAS PARA NORMALIZAR EL SERVICIO",
    )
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
        tabla_maniobras.autofit = False
        tabla_maniobras.columns[0].width = Cm(2.4)
        tabla_maniobras.columns[1].width = Cm(13.7)
        for instante, maniobra in filas:
            agregar_fila(
                tabla_maniobras,
                [instante.strftime("%H:%M"), maniobra.get("accion")],
                tamano=10,
                primera_centrada=True,
            )
    if not por_fecha:
        tabla_vacia = documento.add_table(rows=1, cols=2)
        tabla_vacia.style = "Table Grid"
        tabla_vacia.autofit = False
        tabla_vacia.columns[0].width = Cm(2.4)
        tabla_vacia.columns[1].width = Cm(13.7)

    documento.add_paragraph()
    agregar_parrafo_etiqueta(documento, "OBSERVACIONES")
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
        ancho = seccion.page_width - seccion.left_margin - seccion.right_margin
        for foto in fotos:
            if foto.get("proveedor", "cloudinary") != "cloudinary":
                raise ValueError("El informe contiene una evidencia de un proveedor no compatible.")
            documento.add_picture(
                BytesIO(descargar_foto(signed_url(foto, secrets))),
                width=ancho,
            )
            if foto.get("descripcion"):
                documento.add_paragraph(texto(foto["descripcion"]))

    documento.add_paragraph()
    agregar_parrafo_etiqueta(documento, "RECOMENDACIONES", "Ninguno.")

    documento.add_paragraph()
    elaborado = documento.add_paragraph()
    elaborado.paragraph_format.space_before = Pt(8)
    elaborado.add_run("Elaborado por : ").bold = True
    elaborado.add_run(texto(datos.get("elaborado_por_nombre")))
    revisado = documento.add_paragraph()
    revisado.add_run("Revisado por : ").bold = True
    revisado.add_run("________________________________________")

    salida = BytesIO()
    documento.save(salida)
    return salida.getvalue()
