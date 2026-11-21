"""Portal web exclusivo para Supervisor / Coordinador.
Los registros de trabajadores se realizan en la aplicación Android.
"""
import streamlit as st
from staff_portal import render_staff_portal

st.set_page_config(
    page_title="Supervisor / Coordinador | Eventos de centrales",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# Estilos compactos orientados a celulares: no modifican permisos de Supabase.
st.markdown(
    """
    <style>
    /* Espacio disponible y tipografía del portal */
    .block-container {
        max-width: 1060px !important;
        padding-top: 0.75rem !important;
        padding-bottom: 1.5rem !important;
        padding-left: 1rem !important;
        padding-right: 1rem !important;
    }
    .stApp { font-size: 0.875rem; }
    h1 { font-size: 1.35rem !important; line-height: 1.3 !important; }
    h2 { font-size: 1.18rem !important; line-height: 1.3 !important; }
    h3 { font-size: 1.03rem !important; line-height: 1.3 !important; }
    p, label, [data-testid="stMarkdownContainer"] p,
    [data-testid="stWidgetLabel"] { font-size: 0.84rem !important; line-height: 1.4 !important; }
    [data-testid="stCaptionContainer"] p { font-size: 0.74rem !important; }
    .stButton button, .stDownloadButton button, .stFormSubmitButton button {
        font-size: 0.83rem !important;
        min-height: 2.25rem !important;
        padding: 0.38rem 0.7rem !important;
    }
    [data-testid="stTextInput"] input,
    [data-testid="stNumberInput"] input,
    [data-testid="stDateInput"] input,
    [data-testid="stTimeInput"] input,
    [data-testid="stTextArea"] textarea,
    [data-testid="stSelectbox"] input {
        font-size: 0.84rem !important;
    }
    [data-testid="stDataFrame"] { max-width: 100% !important; }
    [data-testid="stDataFrame"] * { font-size: 0.8rem; }
    div[data-testid="stVerticalBlock"] { gap: 0.55rem; }
    /* Ajustes específicos para teléfonos */
    @media (max-width: 640px) {
        .block-container {
            padding-top: 0.35rem !important;
            padding-left: 0.55rem !important;
            padding-right: 0.55rem !important;
        }
        h1 { font-size: 1.2rem !important; }
        h2 { font-size: 1.08rem !important; }
        h3 { font-size: 0.96rem !important; }
        p, label, [data-testid="stMarkdownContainer"] p,
        [data-testid="stWidgetLabel"] { font-size: 0.79rem !important; }
        [data-testid="stCaptionContainer"] p { font-size: 0.71rem !important; }
        .stButton button, .stDownloadButton button, .stFormSubmitButton button {
            font-size: 0.79rem !important;
        }
        [data-testid="stDataFrame"] * { font-size: 0.75rem; }
        [data-testid="stHorizontalBlock"] { flex-wrap: wrap; }
        [data-testid="column"] { min-width: 0 !important; }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("⚡ Supervisor / Coordinador")

try:
    url = str(st.secrets["SUPABASE_URL"]).strip().rstrip("/")
    key = str(st.secrets["SUPABASE_KEY"]).strip()
    if not url.startswith("https://") or "/rest/v1" in url:
        raise ValueError("SUPABASE_URL debe ser la URL base HTTPS de Supabase.")
    if not key:
        raise ValueError("Falta SUPABASE_KEY.")
except (KeyError, FileNotFoundError, ValueError) as exc:
    st.error(f"Revisa Secrets de Streamlit: {exc}")
    st.stop()

# El portal controla la sesión y Supabase valida el rol en las funciones RPC.
render_staff_portal(url, key, st.secrets)
