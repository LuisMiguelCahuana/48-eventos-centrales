"""Genera un informe Word con los datos autorizados por Supabase."""

from datetime import datetime
from decimal import Decimal
from io import BytesIO
from zoneinfo import ZoneInfo

import requests
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt

from photos import signed_url, validate_image


ZONA_PERU = ZoneInfo("America/Lima")
MAX_FOTO_BYTES = 10 * 1024 * 1024


def texto(valor):
    """Conserva los campos vacíos sin escribir None."""
    return "" if valor is None else str(valor)


def fecha_local(valor):
    return datetime.fromisoformat(
        valor.replace("Z", "+00:00")
    ).astimezone(ZONA_PERU)


def potencia_texto(valor):
    """Presenta la potencia sin eliminar decimales significativos."""
    if valor is None:
        return ""

    numero = Decimal(str(valor))

    if not numero.is_finite():
        raise ValueError("El informe contiene una potencia no válida.")

    resultado = format(numero, "f")

    if "." in resultado:
        resultado = resultado.rstrip("0").rstrip(".")

    return resultado or "0"


def agregar_tabla(documento, encabezados):
    tabla = documento.add_table(
        rows=1,
        cols=len(encabezados),
    )
    tabla.style = "Table Grid"

    for celda, encabezado in zip(
        tabla.rows[0].cells,
        encabezados,
    ):
        celda.text = encabezado

        for parrafo in celda.paragraphs:
            for run in parrafo.runs:
                run.bold = True
                run.font.size = Pt(9)

    return tabla


def agregar_fila(tabla, valores):
    celdas = tabla.add_row().cells

    for celda, valor in zip(celdas, valores):
        celda.text = texto(valor)


def agregar_seccion(documento, titulo, contenido=None):
    documento.add_heading(titulo, level=1)

    if contenido is not None:
        documento.add_paragraph(texto(contenido))


def descargar_foto(url):
    """Descarga una imagen con límite de tamaño."""
    with requests.get(
        url,
        stream=True,
        timeout=(10, 30),
    ) as respuesta:
        respuesta.raise_for_status()

        contenido = bytearray()

        for bloque in respuesta.iter_content(
            chunk_size=65536
        ):
            if not bloque:
                continue

            contenido.extend(bloque)

            if len(contenido) > MAX_FOTO_BYTES:
                raise ValueError(
                    "Una fotografía supera el límite de 10 MB."
                )

    return validate_image(bytes(contenido))


def generar_word(datos, secrets):
    """
    Recibe la captura devuelta por informe_preparar_v4.

    El permiso de supervisor/coordinador se verifica en Supabase,
    antes de llamar a esta función.
    """
    documento = Document()
    seccion = documento.sections[0]

    # Página A4.
    seccion.page_width = Cm(21)
    seccion.page_height = Cm(29.7)
    seccion.top_margin = Cm(1.8)
    seccion.bottom_margin = Cm(1.8)
    seccion.left_margin = Cm(1.8)
    seccion.right_margin = Cm(1.8)

    estilo = documento.styles["Normal"]
    estilo.font.name = "Arial"
    estilo.font.size = Pt(10)
    estilo.paragraph_format.space_after = Pt(5)

    for nombre in ("Heading 1", "Heading 2"):
        documento.styles[nombre].font.name = "Arial"
        documento.styles[nombre].font.size = Pt(10)
        documento.styles[nombre].font.bold = True

    fecha = fecha_local(datos["ocurrido_en"])
    tipo = texto(datos.get("tipo_informe"))
    numero = texto(datos.get("numero_informe")) or "S/N"
    instalacion = texto(datos.get("instalacion"))
    central = texto(datos.get("central"))

    titulo = documento.add_paragraph()
    titulo.alignment = WD_ALIGN_PARAGRAPH.CENTER

    run = titulo.add_run(
        f"{tipo} N.º {numero} – {fecha.year}"
    )
    run.bold = True
    run.font.size = Pt(14)

    subtitulo = documento.add_paragraph()
    subtitulo.alignment = WD_ALIGN_PARAGRAPH.CENTER

    run = subtitulo.add_run(
        f"REPORTE DE EVENTO — {central}"
    )
    run.bold = True
    run.font.size = Pt(11)

    datos_generales = [
        ("FECHA", fecha.strftime("%d/%m/%Y")),
        ("HORA INICIO", fecha.strftime("%H:%M")),
        ("INSTALACIÓN", instalacion),
        (
            "UNIDAD DE NEGOCIO",
            texto(datos.get("unidad_negocio")),
        ),
    ]

    for etiqueta, valor in datos_generales:
        parrafo = documento.add_paragraph()
        parrafo.add_run(f"{etiqueta}: ").bold = True
        parrafo.add_run(valor)

    agregar_seccion(
        documento,
        "CAUSA DE LA FALLA",
        datos.get("causa_confirmada")
        or datos.get("causa_inicial")
        or "",
    )

    agregar_seccion(
        documento,
        "CONFIGURACIÓN PRE-FALLA",
    )

    tabla = agregar_tabla(
        documento,
        ["INSTALACIÓN ELÉCTRICA", "P (MW)"],
    )

    for grupo in datos.get("prefalla") or []:
        estado = texto(
            grupo.get("estado_previo")
        ).strip().upper()

        if estado == "PARALIZADO":
            valor_potencia = "PARALIZADO"
        else:
            valor_potencia = potencia_texto(
                grupo.get("potencia_previa_mw")
            )

        agregar_fila(
            tabla,
            [
                grupo.get("codigo"),
                valor_potencia,
            ],
        )

    agregar_seccion(
        documento,
        "DESCRIPCIÓN",
        datos.get("descripcion") or "",
    )

    agregar_seccion(
        documento,
        "SEÑALIZACIÓN DE LAS PROTECCIONES",
    )

    tabla = agregar_tabla(
        documento,
        [
            "INSTALACIONES",
            "RELÉ",
            "SEÑALIZACIÓN",
            "INTERRUPTOR",
            "ESTADO",
        ],
    )

    for proteccion in datos.get("protecciones") or []:
        agregar_fila(
            tabla,
            [
                instalacion,
                proteccion.get("rele"),
                proteccion.get("senalizacion"),
                proteccion.get("interruptor"),
                proteccion.get("estado_interruptor"),
            ],
        )

    agregar_seccion(
        documento,
        "MANIOBRAS REALIZADAS PARA NORMALIZAR EL SERVICIO",
    )

    tabla = agregar_tabla(
        documento,
        ["HORA", "MANIOBRA"],
    )

    maniobras = sorted(
        datos.get("maniobras") or [],
        key=lambda fila: (
            fecha_local(fila["ocurrido_en"]),
            fila.get("secuencia", 0),
        ),
    )

    for maniobra in maniobras:
        instante = fecha_local(
            maniobra["ocurrido_en"]
        )

        agregar_fila(
            tabla,
            [
                instante.strftime("%H:%M"),
                maniobra.get("accion"),
            ],
        )

    agregar_seccion(
        documento,
        "OBSERVACIONES",
        datos.get("observaciones") or "",
    )

    fotos = datos.get("fotos") or []

    if fotos:
        claves_cloudinary = (
            "CLOUDINARY_CLOUD_NAME",
            "CLOUDINARY_API_KEY",
            "CLOUDINARY_API_SECRET",
        )

        if not all(
            secrets.get(clave)
            for clave in claves_cloudinary
        ):
            raise ValueError(
                "Faltan las credenciales de Cloudinary "
                "para incluir las fotografías."
            )

        ancho_disponible = (
            seccion.page_width
            - seccion.left_margin
            - seccion.right_margin
        )

        for foto in fotos:
            if foto.get("proveedor", "cloudinary") != "cloudinary":
                raise ValueError(
                    "El informe contiene una evidencia "
                    "de un proveedor no compatible."
                )

            url = signed_url(foto, secrets)
            contenido = descargar_foto(url)

            documento.add_picture(
                BytesIO(contenido),
                width=ancho_disponible,
            )

            if foto.get("descripcion"):
                documento.add_paragraph(
                    texto(foto["descripcion"])
                )

    agregar_seccion(
        documento,
        "RECOMENDACIONES",
        datos.get("recomendaciones") or "",
    )

    documento.add_paragraph()

    parrafo = documento.add_paragraph()
    parrafo.add_run("Elaborado por: ").bold = True
    parrafo.add_run(
        texto(datos.get("elaborado_por_nombre"))
    )

    salida = BytesIO()
    documento.save(salida)

    return salida.getvalue()
