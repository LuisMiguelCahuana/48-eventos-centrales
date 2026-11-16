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
    for field in ("receipt", "pending_event", "form_id", "binding_context"):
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
    for field in ("receipt", "pending_event", "form_id"):
        st.session_state.pop(field, None)
    st.session_state.binding_context = binding

st.subheader(f"Central: {context['central']}")
st.caption(f"Dispositivo: {context['etiqueta']} · Registro sin identificación personal")
zone = ZoneInfo("America/Lima")


def send_pending():
    payload = dict(st.session_state.pending_event)
    payload["p_token"] = token
    try:
        result = rpc("dispositivo_registrar_evento", payload)
        if not isinstance(result, dict) or not result.get("evento_id"):
            raise ErrorRPC("No se recibió confirmación del registro.")
    except ErrorRPC as exc:
        st.error(str(exc))
        return
    st.session_state.receipt = result
    st.session_state.pop("pending_event", None)
    st.rerun()


if "receipt" in st.session_state:
    st.success("Evento guardado correctamente.")
    st.write("Código:", st.session_state.receipt["evento_id"])
    if st.button("Registrar otro evento", type="primary"):
        st.session_state.pop("receipt", None)
        st.session_state.pop("form_id", None)
        st.rerun()
elif "pending_event" in st.session_state:
    st.warning("Hay un envío sin confirmar. Reintenta para comprobarlo sin duplicarlo.")
    pending = st.session_state.pending_event
    st.write("Fecha:", datetime.fromisoformat(pending["p_fecha_hora"]).strftime("%d/%m/%Y %H:%M"))
    st.text(pending["p_descripcion"])
    if st.button("Reintentar el mismo envío", type="primary"):
        send_pending()
    st.caption("El envío pendiente vive en esta sesión. No cierres ni recargues la página hasta confirmarlo.")
else:
    st.session_state.setdefault("form_id", str(uuid4()))
    form_id = st.session_state.form_id
    equipment = {e["id"]: e["codigo"] for e in context.get("equipos", [])}
    types = context.get("tipos", [])
    if not types:
        st.error("El administrador debe cargar los tipos de evento.")
        st.stop()
    now = datetime.now(zone)
    with st.form("event_" + form_id):
        st.subheader("Registrar evento")
        date = st.date_input("Fecha del hecho", value=now.date())
        hour = st.time_input("Hora del hecho — Perú", value=now.time().replace(second=0, microsecond=0, tzinfo=None), step=60)
        kind = st.selectbox("Tipo de evento", types)
        selected = st.multiselect("Equipos afectados", list(equipment), format_func=equipment.get,
                                  help="Deja vacío para una ocurrencia general sin equipo específico.")
        description = st.text_area("Descripción de lo ocurrido", max_chars=10000, height=150)
        save = st.form_submit_button("Guardar evento", type="primary")
    if save:
        occurrence = datetime.combine(date, hour, tzinfo=zone)
        if not description.strip():
            st.warning("Escribe la descripción.")
        elif occurrence.timestamp() > time.time() + 300:
            st.warning("La fecha del hecho está en el futuro.")
        else:
            st.session_state.pending_event = {
                "p_clave": form_id, "p_fecha_hora": occurrence.isoformat(),
                "p_tipo": kind, "p_descripcion": description.strip(), "p_equipos": selected,
            }
            send_pending()
