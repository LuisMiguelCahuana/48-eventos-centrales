"""Portal autenticado para supervisión y coordinación."""
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import requests
import streamlit as st
import streamlit.components.v1 as components

from reports import generar_word

ZONA = ZoneInfo("America/Lima")
auth_recovery_component = components.declare_component(
    "eventos_auth_recovery", path=str(Path(__file__).parent / "auth_recovery")
)


def _rpc(url, key, access_token, nombre, payload=None):
    respuesta = requests.post(
        f"{url}/rest/v1/rpc/{nombre}",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        json=payload or {},
        timeout=(10, 30),
    )
    if not respuesta.ok:
        try:
            detalle = respuesta.json().get("message", "")
        except Exception:
            detalle = ""
        raise RuntimeError(detalle or f"Error de Supabase ({respuesta.status_code}).")
    return respuesta.json()


def _login(url, key, email, password):
    response = requests.post(
        f"{url}/auth/v1/token",
        params={"grant_type": "password"},
        headers={"apikey": key, "Content-Type": "application/json"},
        json={"email": email.strip(), "password": password},
        timeout=(10, 30),
    )
    if not response.ok:
        # Mostrar solo el mensaje/código de Auth; nunca imprimir la solicitud,
        # la contraseña ni los tokens devueltos por Supabase.
        try:
            detail = response.json()
        except ValueError:
            detail = {}
        message = (
            detail.get("msg")
            or detail.get("message")
            or detail.get("error_description")
            or detail.get("error")
            or "Supabase no devolvió detalles."
        ) if isinstance(detail, dict) else "Supabase no devolvió detalles."
        code = detail.get("code") if isinstance(detail, dict) else None
        suffix = f" · código: {code}" if code else ""
        raise RuntimeError(
            f"Supabase Auth respondió HTTP {response.status_code}: {message}{suffix}"
        )
    return response.json()


def _signup(url, key, name, email, password, requested_role):
    response = requests.post(
        f"{url}/auth/v1/signup",
        headers={"apikey": key, "Content-Type": "application/json"},
        json={
            "email": email.strip(),
            "password": password,
            "data": {
                "full_name": name.strip(),
                "requested_role": requested_role,
            },
        },
        timeout=(10, 30),
    )
    response.raise_for_status()
    return response.json()


def _request_password_recovery(url, key, email, redirect_to):
    response = requests.post(
        f"{url}/auth/v1/recover",
        params={"redirect_to": redirect_to},
        headers={"apikey": key, "Content-Type": "application/json"},
        json={"email": email.strip()},
        timeout=(10, 30),
    )
    if not response.ok:
        try:
            detail = response.json()
        except ValueError:
            detail = {}
        message = detail.get("msg") or detail.get("message") or "Supabase no pudo enviar la solicitud."
        raise RuntimeError(f"Supabase Auth respondió HTTP {response.status_code}: {message}")


def _update_recovered_password(url, key, access_token, password):
    response = requests.put(
        f"{url}/auth/v1/user",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        json={"password": password},
        timeout=(10, 30),
    )
    if not response.ok:
        try:
            detail = response.json()
        except ValueError:
            detail = {}
        message = detail.get("msg") or detail.get("message") or "Supabase no pudo actualizar la contraseña."
        raise RuntimeError(f"Supabase Auth respondió HTTP {response.status_code}: {message}")


def _app_redirect_url(secrets):
    # En Streamlit Cloud st.context.url devuelve la URL donde está abierta la app.
    # STREAMLIT_APP_URL queda como alternativa si el contexto no está disponible.
    current_url = ""
    try:
        current_url = str(st.context.url or "")
    except Exception:
        current_url = ""
    if not current_url:
        current_url = str(secrets.get("STREAMLIT_APP_URL", "")).strip()
    parts = urlsplit(current_url)
    if parts.scheme not in ("https", "http") or not parts.netloc:
        return ""
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", "recovery=1", ""))


def render_staff_portal(url, key, secrets):
    st.header("Supervisor / Coordinador")

    # Supabase devuelve el token de recuperación en el fragmento (#) de la URL.
    # El componente del navegador lo entrega a esta sesión y limpia el fragmento.
    recovery = auth_recovery_component(key="auth_recovery_fragment", default=None)
    if isinstance(recovery, dict):
        if recovery.get("type") == "recovery" and recovery.get("access_token"):
            st.session_state.password_recovery_token = recovery["access_token"]
        elif recovery.get("error"):
            st.session_state.password_recovery_error = recovery.get("error_description") or recovery.get("error")

    if st.session_state.get("password_reset_done"):
        st.success("Contraseña actualizada. Ya puedes iniciar sesión con la nueva contraseña.")
        if st.button("Volver al inicio de sesión", key="reset_done_back"):
            st.session_state.pop("password_reset_done", None)
            st.rerun()
        return

    recovery_token = st.session_state.get("password_recovery_token")
    if recovery_token:
        st.info("Enlace de recuperación validado. Define una contraseña nueva.")
        with st.form("set_recovered_password", clear_on_submit=True):
            new_password = st.text_input("Nueva contraseña", type="password", help="Usa al menos 8 caracteres.")
            repeat_password = st.text_input("Repite la nueva contraseña", type="password")
            save_password = st.form_submit_button("Guardar nueva contraseña", type="primary")
        if save_password:
            if len(new_password) < 8:
                st.error("La contraseña debe tener al menos 8 caracteres.")
            elif new_password != repeat_password:
                st.error("Las contraseñas no coinciden.")
            else:
                try:
                    _update_recovered_password(url, key, recovery_token, new_password)
                    st.session_state.pop("password_recovery_token", None)
                    st.session_state.pop("password_recovery_error", None)
                    st.session_state.password_reset_done = True
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))
                    st.caption("Si el enlace venció o ya se usó, solicita otro desde esta pantalla.")
        return

    if st.session_state.get("password_recovery_error"):
        st.error("El enlace no es válido o ya venció. Solicita uno nuevo. Detalle: " + str(st.session_state.pop("password_recovery_error")))

    session = st.session_state.get("staff_session")
    if session and session["expires_at"] <= datetime.now().timestamp():
        st.session_state.pop("staff_session", None)
        session = None

    if not session:
        login_tab, signup_tab = st.tabs(["Iniciar sesión", "Crear cuenta por primera vez"])
        with login_tab:
            with st.form("staff_login", clear_on_submit=True):
                email = st.text_input("Correo electrónico")
                password = st.text_input("Contraseña", type="password")
                submitted = st.form_submit_button("Ingresar")
            if submitted:
                try:
                    auth = _login(url, key, email, password)
                    st.session_state.staff_session = {
                        "access_token": auth["access_token"],
                        "expires_at": datetime.now().timestamp() + int(auth.get("expires_in", 3600)),
                    }
                    st.rerun()
                except requests.RequestException as exc:
                    st.error(f"No se pudo conectar con Supabase Auth: {exc}")
                except Exception as exc:
                    st.error(f"No se pudo iniciar sesión: {exc}")
            with st.expander("¿Olvidaste tu contraseña?"):
                with st.form("staff_password_recovery", clear_on_submit=True):
                    recovery_email = st.text_input("Correo de la cuenta")
                    request_recovery = st.form_submit_button("Enviar enlace de recuperación")
                if request_recovery:
                    if not recovery_email.strip():
                        st.error("Escribe el correo de la cuenta.")
                    else:
                        redirect_to = _app_redirect_url(secrets)
                        if not redirect_to:
                            st.error("No pude determinar la URL pública de Streamlit. Añade STREAMLIT_APP_URL a Secrets con la URL de tu aplicación.")
                        else:
                            try:
                                _request_password_recovery(url, key, recovery_email, redirect_to)
                                st.success("Si el correo corresponde a una cuenta, Supabase enviará el enlace. Revisa también spam.")
                            except requests.RequestException:
                                st.error("No se pudo conectar con Supabase para solicitar la recuperación.")
                            except Exception as exc:
                                st.error(str(exc))
        with signup_tab:
            with st.form("staff_signup", clear_on_submit=True):
                name = st.text_input("Nombres y apellidos")
                email_new = st.text_input("Correo electrónico")
                requested_role = st.selectbox(
                    "Rol solicitado",
                    ["supervisor", "coordinador"],
                    format_func=lambda role: "Supervisor" if role == "supervisor" else "Coordinador",
                )
                password_new = st.text_input("Crear contraseña", type="password", help="Mínimo 8 caracteres.")
                password_confirm = st.text_input("Repetir contraseña", type="password")
                submitted_new = st.form_submit_button("Crear cuenta")
            if submitted_new:
                if not name.strip() or not email_new.strip():
                    st.error("Completa el nombre y el correo.")
                elif len(password_new) < 8 or password_new != password_confirm:
                    st.error("La contraseña debe tener al menos 8 caracteres y ambas deben coincidir.")
                else:
                    try:
                        auth = _signup(url, key, name, email_new, password_new, requested_role)
                        if auth.get("access_token"):
                            st.session_state.staff_session = {
                                "access_token": auth["access_token"],
                                "expires_at": datetime.now().timestamp() + int(auth.get("expires_in", 3600)),
                            }
                            st.rerun()
                        st.success("Cuenta creada. Confirma tu correo si Supabase lo solicita. El administrador debe aprobar el rol solicitado y habilitar el acceso a las centrales.")
                    except Exception:
                        st.error("No se pudo crear la cuenta. Verifica el correo o si ya está registrado.")
        return

    token = session["access_token"]
    try:
        perfil = _rpc(url, key, token, "personal_contexto_v1")
        centrales = _rpc(url, key, token, "supervisor_centrales_v1") or []
    except Exception as exc:
        st.error(str(exc) or "La cuenta todavía no está habilitada como supervisor o coordinador.")
        if st.button("Cerrar sesión"):
            st.session_state.pop("staff_session", None)
            st.rerun()
        return

    st.success(f"Bienvenido: {perfil.get('nombre')} · Rol: {perfil.get('rol')}")
    if st.button("Cerrar sesión de supervisor/coordinador"):
        st.session_state.pop("staff_session", None)
        st.session_state.pop("staff_event", None)
        st.rerun()

    if not centrales:
        st.warning("No hay centrales activas configuradas.")
        return

    with st.expander("Configurar correlativo global de informes", expanded=False):
        try:
            config_numero = _rpc(url, key, token, "informe_correlativo_configuracion_v1")
            siguiente_configurado = int(config_numero["siguiente_numero"])
            st.caption(
                "La numeración es compartida por todas las centrales y tipos de informe. "
                "El mismo evento y tipo conserva su número si vuelves a generar el Word."
            )
            st.write(f"Próximo número disponible: **{siguiente_configurado:03d}**")
            with st.form("configurar_correlativo_informes"):
                st.caption("Escribe 1 para iniciar en 001, 2 para iniciar en 002, etc.")
                nuevo_siguiente = st.number_input(
                    "Número inicial o siguiente número",
                    min_value=siguiente_configurado,
                    value=siguiente_configurado,
                    step=1,
                    help="Puedes iniciar en 001 antes del primer informe. Por seguridad, no se permite retroceder a números ya usados.",
                )
                guardar_correlativo = st.form_submit_button("Guardar numeración")
            if guardar_correlativo:
                actualizado = _rpc(
                    url, key, token, "informe_correlativo_configurar_v1",
                    {"p_siguiente_numero": int(nuevo_siguiente)},
                )
                st.success(
                    f"Numeración guardada. El próximo informe recibirá "
                    f"{int(actualizado['siguiente_numero']):03d}."
                )
                st.rerun()
        except Exception as exc:
            st.error(str(exc))

    central = st.selectbox(
        "Central",
        centrales,
        format_func=lambda c: f"{c['unidad_negocio']} · CH {c['nombre']}",
        key="staff_central",
    )
    hoy = datetime.now(ZONA).date()
    col1, col2 = st.columns(2)
    desde = col1.date_input("Desde", value=hoy - timedelta(days=30), key="staff_desde")
    hasta = col2.date_input("Hasta", value=hoy, key="staff_hasta")
    if desde > hasta:
        st.error("La fecha inicial no puede ser posterior a la fecha final.")
        return

    if st.button("Buscar eventos", key="staff_buscar"):
        try:
            st.session_state.staff_events = _rpc(
                url, key, token, "supervisor_eventos_listar_v1",
                {"p_central": central["id"], "p_desde": desde.isoformat(), "p_hasta": hasta.isoformat()},
            ) or []
            st.session_state.pop("staff_event", None)
        except Exception as exc:
            st.error(str(exc))

    events = st.session_state.get("staff_events", [])
    events = [e for e in events if e.get("central_id") == central["id"]]
    if not events:
        st.info("Busca eventos del periodo seleccionado para revisar o modificar.")
        return

    event_index = st.selectbox(
        "Evento registrado",
        range(len(events)),
        format_func=lambda i: (
            datetime.fromisoformat(events[i]["ocurrido_en"].replace("Z", "+00:00"))
            .astimezone(ZONA).strftime("%d/%m/%Y %H:%M")
            + " · " + (events[i].get("descripcion") or "")[:90]
        ),
        key="staff_event_index",
    )
    event = events[event_index]
    st.caption("Puedes corregir la causa, descripción, observaciones y recomendaciones del evento.")
    edit_keys = {
        "causa": f"staff_edit_cause_{event['id']}",
        "descripcion": f"staff_edit_description_{event['id']}",
        "observaciones": f"staff_edit_observations_{event['id']}",
        "recomendaciones": f"staff_edit_recommendations_{event['id']}",
    }
    original = {
        "causa": event.get("causa_inicial") or "",
        "descripcion": event.get("descripcion") or "",
        "observaciones": event.get("observaciones") or "",
        "recomendaciones": event.get("recomendaciones") or "",
    }
    cause = st.text_area("CAUSA DE LA FALLA", value=original["causa"], max_chars=10000, key=edit_keys["causa"])
    description = st.text_area("DESCRIPCIÓN", value=original["descripcion"], max_chars=10000, height=150, key=edit_keys["descripcion"])
    observations = st.text_area("OBSERVACIONES", value=original["observaciones"], max_chars=10000, key=edit_keys["observaciones"])
    recommendations = st.text_area("RECOMENDACIONES", value=original["recomendaciones"], max_chars=5000, key=edit_keys["recomendaciones"])
    current = {
        "causa": cause,
        "descripcion": description,
        "observaciones": observations,
        "recomendaciones": recommendations,
    }
    has_changes = any(current[field] != original[field] for field in original)
    save_edit = st.button(
        "Guardar modificaciones",
        disabled=not has_changes,
        key=f"staff_edit_save_{event['id']}",
    )
    if st.session_state.pop("staff_edit_saved_event", None) == event["id"]:
        st.success("Cambios guardados. El formulario sigue abierto.")
    if save_edit:
        try:
            _rpc(url, key, token, "supervisor_evento_actualizar_v1", {
                "p_evento": event["id"],
                "p_datos": {
                    "causa": cause.strip(), "descripcion": description.strip(),
                    "observaciones": observations.strip(), "recomendaciones": recommendations.strip(),
                },
            })
            event.update({
                "causa_inicial": cause.strip(),
                "descripcion": description.strip(),
                "observaciones": observations.strip(),
                "recomendaciones": recommendations.strip(),
            })
            st.session_state.staff_edit_saved_event = event["id"]
            st.rerun()
        except Exception as exc:
            st.error(str(exc))

    st.divider()
    st.subheader("Generar informe Word")
    tipo = st.selectbox("Tipo de informe", ["IPF", "IFF"], key="staff_tipo_informe")
    if st.button("Generar informe Word", type="primary", key="staff_generar_word"):
        try:
            identidad = (event["id"], tipo)
            solicitud = st.session_state.get("staff_report_request")
            if not solicitud or solicitud.get("identity") != identidad:
                solicitud = {"identity": identidad, "id": str(uuid4())}
                st.session_state.staff_report_request = solicitud
            snapshot = _rpc(url, key, token, "informe_preparar_v6", {
                "p_evento": event["id"], "p_tipo": tipo,
                "p_solicitud": solicitud["id"],
            })
            correlativo = _rpc(
                url, key, token, "informe_correlativo_asignar_v1",
                {"p_evento": event["id"], "p_tipo": tipo},
            )
            snapshot["numero_informe"] = correlativo["numero_informe"]
            word = generar_word(snapshot, secrets)
            fecha = datetime.fromisoformat(snapshot["ocurrido_en"].replace("Z", "+00:00")).astimezone(ZONA)
            nombre = (
                f"{tipo} N° {snapshot['numero_informe']} Evento CH "
                f"{snapshot['central']} {fecha:%d-%m-%Y}.docx"
            )
            st.session_state.staff_word = {"event_id": event["id"], "name": nombre, "bytes": word}
            st.success("Informe Word generado.")
        except Exception as exc:
            st.error(str(exc) or "No se pudo generar el informe. Revisa los permisos del usuario.")

    generated = st.session_state.get("staff_word")
    if generated and generated.get("event_id") == event["id"]:
        st.download_button(
            "Descargar informe Word", data=generated["bytes"],
            file_name=generated["name"],
            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            key="staff_download_word",
        )
