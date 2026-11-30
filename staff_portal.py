"""Portal autenticado para supervisión y coordinación."""
from datetime import datetime, timedelta
import base64
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
from uuid import uuid4
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import requests
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from reports import generar_word
from photos import signed_url

ZONA = ZoneInfo("America/Lima")
auth_recovery_component = components.declare_component(
    "eventos_auth_recovery", path=str(Path(__file__).parent / "auth_recovery")
)



def _rpc(url, key, access_token, nombre, payload=None):
    respuesta = requests.post(
        f"{url.rstrip('/')}/rest/v1/rpc/{nombre}",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        json=payload or {},
        timeout=(15, 60),
    )

    try:
        resultado = respuesta.json()
    except ValueError:
        resultado = respuesta.text

    if not respuesta.ok:
        if isinstance(resultado, dict):
            mensaje = resultado.get("message", "Error RPC")
            codigo = resultado.get("code", "")
            detalle = resultado.get("details", "")
            pista = resultado.get("hint", "")

            raise RuntimeError(
                f"RPC {nombre} falló "
                f"(HTTP {respuesta.status_code}, código {codigo}): "
                f"{mensaje}. Detalle: {detalle}. Pista: {pista}"
            )

        raise RuntimeError(
            f"RPC {nombre} falló (HTTP {respuesta.status_code}): "
            f"{resultado}"
        )

    return resultado



def _hora_informe_obtener(url, key, access_token, evento_id):
    """Obtiene la hora de elaboración persistida para un evento."""
    response = requests.get(
        f"{url.rstrip('/')}/rest/v1/informe_horas_elaboracion",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {access_token}",
            "Accept-Profile": "operaciones",
            "Accept": "application/json",
        },
        params={"evento_id": f"eq.{evento_id}", "select": "hora_elaboracion"},
        timeout=(10, 30),
    )
    if not response.ok:
        raise RuntimeError(
            "No se pudo consultar la hora guardada. Verifica que hayas ejecutado "
            "el SQL de creación de operaciones.informe_horas_elaboracion en Supabase. "
            f"Detalle: HTTP {response.status_code} {response.text[:500]}"
        )
    rows = response.json() or []
    if not rows:
        return ""
    value = str(rows[0].get("hora_elaboracion") or "")
    return value[:5]


def _hora_informe_guardar(url, key, access_token, evento_id, hora):
    """Inserta o actualiza la hora de elaboración de un evento."""
    response = requests.post(
        f"{url.rstrip('/')}/rest/v1/informe_horas_elaboracion",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
            "Content-Profile": "operaciones",
            "Prefer": "resolution=merge-duplicates,return=representation",
        },
        params={"on_conflict": "evento_id"},
        json={"evento_id": evento_id, "hora_elaboracion": hora},
        timeout=(10, 30),
    )
    if not response.ok:
        raise RuntimeError(
            "No se pudo guardar la hora en Supabase. Verifica que hayas ejecutado "
            "el SQL de creación de operaciones.informe_horas_elaboracion. "
            f"Detalle: HTTP {response.status_code} {response.text[:500]}"
        )
    return True


def _login(url, key, email, password):
    """
    Inicia sesión con Supabase Auth usando correo y contraseña.
    Normaliza el correo y evita exponer contraseñas o tokens en los errores.
    """
    base_url = str(url).strip().rstrip("/")
    normalized_email = str(email or "").strip().lower()

    if not normalized_email:
        raise ValueError("Escribe el correo electrónico.")
    if not password:
        raise ValueError("Escribe la contraseña.")

    response = requests.post(
        f"{base_url}/auth/v1/token",
        params={"grant_type": "password"},
        headers={
            "apikey": str(key).strip(),
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        json={
            "email": normalized_email,
            "password": password,
        },
        timeout=(10, 30),
    )

    try:
        detail = response.json()
    except ValueError:
        detail = {}

    if not response.ok:
        if isinstance(detail, dict):
            message = (
                detail.get("msg")
                or detail.get("message")
                or detail.get("error_description")
                or detail.get("error")
                or "Supabase no devolvió detalles."
            )
            code = detail.get("code")
        else:
            message = "Supabase no devolvió detalles."
            code = None

        suffix = f" · código: {code}" if code else ""
        raise RuntimeError(
            f"Supabase Auth respondió HTTP {response.status_code}: "
            f"{message}{suffix}"
        )

    if not isinstance(detail, dict) or not detail.get("access_token"):
        raise RuntimeError(
            "Supabase respondió sin entregar un token de acceso. "
            "Verifica la configuración de autenticación del proyecto."
        )

    return detail

def _signup(url, key, name, email, password, requested_role):
    response = requests.post(
        f"{url}/auth/v1/signup",
        headers={"apikey": key, "Content-Type": "application/json"},
        json={
            "email": email.strip().lower(),
            "password": password,
            "data": {
                "full_name": name.strip(),
                # Este rol NO concede permisos por sí solo.
                # El trigger de Supabase lo contrasta con la invitación
                # registrada en operaciones.invitaciones_personal.
                "requested_role": requested_role,
            },
        },
        timeout=(10, 30),
    )
    if not response.ok:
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
            f"No se pudo crear la cuenta (HTTP {response.status_code}): {message}{suffix}"
        )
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
            st.info(
                "El registro está reservado para correos previamente autorizados por el administrador. "
                "Selecciona el rol que fue asignado a tu correo en la invitación. "
                "La selección por sí sola no concede permisos."
            )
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
                        else:
                            st.success(
                                "Cuenta creada y solicitud validada por la invitación. "
                                "Si Supabase tiene activada la confirmación de correo, "
                                "revisa tu bandeja de entrada y confirma la dirección. "
                                "Después podrás iniciar sesión; no necesitas una aprobación manual adicional."
                            )
                    except Exception as exc:
                        st.error(str(exc))
                        st.caption(
                            "Si el mensaje indica que no existe una invitación válida, "
                            "verifica que el correo coincida exactamente con el autorizado "
                            "y que la invitación no haya sido utilizada ni revocada."
                        )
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

    with st.expander("Numeración de informes por año", expanded=False):
        st.caption(
            "Configura el próximo correlativo anual antes de asignar nuevos eventos. "
            "La numeración pertenece al evento: IPF e IFF siempre usan el mismo número."
        )
        anio_config = st.number_input(
            "Año de numeración", min_value=2020, max_value=2100,
            value=datetime.now(ZONA).year, step=1, key="staff_anio_numero",
        )
        try:
            config = _rpc(url, key, token, "informe_correlativo_anual_estado_v1", {"p_anio": int(anio_config)})
            st.write(f"Último número reservado: **{int(config['ultimo_numero']):03d}-{int(anio_config)}**")
            st.write(f"Siguiente número disponible: **{int(config['siguiente_numero']):03d}-{int(anio_config)}**")
            with st.form("numeracion_anual_form"):
                nuevo_siguiente = st.number_input(
                    "Próximo número para nuevos eventos", min_value=int(config["siguiente_numero"]),
                    value=int(config["siguiente_numero"]), step=1,
                    help="No se pueden reutilizar números ni reducir el correlativo.",
                )
                guardar_numero = st.form_submit_button("Guardar próximo número")
            if guardar_numero:
                resp = _rpc(url, key, token, "informe_correlativo_anual_configurar_v1", {
                    "p_anio": int(anio_config), "p_siguiente_numero": int(nuevo_siguiente),
                })
                st.success(f"Numeración configurada: próximo {int(resp['siguiente_numero']):03d}-{int(anio_config)}")
                st.rerun()
        except Exception as exc:
            st.error(f"No se pudo consultar o configurar el correlativo anual: {exc}")
            st.caption("Ejecuta primero el SQL incluido en el paquete en Supabase.")

    hoy = datetime.now(ZONA).date()
    # Filtros de búsqueda en una sola fila para aprovechar mejor el espacio.
    col_central, col_desde, col_hasta, col_buscar = st.columns(
        [2.2, 1.0, 1.0, 0.9],
        vertical_alignment="bottom",
    )
    central = col_central.selectbox(
        "Central",
        centrales,
        format_func=lambda c: f"{c['unidad_negocio']} · CH {c['nombre']}",
        key="staff_central",
    )
    desde = col_desde.date_input("Desde", value=hoy - timedelta(days=30), key="staff_desde")
    hasta = col_hasta.date_input("Hasta", value=hoy, key="staff_hasta")
    buscar_eventos = col_buscar.button("Buscar eventos", key="staff_buscar", use_container_width=True)
    if desde > hasta:
        st.error("La fecha inicial no puede ser posterior a la fecha final.")
        return

    if buscar_eventos:
        try:
            encontrados = _rpc(
                url, key, token, "supervisor_eventos_listar_v1",
                {"p_central": central["id"], "p_desde": desde.isoformat(), "p_hasta": hasta.isoformat()},
            ) or []
            # El servidor asigna/recupera el correlativo de cada evento una sola vez.
            # Se procesan en orden temporal para mantener un orden previsible.
            encontrados.sort(key=lambda e: (str(e.get("ocurrido_en") or ""), str(e.get("id") or "")))
            if len(encontrados) > 200:
                st.warning("La búsqueda tiene más de 200 eventos. Reduce el periodo para consultar todos los correlativos.")
            for item in encontrados[:200]:
                numero = _rpc(url, key, token, "informe_evento_numero_v1", {"p_evento": item["id"]})
                item["numero_documento"] = numero["numero_documento"]
            st.session_state.staff_events = encontrados
            st.session_state["staff_event_index"] = 0
            st.session_state.pop("_pending_staff_event_id", None)
            st.session_state.pop("staff_event", None)
            st.session_state.pop("staff_full_event", None)
        except Exception as exc:
            st.error(f"Error al buscar eventos y asignar sus correlativos: {exc}")

    events = st.session_state.get("staff_events", [])
    events = [e for e in events if e.get("central_id") == central["id"]]
    if not events:
        st.info("Busca eventos del periodo seleccionado para revisar o modificar.")
        return

    # Restaurar el evento editado antes de crear el selectbox.
    pending_event_id = st.session_state.pop("_pending_staff_event_id", None)
    if pending_event_id:
        restored_index = next(
            (i for i, item in enumerate(events) if item.get("id") == pending_event_id),
            None,
        )
        if restored_index is not None:
            st.session_state["staff_event_index"] = restored_index

    event_index = st.selectbox(
        "Evento registrado (número de informe · fecha y hora)",
        range(len(events)),
        format_func=lambda i: (
            "Informe N° " + str(events[i].get("numero_documento") or "PENDIENTE")
            + " | " + datetime.fromisoformat(events[i]["ocurrido_en"].replace("Z", "+00:00"))
                .astimezone(ZONA).strftime("%d/%m/%Y %H:%M")
            + " | " + (events[i].get("descripcion") or "")[:60]
        ),
        key="staff_event_index",
    )
    event_summary = events[event_index]
    event_id = event_summary["id"]
    cached_event = st.session_state.get("staff_full_event")
    if not isinstance(cached_event, dict) or cached_event.get("id") != event_id:
        try:
            cached_event = _rpc(
                url, key, token, "supervisor_evento_obtener_completo_v1",
                {"p_evento": event_id},
            )
            st.session_state.staff_full_event = cached_event
        except Exception as exc:
            st.error(f"No se pudo cargar el evento completo: {exc}")
            return
    event = st.session_state.staff_full_event
    if st.button("Recargar evento desde la base de datos", key=f"staff_reload_{event_id}"):
        try:
            st.session_state.staff_full_event = _rpc(
                url, key, token, "supervisor_evento_obtener_completo_v1",
                {"p_evento": event_id},
            )
            st.rerun()
        except Exception as exc:
            st.error(str(exc))

    if event.get("estado") == "anulado":
        st.warning("Este evento está anulado y no se puede modificar.")
    st.caption(
        f"Evento completo · {event.get('instalacion') or event.get('central') or central['nombre']} · "
        f"revisión {event.get('revision', 1)} · tipo: {event.get('tipo') or '—'}"
    )

    def _local_dt(value):
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(ZONA)

    def _clean(value):
        if value is None or pd.isna(value):
            return ""
        return str(value).strip()

    occurrence = _local_dt(event["ocurrido_en"])
    def _grupo_legible(codigo):
        import re
        match = re.fullmatch(r"(GH|GT)[- ]?(\d+)", str(codigo or "").strip(), flags=re.I)
        if not match:
            return codigo or ""
        nombre = "Grupo Hidráulico" if match.group(1).upper() == "GH" else "Grupo Térmico"
        return f"{nombre} - {match.group(2).zfill(2)}"

    prefalla_rows = []
    for row in event.get("prefalla") or []:
        raw_state = str(row.get("estado_previo") or "").upper()
        if raw_state == "PARALIZADO":
            state = "Paralizado"
        elif raw_state == "CON_POTENCIA" or row.get("potencia_previa_mw") is not None:
            state = "Con potencia"
        elif raw_state == "SIN_COMPLETAR":
            state = "Sin completar"
        else:
            state = "Paralizado"
        power = row.get("potencia_previa_mw")
        # Preferir la representación exacta capturada por el operador.
        original_power = row.get("potencia_previa_texto")
        shown_power = (
            str(original_power) if original_power is not None and str(original_power) != ""
            else (format(Decimal(str(power)).normalize(), "f") if power is not None else "")
        )
        prefalla_rows.append({
            "equipo_id": row["equipo_id"], "Grupo": _grupo_legible(row.get("codigo", "")),
            "Estado": state,
            "Potencia MW": shown_power,
        })
    prefalla_df = pd.DataFrame(prefalla_rows, columns=["equipo_id", "Grupo", "Estado", "Potencia MW"])
    for col in prefalla_df.columns:
        prefalla_df[col] = prefalla_df[col].astype("string")

    protection_rows = [{
        "Relé": row.get("rele") or "", "Señalización": row.get("senalizacion") or "",
        "Interruptor": row.get("interruptor") or "",
        "Estado": row.get("estado_interruptor") or "",
    } for row in (event.get("protecciones") or [])]
    if not protection_rows:
        protection_rows = [{"Relé": "", "Señalización": "", "Interruptor": "", "Estado": ""}]
    protection_df = pd.DataFrame(protection_rows).astype("string")

    maneuver_rows = []
    # Se conserva internamente cualquier valor histórico, aunque ya no se muestre
    # ni se edite la potencia en la sección de maniobras.
    potencia_maniobra_existente = {
        str(row.get("id")): row.get("potencia_mw")
        for row in (event.get("maniobras") or []) if row.get("id")
    }
    for row in event.get("maniobras") or []:
        maneuver_rows.append({
            "id": row.get("id") or "",
            "Hora": _local_dt(row["ocurrido_en"]).strftime("%H:%M"),
            "Maniobra": row.get("accion") or "",
        })
    if not maneuver_rows:
        maneuver_rows = [{"id": "", "Hora": "", "Maniobra": ""}]
    maneuver_df = pd.DataFrame(maneuver_rows).astype("string")

    original = {
        "fecha": occurrence.date().isoformat(),
        "hora": occurrence.strftime("%H:%M"),
        "causa": event.get("causa_inicial") or "",
        "descripcion": event.get("descripcion") or "",
        "observaciones": event.get("observaciones") or "",
        "recomendaciones": event.get("recomendaciones") or "",
        "prefalla": prefalla_rows,
        "protecciones": [{
            "rele": row.get("Relé") or "",
            "senalizacion": row.get("Señalización") or "",
            "interruptor": row.get("Interruptor") or "",
            "estado": row.get("Estado") or "",
        } for row in protection_rows],
        "maniobras": [{
            "id": row.get("id") or "", "Hora": row.get("Hora") or "",
            "Maniobra": row.get("Maniobra") or "",
        } for row in maneuver_rows],
    }

    with st.form(f"staff_full_edit_{event_id}_{event.get('revision', 1)}"):
        st.subheader("Datos del evento")
        col_fecha, col_hora = st.columns(2)
        fecha = col_fecha.date_input("Fecha del hecho", value=occurrence.date())
        hora_inicio = col_hora.time_input("Hora del hecho — Perú", value=occurrence.time().replace(tzinfo=None), step=60)

        causa = st.text_area("CAUSA DE LA FALLA", value=original["causa"], max_chars=10000)

        st.subheader("CONFIGURACIÓN PRE-FALLA")
        st.caption("Corrige el estado y la potencia de los grupos registrados en el evento.")
        prefalla_editada = st.data_editor(
            prefalla_df, key=f"staff_prefalla_{event_id}_{event.get('revision', 1)}",
            num_rows="fixed", hide_index=True, width="stretch",
            column_config={
                "equipo_id": None,
                "Grupo": st.column_config.TextColumn(disabled=True),
                "Estado": st.column_config.SelectboxColumn(
                    options=["Paralizado", "Con potencia", "Sin completar"], required=True,
                ),
                "Potencia MW": st.column_config.TextColumn(
                    help="Escribe la potencia tal como debe aparecer en el Word, por ejemplo 0.530. Se conservarán los ceros finales."
                ),
            },
        )
        st.subheader("DESCRIPCIÓN")
        st.caption("La hora se toma del evento. Registra el código de grupo y su detalle en columnas, igual que en Android. No es necesario completar todos los grupos.")
        # Conservar líneas vacías para mantener los espacios entre párrafos.
        desc_lineas = original["descripcion"].replace("\r\n", "\n").replace("\r", "\n").split("\n")
        desc_general_lineas = []
        desc_grupos = []
        patron_grupo = re.compile(
            r"(?<![A-Za-z0-9])((?:GH|GT)[- ]?\d+|GT\s+CAT\s+[^:]+|GT\s+Wilson|"
            r"PCR\s*\d+(?:\s*\([^)]*\))?|Señalización\s+PCR\s*\d+)\s*:",
            flags=re.I,
        )
        for line in desc_lineas:
            coincidencias_grupo = list(patron_grupo.finditer(line))
            if not coincidencias_grupo:
                # Los datos antiguos podían incluir HH:MM - al inicio del texto.
                if not desc_general_lineas:
                    line = re.sub(r"^\d{1,2}:\d{2}\s*-\s*", "", line)
                desc_general_lineas.append(line)
                continue

            # Recuperar texto general que esté antes del primer grupo en la misma línea.
            prefijo_general = line[:coincidencias_grupo[0].start()]
            if prefijo_general:
                desc_general_lineas.append(prefijo_general)

            # Cada código de grupo se convierte en una fila independiente del editor,
            # aunque el texto histórico haya guardado todos los grupos en una sola línea.
            for indice_grupo, coincidencia in enumerate(coincidencias_grupo):
                inicio_detalle = coincidencia.end()
                fin_detalle = (
                    coincidencias_grupo[indice_grupo + 1].start()
                    if indice_grupo + 1 < len(coincidencias_grupo)
                    else len(line)
                )
                desc_grupos.append({
                    "Grupo": coincidencia.group(1).strip(),
                    "Detalle": line[inicio_detalle:fin_detalle].strip(),
                })
        desc_general = st.text_area(
            "Descripción general",
            value="\n".join(desc_general_lineas).rstrip("\n"),
            max_chars=10000,
            help="Los saltos de línea y párrafos vacíos se conservarán en el informe Word.",
        )
        if not desc_grupos:
            desc_grupos = [{"Grupo": "", "Detalle": ""}]
        desc_df = pd.DataFrame(desc_grupos).astype("string")
        desc_editor = st.data_editor(
            desc_df, num_rows="dynamic", hide_index=True, width="stretch",
            key=f"staff_desc_{event_id}_{event.get('revision', 1)}",
            column_config={
                "Grupo": st.column_config.TextColumn(help="Ejemplo: GH-01, GT-02 o PCR391"),
                "Detalle": st.column_config.TextColumn(width="large", help="Ejemplo: No opera."),
            },
        )
        st.caption(f"Hora del evento: {hora_inicio.strftime('%H:%M')} (no se duplica en el texto del Word).")

        st.subheader("SEÑALIZACIÓN DE LAS PROTECCIONES")
        st.caption("Relé, señalización e interruptor pueden quedar vacíos. Si llenas una fila, selecciona Abierto o Cerrado.")
        protecciones_editadas = st.data_editor(
            protection_df, key=f"staff_protecciones_{event_id}_{event.get('revision', 1)}",
            num_rows="dynamic", hide_index=True, width="stretch",
            column_config={"Estado": st.column_config.SelectboxColumn(options=["Abierto", "Cerrado"])},
        )

        st.subheader("MANIOBRAS REALIZADAS PARA NORMALIZAR EL SERVICIO")
        st.caption("Una fila por maniobra. Si la hora retrocede, se entiende que continúa al día siguiente.")
        maniobras_editadas = st.data_editor(
            maneuver_df, key=f"staff_maniobras_{event_id}_{event.get('revision', 1)}",
            num_rows="dynamic", hide_index=True, width="stretch",
            column_config={
                "id": None,
                "Hora": st.column_config.TextColumn(help="Formato HH:MM, por ejemplo 08:45."),
                "Maniobra": st.column_config.TextColumn(width="large"),
            },
        )
        observaciones = st.text_area("OBSERVACIONES", value=original["observaciones"], max_chars=10000)
        recomendaciones = st.text_area("RECOMENDACIONES", value=original["recomendaciones"], max_chars=5000)
        guardar_evento = st.form_submit_button(
            "Guardar modificaciones", type="primary", disabled=event.get("estado") == "anulado"
        )

    if guardar_evento:
        try:
            desc_detalles = []
            for fila in desc_editor.to_dict("records"):
                grupo = _clean(fila.get("Grupo"))
                detalle = _clean(fila.get("Detalle"))
                if grupo and grupo.lower() != "<na>" and detalle and detalle.lower() != "<na>":
                    desc_detalles.append(f"{grupo}: {detalle}")
                elif detalle and detalle.lower() != "<na>":
                    desc_detalles.append(detalle)
            # Separar descripción general y grupos con una línea en blanco.
            # No eliminar los saltos internos escritos en el área de texto.
            descripcion_general = str(desc_general or "").replace("\r\n", "\n").replace("\r", "\n")
            descripcion_general = descripcion_general.rstrip("\n").strip(" \t")
            detalles_texto = [x for x in desc_detalles if x]
            # La descripción general conserva exactamente sus saltos de línea.
            # Cada detalle GH/GT se coloca en su propia línea, sin saltos internos.
            detalles_por_linea = [
                " ".join(str(item).splitlines()).strip() for item in detalles_texto
            ]
            detalles_por_linea = [item for item in detalles_por_linea if item]
            detalles_texto_final = "\n".join(detalles_por_linea)
            if descripcion_general and detalles_texto_final:
                descripcion = descripcion_general + "\n\n" + detalles_texto_final
            elif descripcion_general:
                descripcion = descripcion_general
            else:
                descripcion = detalles_texto_final
            if not descripcion.strip():
                raise ValueError("Completa la descripción del evento.")
            event_datetime = datetime.combine(fecha, hora_inicio, tzinfo=ZONA)
            if event_datetime.timestamp() > datetime.now(ZONA).timestamp() + 300:
                raise ValueError("La fecha y hora del evento no pueden quedar en el futuro.")

            state_map = {"Paralizado": "PARALIZADO", "Con potencia": "CON_POTENCIA", "Sin completar": "SIN_COMPLETAR"}
            prefalla_payload = []
            for row in prefalla_editada.to_dict("records"):
                state = _clean(row.get("Estado"))
                power_text = _clean(row.get("Potencia MW"))
                power = None
                if state not in state_map:
                    raise ValueError(f"Selecciona un estado para {row.get('Grupo')}.")
                if state == "Con potencia":
                    try:
                        power_decimal = Decimal(power_text)
                    except (InvalidOperation, TypeError):
                        raise ValueError(f"Ingresa una potencia decimal válida para {row.get('Grupo')}.") from None
                    if not power_decimal.is_finite() or power_decimal < 0 or power_decimal.as_tuple().exponent < -6:
                        raise ValueError(f"La potencia de {row.get('Grupo')} debe ser un decimal positivo de hasta seis cifras.")
                    power = power_text  # Nunca normalizar: 0.530 debe permanecer 0.530.
                elif power_text:
                    raise ValueError(f"Borra la potencia de {row.get('Grupo')} porque su estado es {state}.")
                prefalla_payload.append({
                    "equipo_id": row["equipo_id"], "estado": state_map[state],
                    "potencia_mw": power, "potencia_previa_texto": power,
                })

            protection_payload = []
            for row in protecciones_editadas.to_dict("records"):
                item = {
                    "rele": _clean(row.get("Relé")),
                    "senalizacion": _clean(row.get("Señalización")),
                    "interruptor": _clean(row.get("Interruptor")),
                    "estado": _clean(row.get("Estado")),
                }
                if not any(item.values()):
                    continue
                if item["estado"] not in ("Abierto", "Cerrado"):
                    raise ValueError("Selecciona Abierto o Cerrado en cada fila de protecciones completada.")
                protection_payload.append(item)

            maneuver_payload = []
            current_day = fecha
            previous_time = hora_inicio
            for row in maniobras_editadas.to_dict("records"):
                action, clock = _clean(row.get("Maniobra")), _clean(row.get("Hora"))
                if not action and not clock:
                    continue
                if not action or not clock:
                    raise ValueError("Completa la hora y descripción de cada maniobra.")
                try:
                    clock_value = datetime.strptime(clock, "%H:%M").time()
                except ValueError:
                    raise ValueError("La hora de cada maniobra debe tener formato HH:MM, por ejemplo 08:45.") from None
                if clock_value < previous_time:
                    current_day += timedelta(days=1)
                when = datetime.combine(current_day, clock_value, tzinfo=ZONA)
                if when.timestamp() > datetime.now(ZONA).timestamp() + 300:
                    raise ValueError("Revisa el orden de las horas: una maniobra quedó en el futuro.")
                maneuver_id = _clean(row.get("id")) or str(uuid4())
                maneuver_payload.append({
                    "id": maneuver_id,
                    "hora": clock, "ocurrido_en": when.isoformat(), "accion": action,
                    "potencia_mw": potencia_maniobra_existente.get(maneuver_id),
                })
                previous_time = clock_value

            protection_normalized = [
                {"rele": x["rele"], "senalizacion": x["senalizacion"], "interruptor": x["interruptor"], "estado": x["estado"]}
                for x in protection_payload
            ]
            maneuver_normalized = [
                {"id": x["id"], "Hora": x["hora"], "Maniobra": x["accion"]}
                for x in maneuver_payload
            ]
            prefalla_normalized = [
                {"equipo_id": x["equipo_id"], "Grupo": row.get("Grupo", ""),
                 "Estado": next(label for label, value in state_map.items() if value == x["estado"]),
                 "Potencia MW": x["potencia_mw"] or ""}
                for x, row in zip(prefalla_payload, prefalla_editada.to_dict("records"))
            ]
            current = {
                "fecha": fecha.isoformat(), "hora": hora_inicio.strftime("%H:%M"),
                "causa": causa.strip(), "descripcion": descripcion,
                "observaciones": observaciones.strip(), "recomendaciones": recomendaciones.strip(),
                "prefalla": prefalla_normalized, "protecciones": protection_normalized,
                "maniobras": maneuver_normalized,
            }
            if current == original:
                st.info("No detecté cambios para guardar.")
            else:
                updated = _rpc(url, key, token, "supervisor_evento_actualizar_completo_v1", {
                    "p_evento": event_id,
                    "p_datos": {
                        "revision": event.get("revision", 1),
                        "ocurrido_en": event_datetime.isoformat(),
                        "causa": causa.strip(), "descripcion": descripcion,
                        "observaciones": observaciones.strip(), "recomendaciones": recomendaciones.strip(),
                        "prefalla": prefalla_payload, "protecciones": protection_payload,
                        "maniobras": maneuver_payload,
                    },
                })
                st.session_state.staff_full_event = updated
                st.session_state.pop("staff_report_request", None)  # Nueva revisión -> captura Word nueva
                st.session_state.pop("staff_word", None)
                st.session_state.pop("staff_word_preview", None)
                st.session_state.pop("staff_report_snapshot", None)
                st.session_state.pop("staff_word_cache", None)
                for item in st.session_state.get("staff_events", []):
                    if item.get("id") == event_id:
                        item["ocurrido_en"] = updated.get("ocurrido_en", event_datetime.isoformat())
                        item["descripcion"] = descripcion.strip()
                st.session_state["_pending_staff_event_id"] = event_id
                st.session_state.staff_edit_saved_event = event_id
                st.rerun()
        except Exception as exc:
            st.error(str(exc))

    if st.session_state.pop("staff_edit_saved_event", None) == event_id:
        st.success("Evento completo actualizado. El formulario sigue abierto.")

    fotos = event.get("fotos") or []
    if fotos:
        with st.expander(f"Fotografías y evidencias ({len(fotos)})", expanded=False):
            for foto in fotos:
                try:
                    url_foto = signed_url(foto, secrets)
                    st.image(url_foto, caption=foto.get("descripcion") or "Evidencia", width=420)
                except Exception:
                    st.caption("No se pudo mostrar una fotografía guardada.")
    else:
        st.caption("Este evento no tiene fotografías adjuntas.")

    st.divider()
    st.subheader("Vista previa y generación del informe Word")
    numero_actual = str(event_summary.get("numero_documento") or "")
    # La hora se almacena por evento en Supabase y se comparte entre IPF e IFF.
    hora_state_key = f"staff_hora_elaboracion_{event_id}"
    hora_error_key = f"staff_hora_error_{event_id}"
    if hora_state_key not in st.session_state:
        try:
            st.session_state[hora_state_key] = _hora_informe_obtener(
                url, key, token, event_id
            )
            st.session_state.pop(hora_error_key, None)
        except Exception as exc:
            st.session_state[hora_state_key] = ""
            st.session_state[hora_error_key] = str(exc)

    col_tipo, col_hora, col_guardar_hora = st.columns([1.35, 1.15, 0.75], vertical_alignment="bottom")
    tipo = col_tipo.selectbox(
        "Seleccione el documento que desea generar", ["IPF", "IFF"],
        key="staff_tipo_informe",
        help="IPF = preliminar; IFF = final. Los campos opcionales no impiden seleccionar IFF.",
    )
    hora_elaboracion = col_hora.text_input(
        "HORA DE ELABORACIÓN DEL INFORME (HH:MM)",
        placeholder="Ejemplo: 17:30",
        key=hora_state_key,
        help="La hora guardada se conservará para este evento y podrás modificarla.",
    ).strip()
    guardar_hora = col_guardar_hora.button(
        "Guardar hora" if not hora_elaboracion else "Guardar / actualizar",
        key=f"staff_guardar_hora_{event_id}",
        use_container_width=True,
    )

    if st.session_state.get(hora_error_key):
        st.error(st.session_state[hora_error_key])
    if guardar_hora:
        try:
            datetime.strptime(hora_elaboracion, "%H:%M")
            _hora_informe_guardar(url, key, token, event_id, hora_elaboracion)
            st.success(f"Hora de elaboración guardada para este evento: {hora_elaboracion}.")
        except ValueError:
            st.error("La hora debe tener el formato HH:MM (por ejemplo, 17:30).")
        except Exception as exc:
            st.error(str(exc))

    st.info(f"Se preparará: **{tipo} N° {numero_actual or 'PENDIENTE'}** · "
            f"{occurrence.strftime('%d/%m/%Y %H:%M')}")

    def validar_hora_elaboracion(mensaje):
        if not hora_elaboracion:
            st.error(mensaje)
            return False
        try:
            datetime.strptime(hora_elaboracion, "%H:%M")
        except ValueError:
            st.error("La hora de elaboración debe tener el formato HH:MM (por ejemplo, 17:30).")
            return False
        try:
            saved_key = f"staff_hora_guardada_{event_id}"
            if st.session_state.get(saved_key) != hora_elaboracion:
                _hora_informe_guardar(url, key, token, event_id, hora_elaboracion)
                st.session_state[saved_key] = hora_elaboracion
            return True
        except Exception as exc:
            st.error(f"No se pudo guardar la hora de elaboración en el evento: {exc}")
            return False

    def preparar_snapshot_informe():
        identidad = (event["id"], tipo, hora_elaboracion)
        snapshot_cache = st.session_state.get("staff_report_snapshot")
        if snapshot_cache and snapshot_cache.get("identity") == identidad:
            return dict(snapshot_cache["snapshot"])
        solicitud = st.session_state.get("staff_report_request")
        if not solicitud or solicitud.get("identity") != (event["id"], tipo):
            solicitud = {"identity": (event["id"], tipo), "id": str(uuid4())}
            st.session_state.staff_report_request = solicitud
        snapshot_local = _rpc(
            url, key, token, "informe_preparar_v7",
            {"p_evento": event["id"], "p_tipo": tipo, "p_solicitud": solicitud["id"]}
        )
        numero_snapshot = str(snapshot_local.get("numero_documento") or snapshot_local.get("numero_informe") or "")
        if numero_actual and numero_snapshot != numero_actual:
            raise ValueError("El número devuelto por Supabase no coincide con el reservado para el evento.")
        snapshot_local["numero_informe"] = snapshot_local.get("numero_informe") or snapshot_local.get("numero_documento")
        if not snapshot_local["numero_informe"]:
            raise ValueError("La función V7 no devolvió número de informe.")
        snapshot_local["hora_elaboracion"] = hora_elaboracion
        st.session_state.staff_report_snapshot = {
            "identity": identidad, "snapshot": dict(snapshot_local)
        }
        return snapshot_local

    def obtener_word(snapshot):
        identidad = (event["id"], tipo, hora_elaboracion)
        word_cache = st.session_state.get("staff_word_cache")
        if word_cache and word_cache.get("identity") == identidad:
            return word_cache["docx"]
        docx_bytes = generar_word(snapshot, secrets)
        st.session_state.staff_word_cache = {
            "identity": identidad, "docx": docx_bytes
        }
        return docx_bytes

    col_preview, col_generar = st.columns(2)
    if col_preview.button("Vista previa del informe Word", key="staff_preview_word"):
        etapa = "Preparar vista previa"
        try:
            if not validar_hora_elaboracion(
                "El informe Word que deseas visualizar no tiene registrada la hora de elaboración. Debes colocarla antes de continuar."
            ):
                st.stop()
            snapshot = preparar_snapshot_informe()
            snapshot["hora_elaboracion"] = hora_elaboracion
            word_preview = obtener_word(snapshot)
            st.session_state.staff_word_preview = {
                "event_id": event["id"], "tipo": tipo,
                "numero": snapshot["numero_informe"],
                "docx": word_preview,
            }
            st.success("Vista previa del documento Word lista. Revisa el formato antes de descargarlo.")
        except Exception as exc:
            st.error(f"No se pudo preparar la vista previa. Etapa: {etapa}. Detalle: {type(exc).__name__}: {exc}")

    if col_generar.button("Generar informe Word", type="primary", key="staff_generar_word"):
        etapa = "Inicialización"
        try:
            if not validar_hora_elaboracion(
                "El informe Word no tiene registrada la hora de elaboración. Debes colocarla antes de generar el documento."
            ):
                st.stop()
            etapa = "Preparar informe"
            snapshot = preparar_snapshot_informe()
            snapshot["hora_elaboracion"] = hora_elaboracion
            etapa = "Generar Word"
            word = obtener_word(snapshot)
            fecha = datetime.fromisoformat(snapshot["ocurrido_en"].replace("Z", "+00:00")).astimezone(ZONA)
            nombre = (
                f"{tipo} N° {snapshot['numero_informe']} Evento CH "
                f"{snapshot['central']} {fecha:%d-%m-%Y}.docx"
            )
            st.session_state.staff_word = {"event_id": event["id"], "name": nombre, "bytes": word}
            st.success("Informe Word generado correctamente.")
        except Exception as exc:
            st.error(f"Error en la etapa: {etapa}\n\nDetalle técnico: {type(exc).__name__}: {exc}")

    preview = st.session_state.get("staff_word_preview")
    if preview and preview.get("event_id") == event["id"] and preview.get("tipo") == tipo:
        st.markdown(f"**Vista previa del Word: {tipo} N° {preview['numero']}**")
        st.caption("Visualización del archivo DOCX generado. El botón de descarga entregará este mismo documento.")
        docx_b64 = base64.b64encode(preview["docx"]).decode("ascii")
        preview_html = f'''        <div id="docx-preview" style="background:#e5e7eb;padding:16px;min-height:500px;overflow:auto;"></div>
        <div id="docx-status" style="font:14px Arial,sans-serif;color:#555;padding:8px;">Cargando vista previa del Word…</div>
        <script src="https://cdn.jsdelivr.net/npm/jszip@3.10.1/dist/jszip.min.js"></script>
        <script src="https://cdn.jsdelivr.net/npm/docx-preview@0.3.6/dist/docx-preview.min.js"></script>
        <script>
        (async function() {{
          const status = document.getElementById('docx-status');
          try {{
            if (typeof JSZip === 'undefined' || typeof JSZip.loadAsync !== 'function') {{
              throw new Error('No se pudo cargar JSZip. Verifica la conexión a internet o el acceso al CDN.');
            }}
            if (typeof docx === 'undefined' || typeof docx.renderAsync !== 'function') {{
              throw new Error('No se pudo cargar la biblioteca de vista previa de Word.');
            }}
            const raw = atob('{docx_b64}');
            const bytes = new Uint8Array(raw.length);
            for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
            const blob = new Blob([bytes], {{type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}});
            await docx.renderAsync(blob, document.getElementById('docx-preview'), null, {{
              className: 'docx', inWrapper: true, ignoreWidth: false,
              ignoreHeight: false, breakPages: true, renderHeaders: true,
              renderFooters: true, renderFootnotes: true, renderEndnotes: true
            }});
            status.textContent = 'Vista previa cargada. Desplázate para revisar todas las páginas.';
          }} catch (error) {{
            status.textContent = 'No se pudo cargar la vista previa en este navegador: ' + error;
          }}
        }})();
        </script>
        <style>
          #docx-preview .docx-wrapper {{ background:#e5e7eb;padding:18px 0; }}
          #docx-preview .docx {{ margin:0 auto 18px;background:white;box-shadow:0 2px 10px #999; }}
        </style>
        '''
        components.html(preview_html, height=1100, scrolling=True)

    generated = st.session_state.get("staff_word")
    if generated and generated.get("event_id") == event["id"]:
        st.download_button(
            "Descargar informe Word", data=generated["bytes"],
            file_name=generated["name"],
            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            key="staff_download_word",
        )
