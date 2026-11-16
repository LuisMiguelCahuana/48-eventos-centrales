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

centrales = contexto.get("centrales", [])

if not centrales:
    st.warning("No tienes centrales activas asignadas.")
    st.stop()

for central in centrales:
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
        st.info("Esta central todavía no tiene equipos activos.")

st.info(
    "Esta pantalla muestra las centrales autorizadas de tu usuario. "
    "El reconocimiento del celular y el registro de eventos "
    "se incorporarán después."
)
