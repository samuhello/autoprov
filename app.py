import json
import requests
import streamlit as st

st.set_page_config(
    page_title="autoprov — Confeserfidi",
    page_icon="✉️",
    layout="wide",
)

st.markdown(
    """
    <style>
    .main-header {
        background: linear-gradient(90deg, #0F4C81 0%, #1E88E5 100%);
        color: white;
        padding: 18px 24px;
        border-radius: 10px;
        margin-bottom: 18px;
    }
    .stButton > button {
        background-color: #0F4C81;
        color: white;
        border-radius: 6px;
        border: none;
    }
    .stButton > button:hover {
        background-color: #1E88E5;
        color: white;
    }
    </style>
    <div class="main-header">
        <h2 style="margin:0;color:white;">autoprov</h2>
        <p style="margin:4px 0 0 0;opacity:0.9;">Creazione e automazione email — Confeserfidi</p>
    </div>
    """,
    unsafe_allow_html=True,
)

def call_apps_script(payload: dict) -> dict:
    url = st.secrets.get("APPS_SCRIPT_WEBAPP_URL", "").strip()
    if not url:
        return {"ok": False, "error": "Manca APPS_SCRIPT_WEBAPP_URL nei Secrets di Streamlit."}
    try:
        resp = requests.post(url, data=json.dumps(payload), headers={"Content-Type": "application/json"}, timeout=30)
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

pagina = st.sidebar.radio(
    "Navigazione",
    [
        "1. Composizione & Automazione",
        "2. Lista Automazioni",
        "3. Gestione Trigger",
    ],
)

if pagina == "1. Composizione & Automazione":
    st.subheader("Composizione & Automazione Mail")
    st.info("Qui collegheremo selezione liste Excel su Drive, libreria foto, editor a blocchi e pianificazione.")
    col1, col2 = st.columns(2)
    with col1:
        campagna = st.text_input("Nome campagna", placeholder="Es. Campagna Alpha")
        oggetto = st.text_input("Oggetto mail", value="Comunicazione per [intestazione nome lista]")
    with col2:
        a_manuale = st.text_input("A: (indirizzi singoli opzionali)", placeholder="nome@dominio.it")
        cc_manuale = st.text_input("CC: (copia conoscenza)", placeholder="cc@confeserfidi.it")

elif pagina == "2. Lista Automazioni":
    st.subheader("Lista Automazioni e Stato Invii")
    st.info("Visualizza campagne (Alpha, Beta), contatti, stato invio, errori, link al Doc e tasto Reinvia.")
    if st.button("Esegui ora automazioni attive"):
        res = call_apps_script({"action": "run_now"})
        st.json(res)

else:
    st.subheader("Gestione Trigger")
    st.info("Controlla e rimuovi i trigger impostati sul motore centrale di autoprov.")
    minuti = st.number_input("Intervallo trigger centrale (minuti)", min_value=5, max_value=60, value=15, step=5)
    c1, c2 = st.columns(2)
    with c1:
        if st.button("Imposta / Aggiorna trigger centrale"):
            st.json(call_apps_script({"action": "reset_trigger", "every_minutes": int(minuti)}))
    with c2:
        if st.button("Elimina tutti i trigger"):
            st.json(call_apps_script({"action": "remove_all_triggers"}))
