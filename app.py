import streamlit as st
from supabase import create_client

st.set_page_config(
    page_title="Eventos de centrales",
    page_icon="⚡",
    layout="centered",
)

st.title("⚡ Eventos de centrales")
st.caption("Prueba de acceso y consulta de equipos")

# La configuración se obtiene de Secrets de Streamlit.
try:
    url = st.secrets["SUPABASE_URL"]
    key = st.secrets["SUPABASE_KEY"]
except (KeyError, FileNotFoundError):
    st.error("Falta configurar SUPABASE_URL y SUPABASE_KEY en Secrets.")
    st.stop()

# Cada sesión de navegador tiene su propio cliente.
# No se comparte un cliente autenticado mediante caché global.
if "supabase" not in st.session_state:
    st.session_state.supabase = create_client(url, key)

if "sesion_iniciada" not in st.session_state:
    st.session_state.sesion_iniciada = False

cliente = st.session_state.supabase

if not st.session_state.sesion_iniciada:
    with st.form("ingreso", clear_on_submit=True):
        st.subheader("Iniciar sesión")
        correo = st.text_input("Correo electrónico")
        clave = st.text_input("Contraseña", type="password")
        entrar = st.form_submit_button("Ingresar")

    if entrar:
        if not correo.strip() or not clave:
            st.warning("Completa el correo y la contraseña.")
        else:
            try:
                respuesta = cliente.auth.sign_in_with_password(
                    {
                        "email": correo.strip(),
                        "password": clave,
                    }
                )

                if respuesta.session is None:
                    st.error("No se pudo iniciar sesión.")
                else:
                    st.session_state.sesion_iniciada = True
                    st.rerun()

            except Exception as error:
                st.error("No se pudo iniciar sesión.")

                st.write({
                    "tipo": type(error).__name__,
                    "codigo": getattr(error, "code", None),
                    "estado": getattr(error, "status", None),
                })

    st.stop()

if st.sidebar.button("Cerrar sesión"):
    try:
        cliente.auth.sign_out()
    except Exception:
        pass

    st.session_state.clear()
    st.rerun()

# Supabase identifica al usuario mediante su sesión.
# La función devuelve únicamente sus centrales autorizadas.
try:
    contexto = cliente.rpc("mi_contexto", {}).execute().data

    if not isinstance(contexto, dict):
        st.error("La respuesta de mi_contexto no tiene el formato esperado.")
        st.stop()

except Exception:
    st.error(
        "No se pudo consultar tu perfil. Comprueba la función "
        "mi_contexto y tu asignación. Si la sesión venció, "
        "ciérrala y vuelve a ingresar."
    )
    st.stop()

st.success(f"Bienvenido: {contexto['nombre']}")

st.subheader("Vinculación del dispositivo")
st.caption(
    "Prueba inicial: la vinculación dura durante esta sesión."
)

with st.form("vincular_dispositivo", clear_on_submit=True):
    credencial = st.text_input(
        "Credencial del celular",
        type="password",
        help="Introduce la credencial generada en Supabase.",
    )
    vincular = st.form_submit_button("Vincular dispositivo")

if vincular:
    token = credencial.strip()

    if len(token) != 64:
        st.warning("La credencial debe tener 64 caracteres.")
    else:
        # Elimina una vinculación anterior antes de probar otra.
        st.session_state.pop("token_dispositivo", None)

        try:
            cliente.rpc(
                "validar_dispositivo",
                {"p_token": token},
            ).execute()

            st.session_state.token_dispositivo = token
            st.rerun()

        except Exception:
            st.error(
                "No se pudo vincular. Comprueba la credencial, "
                "su vigencia y tu permiso en la central."
            )

token_guardado = st.session_state.get("token_dispositivo")

if not token_guardado:
    st.info("Vincula el dispositivo para continuar.")
    st.stop()

# Revalidar en el servidor en cada ejecución.
# No confiar únicamente en una central guardada en la sesión.
try:
    dispositivo = cliente.rpc(
        "validar_dispositivo",
        {"p_token": token_guardado},
    ).execute().data

    if (
        not isinstance(dispositivo, dict)
        or not dispositivo.get("central_id")
    ):
        st.error("La respuesta del dispositivo no es válida.")
        st.stop()

except Exception:
    st.session_state.pop("token_dispositivo", None)
    st.error(
        "No se pudo validar el dispositivo. "
        "Comprueba la conexión o vuelve a vincularlo."
    )
    st.stop()

st.success(
    f"Dispositivo vinculado: {dispositivo['dispositivo']}"
)

if st.button("Desvincular de esta sesión"):
    st.session_state.pop("token_dispositivo", None)
    st.rerun()

centrales = contexto.get("centrales", [])

central = next(
    (
        c for c in centrales
        if c["id"] == dispositivo["central_id"]
    ),
    None,
)

if central is None:
    st.error("La central no está disponible para tu usuario.")
    st.stop()

st.subheader(f"Central: {central['nombre']}")

equipos = central.get("equipos", [])

if equipos:
    st.dataframe(
        [
            {
                "Equipo": equipo["codigo"],
                "Tipo": equipo["tipo"],
            }
            for equipo in equipos
        ],
        hide_index=True,
        use_container_width=True,
    )
else:
    st.info("Esta central no tiene equipos activos.")

st.info(
    "La central se obtiene de la credencial validada "
    "del dispositivo. El siguiente paso será iniciar turno "
    "y registrar eventos."
)
from datetime import datetime
from zoneinfo import ZoneInfo
from uuid import uuid4

st.divider()
st.subheader("Registrar evento")

zona_peru = ZoneInfo("America/Lima")
ahora = datetime.now(zona_peru)

# Una clave por formulario evita duplicar un envío reintentado.
if "clave_evento" not in st.session_state:
    st.session_state.clave_evento = str(uuid4())

if "version_formulario" not in st.session_state:
    st.session_state.version_formulario = 0

# Reiniciar el formulario al cambiar de dispositivo o central.
contexto_formulario = (
    dispositivo["asignacion_id"],
    central["id"],
)

if (
    st.session_state.get("contexto_formulario_evento")
    != contexto_formulario
):
    st.session_state.contexto_formulario_evento = (
        contexto_formulario
    )
    st.session_state.clave_evento = str(uuid4())
    st.session_state.version_formulario += 1
    st.session_state.pop("ultimo_evento_guardado", None)

st.write("**Central:**", central["nombre"])
st.write("**Trabajador:**", contexto["nombre"])

guardado = st.session_state.get("ultimo_evento_guardado")

if guardado:
    st.success("Evento guardado correctamente en Supabase.")
    st.write("**Código del evento:**", guardado["evento_id"])

    if st.button("Registrar otro evento"):
        st.session_state.pop("ultimo_evento_guardado", None)
        st.session_state.clave_evento = str(uuid4())
        st.session_state.version_formulario += 1
        st.rerun()

else:
    equipos_por_id = {
        equipo["id"]: equipo["codigo"]
        for equipo in equipos
    }

    with st.form(
        f"nuevo_evento_{st.session_state.version_formulario}"
    ):
        fecha = st.date_input(
            "Fecha del hecho",
            value=ahora.date(),
        )

        hora = st.time_input(
            "Hora del hecho — Perú",
            value=ahora.time().replace(
                second=0,
                microsecond=0,
                tzinfo=None,
            ),
            step=60,
        )

        tipo = st.selectbox(
            "Tipo de evento",
            options=[
                "Salida no programada",
                "Parada programada",
                "Anomalía sin parada",
                "Otra ocurrencia",
            ],
        )

        seleccionados = st.multiselect(
            "Equipos afectados",
            options=list(equipos_por_id),
            format_func=lambda identificador: (
                equipos_por_id[identificador]
            ),
            help=(
                "Deja vacío si es una ocurrencia general "
                "de la central sin equipo específico."
            ),
        )

        descripcion = st.text_area(
            "Descripción de lo ocurrido",
            placeholder=(
                "Ejemplo: Sale fuera de servicio el GH-01 "
                "con 501 kW. Se reporta oscilación de tensión."
            ),
            max_chars=10000,
            height=150,
        )

        guardar = st.form_submit_button("Guardar evento")

    if guardar:
        if not descripcion.strip():
            st.warning("Escribe la descripción del evento.")
        else:
            fecha_hora = datetime.combine(
                fecha,
                hora,
                tzinfo=zona_peru,
            )

            try:
                with st.spinner("Guardando evento..."):
                    resultado = cliente.rpc(
                        "registrar_evento",
                        {
                            "p_token": token_guardado,
                            "p_clave": (
                                st.session_state.clave_evento
                            ),
                            "p_fecha_hora": (
                                fecha_hora.isoformat()
                            ),
                            "p_tipo": tipo,
                            "p_descripcion": (
                                descripcion.strip()
                            ),
                            "p_equipos": seleccionados,
                        },
                    ).execute().data

                if (
                    isinstance(resultado, dict)
                    and resultado.get("evento_id")
                ):
                    st.session_state.ultimo_evento_guardado = (
                        resultado
                    )
                    st.rerun()
                else:
                    st.error(
                        "No se recibió confirmación. "
                        "Reintenta sin cambiar los datos."
                    )

            except Exception:
                st.error(
                    "No se confirmó el registro. Revisa la "
                    "conexión, la vigencia del dispositivo y "
                    "que la fecha no esté en el futuro. "
                    "Si reintentas, conserva los mismos datos."
                )
