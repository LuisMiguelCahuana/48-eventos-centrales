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
st.divider()
st.subheader("Turno de trabajo")

horas = st.selectbox(
    "Duración del turno",
    options=[8, 12],
    format_func=lambda valor: f"{valor} horas",
)

if st.button("Iniciar o recuperar mi turno"):
    try:
        turno = cliente.rpc(
            "iniciar_turno",
            {
                "p_token": token_guardado,
                "p_horas": horas,
            },
        ).execute().data

        st.session_state.turno = turno
        st.success("Turno disponible.")

    except Exception:
        st.error(
            "No se pudo iniciar el turno. Comprueba tu "
            "vinculación, permiso y posibles cruces de horario."
        )

turno = st.session_state.get("turno")

if turno:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    zona = ZoneInfo("America/Lima")

    inicio = datetime.fromisoformat(
        turno["inicio"].replace("Z", "+00:00")
    ).astimezone(zona)

    fin = datetime.fromisoformat(
        turno["fin"].replace("Z", "+00:00")
    ).astimezone(zona)

    st.write(
        "**Inicio:**",
        inicio.strftime("%d/%m/%Y %H:%M"),
    )
    st.write(
        "**Fin previsto:**",
        fin.strftime("%d/%m/%Y %H:%M"),
    )
    st.caption("Horas mostradas en horario de Perú.")
