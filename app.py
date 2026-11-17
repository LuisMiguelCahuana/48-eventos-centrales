
"""Registro por dispositivo. No autentica ni identifica a una persona."""
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo
import hashlib
import hmac
import re
import time

import requests
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="Eventos de centrales", page_icon="⚡", layout="centered")
st.title("⚡ Eventos de centrales")

class ErrorRPC(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code

try:
    URL = str(st.secrets["SUPABASE_URL"]).strip().rstrip("/")
    KEY = str(st.secrets["SUPABASE_KEY"]).strip()
    ADMIN = str(st.secrets["ADMIN_SETUP_PASSWORD"])
    if not URL.startswith("https://") or "/rest/v1" in URL:
        raise ValueError("Usa la URL base de Supabase, sin /rest/v1.")
    if not KEY.startswith("sb_publishable_"):
        raise ValueError("Configura la clave Publishable del proyecto.")
    if len(ADMIN) < 16:
        raise ValueError("ADMIN_SETUP_PASSWORD debe tener al menos 16 caracteres.")
except (KeyError, FileNotFoundError, ValueError) as exc:
    st.error("Revisa Secrets: URL base, Publishable key y clave de administrador de 16 caracteres o más.")
    st.stop()


def rpc(name, payload):
    # Nunca envía un secreto de servidor ni una contraseña de usuario.
    # Con apikey Publishable y sin JWT de usuario, se usa el rol anon.
    try:
        response = requests.post(
            f"{URL}/rest/v1/rpc/{name}",
            headers={"apikey": KEY, "Content-Type": "application/json"},
            json=payload, timeout=(10, 30),
        )
    except requests.RequestException:
        raise ErrorRPC("No se confirmó la conexión. Reintenta con los mismos datos.") from None
    try:
        data = response.json()
    except ValueError:
        raise ErrorRPC("Respuesta no válida del servidor.") from None
    if not response.ok:
        # Solo mensajes controlados de nuestras funciones; no volcar respuestas ni solicitudes.
        code = data.get("code") if isinstance(data, dict) else None
        message = data.get("message", "") if isinstance(data, dict) else ""
        if code == "28000":
            raise ErrorRPC("Dispositivo no autorizado: credencial vencida, revocada o no válida.", code)
        if code == "P0001":
            raise ErrorRPC(message, code)
        raise ErrorRPC("Error de configuración o del servidor. Código: " + str(code or response.status_code), code)
    return data


# Configuración del administrador: no es un login del trabajador.
with st.sidebar.expander("Administración del celular", expanded=False):
    if st.session_state.get("admin_hasta", 0) <= time.time():
        with st.form("admin_login", clear_on_submit=True):
            password = st.text_input("Clave de configuración", type="password")
            unlock = st.form_submit_button("Abrir configuración")
        if unlock:
            if time.time() < st.session_state.get("admin_reintento", 0):
                st.error("Espera unos segundos antes de reintentar.")
            elif hmac.compare_digest(password.encode(), ADMIN.encode()):
                st.session_state.admin_hasta = time.time() + 300
                st.rerun()
            else:
                st.session_state.admin_reintento = time.time() + 5
                st.error("Clave no válida.")
    else:
        st.caption("Configuración habilitada por cinco minutos.")
        with st.form("admin_binding", clear_on_submit=True):
            credential = st.text_input("Credencial del dispositivo", type="password")
            bind = st.form_submit_button("Guardar central en este navegador")
        if bind:
            credential = credential.strip()
            if not re.fullmatch(r"[a-f0-9]{64}", credential):
                st.error("La credencial debe tener 64 caracteres hexadecimales.")
            else:
                try:
                    rpc("dispositivo_contexto", {"p_token": credential})
                    st.session_state.storage_command = {
                        "id": str(uuid4()), "action": "save", "token": credential,
                    }
                    st.rerun()
                except ErrorRPC as exc:
                    st.error(str(exc))
        if st.button("Quitar configuración de este navegador"):
            st.session_state.storage_command = {"id": str(uuid4()), "action": "clear"}
            st.rerun()
        st.caption("Quitar del navegador no revoca la credencial en Supabase.")
        if st.button("Cerrar administración"):
            st.session_state.pop("admin_hasta", None)
            st.rerun()

storage = components.declare_component(
    "central_device_storage", path=str(Path(__file__).parent / "device_storage")
)
namespace = hashlib.sha256(URL.encode()).hexdigest()[:20]
command = st.session_state.get("storage_command")
local = storage(namespace=namespace, command=command, key="device_storage", default=None)
if not isinstance(local, dict) or not local.get("ready"):
    st.info("Leyendo la configuración de este celular…")
    st.stop()
if local.get("storage_error"):
    st.error("El navegador bloquea el almacenamiento. Usa el enlace directo, fuera de modo incógnito, y permite almacenamiento del sitio.")
    st.stop()
if command:
    if local.get("command_id") != command["id"]:
        st.info("Guardando la configuración del navegador…")
        st.stop()
    st.session_state.pop("storage_command", None)
    for field in list(st.session_state):
        if not (field.startswith("v3_") or field in ("receipt", "pending_event", "form_id", "binding_context")):
            continue
        st.session_state.pop(field, None)
    st.rerun()

token = local.get("token", "")
if not token:
    st.info("Este celular aún no está configurado. Solicita al administrador asignar su central desde el menú lateral.")
    st.stop()
try:
    context = rpc("dispositivo_contexto", {"p_token": token})
except ErrorRPC as exc:
    st.error(str(exc))
    st.stop()

binding = context["asignacion_id"]
if st.session_state.get("binding_context") != binding:
    for field in list(st.session_state):
        if not (field.startswith("v3_") or field in ("receipt", "pending_event", "form_id")):
            continue
        st.session_state.pop(field, None)
    st.session_state.binding_context = binding

st.subheader(f"Central: {context['central']}")
st.caption(f"Dispositivo: {context['etiqueta']} · Registro sin identificación personal")
zone = ZoneInfo("America/Lima")


from datetime import timedelta
import pandas as pd
from photos import upload, signed_url, validate_image


def call(name, **payload):
    return rpc(name, {"p_token": token, **payload})


def new_draft():
    return {"id": None, "revision": 1, "ocurrido_en": datetime.now(zone).isoformat(),
            "tipo": context["tipos"][0] if context.get("tipos") else "",
            "descripcion": "", "causa_inicial": "", "observaciones": "",
            "equipos": [], "protecciones": [], "maniobras": [], "fotos": []}


def set_draft(data):
    st.session_state.v3_draft = data
    st.session_state.v3_editor_key = str(uuid4())
    st.session_state.pop("v3_pending", None)
    st.session_state.pop("v3_receipt", None)


def local_dt(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(zone)


def clean_text(value):
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def save_pending():
    pending = st.session_state.v3_pending
    try:
        result = call("evento_guardar_v4", p_envio=pending["key"], p_datos=pending["data"])
    except ErrorRPC as exc:
        st.error(str(exc))
        return
    st.session_state.v3_receipt = result
    st.session_state.pop("v3_pending", None)
    # No repetir guardados si la consulta posterior falla.
    st.session_state.v3_saved_id = result["evento_id"]
    st.rerun()


if "v3_saved_id" in st.session_state:
    try:
        saved = call("evento_obtener_v4", p_evento=st.session_state.v3_saved_id)
    except ErrorRPC as exc:
        st.success("El evento quedó guardado. Código: " + st.session_state.v3_saved_id)
        st.error("No se pudo recargar: " + str(exc))
        st.button("Reintentar consulta")
        st.stop()
    set_draft(saved)
    st.session_state.pop("v3_saved_id", None)
    st.success("Evento guardado correctamente. Código: " + saved["id"])

st.session_state.setdefault("v3_draft", new_draft())
st.session_state.setdefault("v3_editor_key", str(uuid4()))

with st.expander("Buscar y continuar un evento", expanded=False):
    st.caption("Se consultan hasta 200 eventos de esta central. Acorta el periodo si necesitas encontrar uno anterior.")
    col1, col2 = st.columns(2)
    start = col1.date_input("Desde", value=datetime.now(zone).date()-timedelta(days=30))
    end = col2.date_input("Hasta", value=datetime.now(zone).date())
    if st.button("Buscar eventos"):
        try:
            st.session_state.v3_history = call("eventos_listar_v3", p_desde=start.isoformat(), p_hasta=end.isoformat())
        except ErrorRPC as exc:
            st.error(str(exc))
    history = st.session_state.get("v3_history", [])
    if history:
        index = st.selectbox("Evento", range(len(history)), format_func=lambda i:
            local_dt(history[i]["ocurrido_en"]).strftime("%d/%m/%Y %H:%M") + " · " + history[i]["descripcion"][:90])
        acknowledge = st.checkbox("Descartar el formulario actual y abrir el seleccionado")
        if st.button("Abrir evento", disabled=not acknowledge or "v3_pending" in st.session_state):
            try:
                data = call("evento_obtener_v4", p_evento=history[index]["id"])
                set_draft(data)
                st.rerun()
            except ErrorRPC as exc:
                st.error(str(exc))
    elif "v3_history" in st.session_state:
        st.info("No se encontraron eventos en ese periodo.")

if st.button("Nuevo evento", disabled="v3_pending" in st.session_state):
    set_draft(new_draft())
    st.rerun()

draft = st.session_state.v3_draft
if draft.get("id"):
    st.caption("Editando evento " + draft["id"] + " · revisión " + str(draft["revision"]))
else:
    st.caption("Nuevo evento · Los cambios no se guardan hasta pulsar Guardar evento.")

if "v3_pending" in st.session_state:
    st.warning("Hay un envío pendiente de confirmación. Conserva esta pestaña abierta.")
    if st.button("Reintentar el mismo envío", type="primary"):
        save_pending()
    st.caption("Si hay un conflicto de revisión, descarta el intento y abre de nuevo el evento para revisar los cambios.")
    if st.checkbox("Entiendo que descartar pierde los cambios locales del intento"):
        if st.button("Descartar intento y recargar"):
            st.session_state.pop("v3_pending", None)
            if draft.get("id"):
                try:
                    set_draft(call("evento_obtener_v4", p_evento=draft["id"]))
                except ErrorRPC as exc:
                    st.error(str(exc))
                    st.stop()
            else:
                set_draft(new_draft())
            st.rerun()
    st.stop()

editor_key = st.session_state.v3_editor_key
install = draft.get("instalacion") or context["instalacion"]
# Nombre informativo. El servidor obtiene la central desde la credencial.

occurrence = local_dt(draft["ocurrido_en"])
types = context.get("tipos", [])
if draft.get("tipo") and draft["tipo"] not in types:
    types = types + [draft["tipo"]]
if not types:
    st.error("Falta configurar tipos de evento.")
    st.stop()

p_rows = [{"Instalaciones": install, "Relé": p.get("rele") or "", "Señalización": p.get("senalizacion") or "",
           "Interruptor": p.get("interruptor") or "", "Estado": p.get("estado_interruptor")}
          for p in draft.get("protecciones", [])]
if not p_rows:
    p_rows = [{"Instalaciones": install, "Relé": "", "Señalización": "", "Interruptor": "", "Estado": None}]
protection_df = pd.DataFrame(p_rows).astype({"Instalaciones": "string", "Relé": "string", "Señalización": "string", "Interruptor": "string", "Estado": "string"})
m_rows = []

for row in draft.get("maniobras", []):
    dt = local_dt(row["ocurrido_en"])
    m_rows.append({
        "id": row["id"],
        "Hora": dt.strftime("%H:%M"),
        "Maniobra": row["accion"],
    })

if not m_rows:
    m_rows = [{
        "id": "",
        "Hora": "",
        "Maniobra": "",
    }]

maneuver_df = pd.DataFrame(m_rows).astype("string")
from decimal import Decimal, InvalidOperation

prefalla_guardada = {
    fila["equipo_id"]: fila
    for fila in draft.get("prefalla", [])
}

prefalla_rows = []

for equipo in context.get("equipos", []):
    codigo = equipo["codigo"]

    # Grupos hidráulicos o térmicos.
    if not re.match(r"^(GH|GT)", codigo, flags=re.IGNORECASE):
        continue

    anterior = prefalla_guardada.get(equipo["id"], {})
    estado_anterior = anterior.get("estado_previo", "")
    potencia_anterior = anterior.get("potencia_previa_mw")

    if estado_anterior.upper() == "PARALIZADO":
        estado_visible = "Paralizado"
    elif potencia_anterior is not None:
        estado_visible = "Con potencia"
    elif estado_anterior.upper() == "SIN_COMPLETAR":
        estado_visible = "Sin completar"
    else:
        # En eventos nuevos, cada grupo empieza en Paralizado como valor inicial.
        estado_visible = "Paralizado"

    prefalla_rows.append({
        "equipo_id": equipo["id"],
        "Grupo": codigo,
        "Estado": estado_visible,
        "Potencia MW": (
            format(Decimal(str(potencia_anterior)).normalize(), "f")
            if potencia_anterior is not None
            else ""
        ),
    })

prefalla_df = pd.DataFrame(
    prefalla_rows,
    columns=["equipo_id", "Grupo", "Estado", "Potencia MW"],
)

prefalla_df = prefalla_df.astype({
    "equipo_id": "string",
    "Grupo": "string",
    "Estado": "string",
    "Potencia MW": "string",
})

with st.form("full_event_" + editor_key):
    st.subheader("Datos del evento")
    cols = st.columns(2)
    date = cols[0].date_input("Fecha del hecho", value=occurrence.date())
    hour = cols[1].time_input("Hora del hecho — Perú", value=occurrence.time().replace(tzinfo=None), step=60)
    kind = draft.get("tipo") or (
        "Otra ocurrencia"
        if "Otra ocurrencia" in types
        else types[0]
    )
    # Se conserva la selección histórica para ediciones; los eventos nuevos no
    # muestran un campo redundante con la configuración pre-falla y maniobras.
    selected = draft.get("equipos", [])
    st.subheader("CONFIGURACIÓN PRE-FALLA")

    st.caption(
        "Selecciona el estado de cada grupo. "
        "Si eliges Con potencia, escribe el valor en MW. "
        "Para Paralizado o Sin completar, deja la potencia vacía."
    )
    
    prefalla_editada = st.data_editor(
        prefalla_df,
        key="prefalla_" + editor_key,
        num_rows="fixed",
        hide_index=True,
        width="stretch",
        column_config={
            "equipo_id": None,
            "Grupo": st.column_config.TextColumn(
                disabled=True
            ),
            "Estado": st.column_config.SelectboxColumn(
                options=[
                    "Sin completar",
                    "Paralizado",
                    "Con potencia",
                ],
                required=True,
            ),
            "Potencia MW": st.column_config.TextColumn(
                help="Si eliges Con potencia, escribe el valor en MW. Ejemplo: 0.5.",
            ),
        },
    )
    cause = st.text_area("CAUSA DE LA FALLA", value=draft.get("causa_inicial") or "", max_chars=10000,
                         help="Escribe la causa reportada; si todavía se desconoce, puedes dejarla vacía.")
    description = st.text_area(
        "DESCRIPCIÓN",
        value=draft.get("descripcion") or "",
        max_chars=10000,
        height=130,
        help="Describe lo ocurrido e identifica el grupo o equipo involucrado, por ejemplo GH-01.",
    )
    st.subheader("SEÑALIZACIÓN DE LAS PROTECCIONES")
    st.caption("Relé, señalización e interruptor pueden quedar vacíos. Si registras una fila, selecciona Abierto o Cerrado. Usa + para añadir filas.")
    protections = st.data_editor(protection_df, key="protections_" + editor_key, num_rows="dynamic", hide_index=True,
        width="stretch",
        column_config={
            "Instalaciones": st.column_config.TextColumn(default=install, disabled=True),
            "Estado": st.column_config.SelectboxColumn(options=["Abierto", "Cerrado"]),
        })
    st.subheader("MANIOBRAS REALIZADAS PARA NORMALIZAR EL SERVICIO")
    st.caption(
        "Añade una fila por maniobra con +. "
        "Introduce la hora HH:MM y la descripción en orden "
        "cronológico. Si la hora retrocede, se considera "
        "que la secuencia continúa al día siguiente."
    )
    maneuvers = st.data_editor(maneuver_df, key="maneuvers_" + editor_key, num_rows="dynamic", hide_index=True,
        width="stretch", column_config={"id": None, "Hora": st.column_config.TextColumn(help="Ejemplo: 08:45"),
        "Maniobra": st.column_config.TextColumn(width="large")})
    st.subheader("OBSERVACIONES")
    observations = st.text_area("Texto opcional", value=draft.get("observaciones") or "", max_chars=10000)
    st.caption("Las fotografías se añaden al evento guardado en el apartado inferior.")
    submitted = st.form_submit_button("Guardar evento", type="primary")

if submitted:
    try:
        if not description.strip():
            raise ValueError("Completa la descripción.")
        dt = datetime.combine(date, hour, tzinfo=zone)
        p_list = []
        for row in protections.to_dict("records"):
            fields = {"rele": clean_text(row.get("Relé")), "senalizacion": clean_text(row.get("Señalización")),
                      "interruptor": clean_text(row.get("Interruptor")), "estado": clean_text(row.get("Estado"))}
            if not any(fields.values()):
                continue
            if fields["estado"] not in ("Abierto", "Cerrado"):
                raise ValueError("Selecciona Abierto o Cerrado en cada fila de protecciones.")
            p_list.append(fields)
        m_list = []
        dia_maniobra = date
        hora_anterior = hour

        for row in maneuvers.to_dict("records"):
            action = clean_text(row.get("Maniobra"))
            clock = clean_text(row.get("Hora"))

            if not action and not clock:
                continue

            if not action:
                raise ValueError(
                    "Completa el texto de cada maniobra."
                )

            try:
                hora_maniobra = datetime.strptime(
                    clock, "%H:%M"
                ).time()
            except ValueError:
                raise ValueError(
                    "Introduce la hora como HH:MM. "
                    "Ejemplo: 08:45."
                ) from None

            if hora_maniobra < hora_anterior:
                dia_maniobra += timedelta(days=1)

            when = datetime.combine(
                dia_maniobra,
                hora_maniobra,
                tzinfo=zone,
            )

            if when.timestamp() > time.time() + 300:
                raise ValueError(
                    "Revisa el orden de las horas: "
                    "una maniobra quedó en el futuro."
                )

            m_list.append({
                "id": clean_text(row.get("id")) or str(uuid4()),
                "ocurrido_en": when.isoformat(),
                "accion": action,
            })

            hora_anterior = hora_maniobra
        prefalla_list = []

        estados = {
            "Sin completar": "SIN_COMPLETAR",
            "Paralizado": "PARALIZADO",
            "Con potencia": "CON_POTENCIA",
        }

        for fila in prefalla_editada.to_dict("records"):
            estado = clean_text(fila.get("Estado"))
            valor = clean_text(fila.get("Potencia MW"))
            tiene_valor = bool(valor)

            if estado not in estados:
                raise ValueError(
                    f"Selecciona el estado de {fila['Grupo']}."
                )

            potencia = None

            if estado == "Con potencia":
                if not tiene_valor:
                    raise ValueError(
                        f"Ingresa la potencia de {fila['Grupo']}."
                    )

                try:
                    decimal = Decimal(str(valor))
                except InvalidOperation:
                    raise ValueError(
                        f"Potencia no válida en {fila['Grupo']}."
                    ) from None

                if (
                    not decimal.is_finite()
                    or decimal < 0
                    or decimal.as_tuple().exponent < -6
                ):
                    raise ValueError(
                        f"La potencia de {fila['Grupo']} debe ser positiva "
                        "y tener como máximo seis decimales."
                    )

                potencia = format(decimal.normalize(), "f")

            elif tiene_valor:
                raise ValueError(
                    f"Borra la potencia de {fila['Grupo']} "
                    f"porque elegiste {estado}."
                )

            prefalla_list.append({
                "equipo_id": fila["equipo_id"],
                "estado": estados[estado],
                "potencia_mw": potencia,
            })

        payload = {
            "id": draft.get("id"),
            "revision": draft["revision"],
            "ocurrido_en": dt.isoformat(),
            "tipo": kind,
            "equipos": selected,
            "causa": cause.strip(),
            "descripcion": description.strip(),
            "protecciones": p_list,
            "maniobras": m_list,
            "observaciones": observations.strip(),
            "prefalla": prefalla_list,
        }
        st.session_state.v3_pending = {"key": str(uuid4()), "data": payload}
        save_pending()
    except ValueError as exc:
        st.error(str(exc))

st.divider()
st.subheader("Fotografías de observaciones")
cloud_ready = all(st.secrets.get(k) for k in ("CLOUDINARY_CLOUD_NAME", "CLOUDINARY_API_KEY", "CLOUDINARY_API_SECRET"))
if not draft.get("id"):
    st.info("Guarda primero el evento para adjuntar sus fotografías.")
elif not cloud_ready:
    st.info("Para activar las fotos, el administrador debe completar los tres Secrets de Cloudinary indicados en LEEME.")
else:
    st.caption("Guarda primero los cambios de texto y maniobras. Luego adjunta las fotos: al terminar se recargará el evento guardado. JPEG, PNG o WEBP, hasta 10 MB por foto.")
    files = st.file_uploader("Adjuntar fotografías", type=["jpg", "jpeg", "png", "webp"], accept_multiple_files=True, key="files_" + editor_key)
    camera = None
    with st.expander("Tomar una fotografía"):
        camera = st.camera_input("Cámara", key="camera_" + editor_key)
    caption = st.text_input("Descripción opcional para estas fotografías", key="caption_" + editor_key)
    if st.button("Guardar fotografías"):
        items = list(files or []) + ([camera] if camera else [])
        if not items:
            st.warning("Selecciona o toma una fotografía.")
        else:
            failed = False
            for item in items:
                try:
                    raw = validate_image(item.getvalue())
                    # Comprobar autorización antes de subir, no solamente al registrar metadatos.
                    call("evento_obtener_v4", p_evento=draft["id"])
                    photo = upload(raw, context["central_id"], draft["id"], caption, st.secrets)
                    call("foto_asociar_v3", p_evento=draft["id"], p_foto=photo)
                    st.success("Fotografía guardada: " + item.name)
                except Exception:
                    failed = True
                    st.error("No se confirmó una fotografía. Comprueba formato, tamaño y Cloudinary; vuelve a pulsar Guardar fotografías para reintentar sin duplicarla.")
            if not failed:
                try:
                    set_draft(call("evento_obtener_v4", p_evento=draft["id"]))
                    st.rerun()
                except ErrorRPC as exc:
                    st.error(str(exc))
    for photo in draft.get("fotos", []):
        try:
            st.image(signed_url(photo, st.secrets), caption=photo.get("descripcion") or "Evidencia del evento", width=360)
        except Exception:
            st.caption("No se pudo mostrar una evidencia guardada.")
from reports import generar_word

st.divider()

with st.expander(
    "Generar informe Word — supervisor / coordinador",
    expanded=False,
):
    sesion_supervisor = st.session_state.get(
        "supervisor_auth"
    )

    if (
        sesion_supervisor
        and sesion_supervisor["vence"] <= time.time()
    ):
        st.session_state.pop("supervisor_auth", None)
        st.session_state.pop("word_generado", None)
        sesion_supervisor = None

    if not sesion_supervisor:
        with st.form(
            "login_supervisor",
            clear_on_submit=True,
        ):
            correo_supervisor = st.text_input(
                "Correo del supervisor o coordinador"
            )
            clave_supervisor = st.text_input(
                "Contraseña",
                type="password",
            )
            ingresar_supervisor = st.form_submit_button(
                "Ingresar para generar informes"
            )
        if ingresar_supervisor:
            try:
                respuesta = requests.post(
                    f"{URL}/auth/v1/token",
                    params={"grant_type": "password"},
                    headers={
                        "apikey": KEY,
                        "Content-Type": "application/json",
                    },
                    json={
                        "email": correo_supervisor.strip(),
                        "password": clave_supervisor,
                    },
                    timeout=(10, 30),
                )
                respuesta.raise_for_status()
                autenticacion = respuesta.json()
                st.session_state.supervisor_auth = {
                    "access_token": autenticacion["access_token"],
                    "vence": time.time() + int(
                        autenticacion.get("expires_in", 3600)
                    ),
                }
                st.rerun()
            except Exception:
                st.error(
                    "No se pudo iniciar sesión. Verifica el correo, la contraseña "
                    "y que el usuario exista en Supabase Authentication."
                )
    else:
        st.caption(
            "El permiso de supervisor/coordinador se valida en Supabase "
            "para la central del evento."
        )
        if st.button("Cerrar sesión de supervisor"):
            st.session_state.pop("supervisor_auth", None)
            st.session_state.pop("word_generado", None)
            st.session_state.pop("informe_solicitud", None)
            st.rerun()

        if not draft.get("id"):
            st.info(
                "Abre primero un evento guardado para generar su informe."
            )
        else:
            tipo_informe = st.selectbox(
                "Tipo de informe",
                ["IPF", "IFF"],
                key="tipo_informe_supervisor",
            )
            numero_informe = st.text_input(
                "Número del informe",
                max_chars=50,
                key="numero_informe_supervisor",
                help="Puedes dejarlo vacío para generar el documento sin número.",
            ).strip()
            recomendaciones = st.text_area(
                "RECOMENDACIONES",
                max_chars=5000,
                key="recomendaciones_informe",
                help="Campo opcional. Si lo dejas vacío, el informe mostrará Ninguno.",
            ).strip()

            if st.button(
                "Generar informe Word",
                type="primary",
                key="generar_informe_word",
            ):
                identidad = (
                    draft["id"],
                    tipo_informe,
                    numero_informe,
                    recomendaciones,
                )
                solicitud_guardada = st.session_state.get(
                    "informe_solicitud"
                )
                if not solicitud_guardada or solicitud_guardada["identidad"] != identidad:
                    solicitud_guardada = {
                        "identidad": identidad,
                        "id": str(uuid4()),
                    }
                    st.session_state.informe_solicitud = solicitud_guardada

                try:
                    respuesta = requests.post(
                        f"{URL}/rest/v1/rpc/informe_preparar_v5",
                        headers={
                            "apikey": KEY,
                            "Authorization": (
                                "Bearer "
                                + sesion_supervisor["access_token"]
                            ),
                            "Content-Type": "application/json",
                        },
                        json={
                            "p_evento": draft["id"],
                            "p_tipo": tipo_informe,
                            "p_numero": numero_informe,
                            "p_solicitud": solicitud_guardada["id"],
                            "p_recomendaciones": recomendaciones,
                        },
                        timeout=(10, 30),
                    )
                    respuesta.raise_for_status()
                    datos_informe = respuesta.json()
                    archivo = generar_word(datos_informe, st.secrets)
                    central_archivo = re.sub(
                        r"[^A-Za-z0-9_-]+",
                        "_",
                        str(datos_informe.get("central", "central")),
                    )
                    nombre_archivo = (
                        f"{tipo_informe}_{central_archivo}_"
                        f"{datos_informe.get('numero_informe') or 'SN'}_"
                        f"{draft['id'][:8]}.docx"
                    )
                    st.session_state.word_generado = {
                        "evento_id": draft["id"],
                        "nombre": nombre_archivo,
                        "bytes": archivo,
                    }
                    st.success("Informe Word generado.")
                except requests.HTTPError:
                    st.error(
                        "Supabase no autorizó la generación. Verifica que la cuenta "
                        "esté vinculada a una persona y tenga rol supervisor o coordinador "
                        "en la central de este evento."
                    )
                except Exception:
                    st.error(
                        "No se pudo generar el documento. Revisa la conexión y, "
                        "si el evento tiene fotos, la configuración de Cloudinary. "
                        "Puedes volver a intentar."
                    )

            word = st.session_state.get("word_generado")
            if word and word.get("evento_id") == draft.get("id"):
                st.download_button(
                    "Descargar informe Word",
                    data=word["bytes"],
                    file_name=word["nombre"],
                    mime=(
                        "application/vnd.openxmlformats-officedocument."
                        "wordprocessingml.document"
                    ),
                    key="descargar_informe_word",
                )
