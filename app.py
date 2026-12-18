import io
import json
import math
import os
import re
import uuid
from datetime import date, datetime, time, timedelta

import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload

# ==============================================================================
# CONFIGURAZIONE CARTELLE GOOGLE DRIVE
# ==============================================================================
FOLDER_CONTATTI = "1EwBgdUrJ4TOsoVlImvhBsN2TVhsYImum"
FOLDER_FOTO = "1KoUiFpRjhNPwAWpP9n4VR_VhVk9ASzKz"
FOLDER_DOCUMENTI = "1ruhf4g_UcczIciS85PmSUDpRm-8LIOED"
FOLDER_TESTI_MAIL = "1x-gg1DotyebWezW1Ij4Gor-YWydSnGUx"
FOLDER_FOTO_ATECO = "INSERISCI_ID_05_FOTO_ATECO"

SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/documents",
]

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")

st.set_page_config(
    page_title="autoprov — Confeserfidi",
    page_icon="✉️",
    layout="wide",
)

# ==============================================================================
# STILE GRAFICO BLU
# ==============================================================================
st.markdown(
    """
    <style>
    .main-header {
        background: linear-gradient(90deg, #0F4C81 0%, #1E88E5 100%);
        color: white;
        padding: 18px 24px;
        border-radius: 12px;
        margin-bottom: 20px;
        box-shadow: 0 4px 12px rgba(15, 76, 129, 0.15);
    }
    .block-card {
        background: #FFFFFF;
        border: 1px solid #CFE0F5;
        border-left: 5px solid #0F4C81;
        border-radius: 8px;
        padding: 12px 14px;
        margin-bottom: 10px;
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
        <p style="margin:4px 0 0 0;opacity:0.92;">Creazione grafica, salvataggio e automazione email — contatti@confeserfidi.it</p>
    </div>
    """,
    unsafe_allow_html=True,
)


# ==============================================================================
# AUTENTICAZIONE ACCESSO
# ==============================================================================
def check_auth():
    app_password = st.secrets.get("APP_PASSWORD", "").strip()
    allowed_emails_raw = st.secrets.get("ALLOWED_EMAILS", "").strip()
    allowed_emails = [e.strip().lower() for e in allowed_emails_raw.split(",") if e.strip()]

    if not app_password and not allowed_emails:
        return True

    if st.session_state.get("authenticated"):
        return True

    st.subheader("Accesso riservato — autoprov")
    with st.form("login_form"):
        email_in = st.text_input("Email aziendale", placeholder="nome@confeserfidi.it")
        pwd_in = st.text_input("Password di accesso", type="password")
        submit = st.form_submit_button("Accedi")

    if submit:
        email_ok = (not allowed_emails) or (email_in.strip().lower() in allowed_emails)
        pwd_ok = (not app_password) or (pwd_in == app_password)
        if email_ok and pwd_ok:
            st.session_state["authenticated"] = True
            st.session_state["user_email"] = email_in.strip().lower()
            st.rerun()
        else:
            st.error("Credenziali non valide o email non autorizzata.")
    return False


if not check_auth():
    st.stop()


# ==============================================================================
# CONNESSIONE SERVIZI GOOGLE (SERVICE ACCOUNT)
# ==============================================================================
@st.cache_resource(show_spinner=False)
def get_google_services():
    if "gcp_service_account" not in st.secrets:
        return None, None, None, "Manca la sezione [gcp_service_account] nei Secrets di Streamlit."
    try:
        sa_info = dict(st.secrets["gcp_service_account"])
        creds = service_account.Credentials.from_service_account_info(sa_info, scopes=SCOPES)
        drive_svc = build("drive", "v3", credentials=creds, cache_discovery=False)
        sheets_svc = build("sheets", "v4", credentials=creds, cache_discovery=False)
        docs_svc = build("docs", "v1", credentials=creds, cache_discovery=False)
        return drive_svc, sheets_svc, docs_svc, None
    except Exception as exc:
        return None, None, None, f"Errore autenticazione Service Account: {exc}"


drive_service, sheets_service, docs_service, auth_error = get_google_services()
if auth_error:
    st.error(auth_error)
    st.info("Vai su Streamlit Cloud -> Settings -> Secrets e inserisci le credenziali Google.")
    st.stop()


# ==============================================================================
# FUNZIONI UTILITY DRIVE / SHEETS / DOCS / APPS SCRIPT / OLLAMA
# ==============================================================================
def get_foto_ateco_folder_id() -> str:
    secret_id = str(st.secrets.get("FOLDER_FOTO_ATECO_ID", "")).strip()
    if secret_id:
        return secret_id
    if FOLDER_FOTO_ATECO and not FOLDER_FOTO_ATECO.startswith("INSERISCI_ID_"):
        return FOLDER_FOTO_ATECO.strip()
    return FOLDER_FOTO


def call_apps_script(payload: dict) -> dict:
    url = st.secrets.get("APPS_SCRIPT_WEBAPP_URL", "").strip()
    if not url:
        return {"ok": False, "error": "Manca APPS_SCRIPT_WEBAPP_URL nei Secrets di Streamlit."}
    try:
        resp = requests.post(
            url,
            data=json.dumps(payload),
            headers={"Content-Type": "application/json"},
            timeout=60,
        )
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def ollama_personalize_target(
    target_label: str,
    current_text: str,
    instructions: str,
    company_row: dict | None = None,
    mode_key: str = "COMPOSIZIONE",
) -> str:
    base_url = str(st.secrets.get("OLLAMA_URL", "http://localhost:11434")).strip().rstrip("/")
    model = str(st.secrets.get("OLLAMA_MODEL", "llama3.1")).strip()
    row = company_row or {}
    ateco_full = normalize_ateco_code(row.get("Codice_ATECO", ""))
    ateco_div2 = ateco_full[:2] if len(ateco_full) >= 2 else ""
    azienda = str(row.get("Intestazione", "")).strip() or "[intestazione nome lista]"

    prompt = (
        "Sei un assistente di email marketing per Confeserfidi. "
        "Rispondi SOLO con il testo riscritto, senza premesse, spiegazioni o virgolette esterne.\n"
        f"Modalità campagna: {mode_key}\n"
        f"Elemento da personalizzare: {target_label}\n"
        f"Impresa: {azienda}\n"
        f"Codice ATECO completo: {ateco_full or 'non specificato'}\n"
        f"Divisione ATECO (prime 2 cifre): {ateco_div2 or 'non specificata'}\n"
        f"Istruzioni utente: {instructions.strip()}\n"
        f"Testo attuale:\n{current_text}"
    )
    resp = requests.post(
        f"{base_url}/api/generate",
        json={"model": model, "prompt": prompt, "stream": False},
        timeout=90,
    )
    resp.raise_for_status()
    return (resp.json().get("response") or "").strip()


@st.cache_data(ttl=60, show_spinner=False)
def list_drive_files(folder_id: str, extra_query: str = ""):
    if not folder_id:
        return []
    q = f"'{folder_id}' in parents and trashed = false"
    if extra_query:
        q += f" and ({extra_query})"
    res = (
        drive_service.files()
        .list(
            q=q,
            fields="files(id, name, mimeType, webViewLink, modifiedTime)",
            orderBy="modifiedTime desc",
            pageSize=200,
        )
        .execute()
    )
    return res.get("files", [])


@st.cache_data(ttl=120, show_spinner=False)
def find_file_id_by_name(name_contains: str, mime_type: str):
    q = f"name contains '{name_contains}' and mimeType = '{mime_type}' and trashed = false"
    res = drive_service.files().list(q=q, fields="files(id, name)", pageSize=10).execute()
    files = res.get("files", [])
    return files[0]["id"] if files else ""


def get_master_sheet_id():
    sid = str(st.secrets.get("MASTER_SPREADSHEET_ID", "")).strip()
    if sid:
        return sid
    return find_file_id_by_name("autoprov_MASTER", "application/vnd.google-apps.spreadsheet")


def get_informative_doc_id():
    did = str(st.secrets.get("INFORMATIVE_DOC_ID", "")).strip()
    if did:
        return did
    return find_file_id_by_name("Informative", "application/vnd.google-apps.document")


def set_file_public_read(file_id: str):
    try:
        drive_service.permissions().create(
            fileId=file_id,
            body={"type": "anyone", "role": "reader"},
        ).execute()
    except Exception:
        pass


def upload_excel_as_sheet(uploaded_file, folder_id: str):
    file_name = re.sub(r"\.xlsx?$", "", uploaded_file.name, flags=re.IGNORECASE)
    media = MediaIoBaseUpload(
        io.BytesIO(uploaded_file.getvalue()),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        resumable=True,
    )
    meta = {
        "name": file_name,
        "parents": [folder_id],
        "mimeType": "application/vnd.google-apps.spreadsheet",
    }
    created = drive_service.files().create(body=meta, media_body=media, fields="id, name").execute()
    list_drive_files.clear()
    return created


def ensure_google_sheet_copy(file_obj: dict) -> str:
    if file_obj["mimeType"] == "application/vnd.google-apps.spreadsheet":
        return file_obj["id"]
    copied = (
        drive_service.files()
        .copy(
            fileId=file_obj["id"],
            body={
                "name": re.sub(r"\.xlsx?$", "", file_obj["name"], flags=re.IGNORECASE),
                "parents": [FOLDER_CONTATTI],
                "mimeType": "application/vnd.google-apps.spreadsheet",
            },
            fields="id",
        )
        .execute()
    )
    list_drive_files.clear()
    return copied["id"]


def upload_dataframe_as_sheet(df: pd.DataFrame, title: str, folder_id: str) -> dict:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Contatti")
    buf.seek(0)
    media = MediaIoBaseUpload(
        buf,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        resumable=True,
    )
    meta = {
        "name": title,
        "parents": [folder_id],
        "mimeType": "application/vnd.google-apps.spreadsheet",
    }
    created = drive_service.files().create(body=meta, media_body=media, fields="id, name").execute()
    list_drive_files.clear()
    return created


def upload_image_to_drive(uploaded_file, folder_id: str):
    media = MediaIoBaseUpload(
        io.BytesIO(uploaded_file.getvalue()),
        mimetype=uploaded_file.type or "image/png",
        resumable=True,
    )
    meta = {"name": uploaded_file.name, "parents": [folder_id]}
    created = drive_service.files().create(body=meta, media_body=media, fields="id, name").execute()
    set_file_public_read(created["id"])
    list_drive_files.clear()
    return created


def read_contacts_dataframe(file_obj: dict) -> pd.DataFrame:
    if file_obj["mimeType"] == "application/vnd.google-apps.spreadsheet":
        meta = sheets_service.spreadsheets().get(spreadsheetId=file_obj["id"]).execute()
        first_sheet = meta["sheets"][0]["properties"]["title"]
        res = (
            sheets_service.spreadsheets()
            .values()
            .get(spreadsheetId=file_obj["id"], range=f"'{first_sheet}'!A1:ZZ5000")
            .execute()
        )
        rows = res.get("values", [])
        if not rows:
            return pd.DataFrame()

        max_cols = max(len(r) for r in rows)
        raw_headers = list(rows[0]) + [""] * (max_cols - len(rows[0]))
        headers = []
        seen = {}
        for i, h in enumerate(raw_headers):
            base = str(h).strip() or f"Colonna_{i + 1}"
            cnt = seen.get(base, 0) + 1
            seen[base] = cnt
            headers.append(base if cnt == 1 else f"{base}_{cnt}")

        data = [list(r) + [""] * (max_cols - len(r)) for r in rows[1:]]
        return pd.DataFrame(data, columns=headers)
    else:
        request = drive_service.files().get_media(fileId=file_obj["id"])
        fh = io.BytesIO()
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
        fh.seek(0)
        return pd.read_excel(fh, dtype=str)


@st.cache_data(ttl=120, show_spinner=False)
def read_google_doc_text(doc_id: str) -> str:
    if not doc_id:
        return ""
    try:
        doc = docs_service.documents().get(documentId=doc_id).execute()
        parts = []
        for elem in doc.get("body", {}).get("content", []):
            para = elem.get("paragraph")
            if para:
                line = "".join(
                    r.get("textRun", {}).get("content", "")
                    for r in para.get("elements", [])
                )
                parts.append(line)
        return "".join(parts).strip()
    except Exception:
        return ""


def save_template_to_google_doc(title: str, state_payload: dict, plain_preview: str):
    safe_title = title.strip() or f"Template_{datetime.now().strftime('%Y%m%d_%H%M')}"
    res = call_apps_script(
        {
            "action": "save_template_doc",
            "folder_id": FOLDER_TESTI_MAIL,
            "title": safe_title,
            "state_payload": state_payload,
            "plain_preview": plain_preview,
        }
    )
    if not res.get("ok") or not res.get("id"):
        raise RuntimeError(f"Errore salvataggio Google Doc tramite Apps Script: {res.get('error')}")
    list_drive_files.clear()
    return {
        "id": res["id"],
        "name": res.get("name", safe_title),
        "webViewLink": res.get("webViewLink", f"https://docs.google.com/document/d/{res['id']}/edit"),
    }


def load_template_from_google_doc(doc_id: str):
    meta = drive_service.files().get(fileId=doc_id, fields="id, name, description").execute()
    desc = meta.get("description", "").strip()
    if not desc:
        return None
    try:
        return json.loads(desc)
    except Exception:
        return None


def apply_template_payload_to_session(loaded: dict):
    if "blocks" in loaded:
        st.session_state["blocks"] = loaded["blocks"]
    if "subject" in loaded:
        st.session_state["mail_subject"] = loaded["subject"]
    if "footer_logo_id" in loaded:
        st.session_state["footer_logo_id"] = loaded["footer_logo_id"]
    if "footer_logo_width_cm" in loaded:
        st.session_state["footer_logo_width_cm"] = loaded["footer_logo_width_cm"]


def read_master_sheet_tab(tab_name: str) -> pd.DataFrame:
    master_id = get_master_sheet_id()
    if not master_id:
        st.warning("ID del Foglio Master non trovato (controlla MASTER_SPREADSHEET_ID nei Secrets).")
        return pd.DataFrame()
    try:
        res = (
            sheets_service.spreadsheets()
            .values()
            .get(spreadsheetId=master_id, range=f"'{tab_name}'!A1:Z5000")
            .execute()
        )
        rows = res.get("values", [])
        if not rows:
            return pd.DataFrame()

        max_cols = max(len(r) for r in rows)
        raw_headers = list(rows[0]) + [""] * (max_cols - len(rows[0]))
        headers = [
            str(h).strip() or f"Col_{i + 1}"
            for i, h in enumerate(raw_headers)
        ]
        data = [list(r) + [""] * (max_cols - len(r)) for r in rows[1:]]
        return pd.DataFrame(data, columns=headers)
    except Exception as exc:
        st.error(f"Errore lettura scheda '{tab_name}': {exc}")
        return pd.DataFrame()


def drive_image_url(file_id: str) -> str:
    return f"https://lh3.googleusercontent.com/d/{file_id}"


# ==============================================================================
# LOGICA ATECO, FOTO AUTOMATICHE (XX E XX.1) E COLONNE PERSONALIZZAZIONE
# ==============================================================================
ATECO_ALIASES = {
    "codice_ateco",
    "codice ateco",
    "ateco",
    "cod ateco",
    "cod. ateco",
    "codice_attivita",
    "codice attività",
}

INTESTAZIONE_ALIASES = {
    "intestazione",
    "nominativo",
    "ragione sociale",
    "ragione_sociale",
    "denominazione",
    "azienda",
    "impresa",
    "nome",
}

EMAIL_ALIASES = {
    "email",
    "e-mail",
    "mail",
    "indirizzo email",
    "pec",
}

EXTRA_COLS = [
    "Codice_ATECO",
    "Personalizza",
    "Num_Foto_ATECO",
    "Foto_ATECO_File",
    "Foto_ATECO_File_2",
    "Foto_Match",
    "Stato_AI",
    "Zone_AI",
    "Istruzioni_Ollama",
    "AI_Oggetto",
    "AI_Testo_Completo",
    "AI_Intro",
    "AI_Corpo",
    "AI_Box_1",
    "AI_Box_2",
]


def normalize_ateco_code(val) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    s = str(val).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    digits = re.sub(r"\D", "", s)
    if len(digits) == 1:
        return digits.zfill(2)
    return digits


def is_truthy(val) -> bool:
    if isinstance(val, bool):
        return val
    return str(val or "").strip().upper() in {"TRUE", "VERO", "1", "SI", "SÌ", "YES"}


def build_photo_ateco_index(photo_files: list[dict]) -> dict[str, dict[str, dict]]:
    """
    Indicizza le foto in base alle prime 2 cifre del codice ATECO:
    - '01' -> slot '1' (es. 01.jpg)
    - '01.1' -> slot '2' (es. 01.1.jpg)
    - 'generica' -> slot '1' (fallback)
    """
    index: dict[str, dict[str, dict]] = {"generica": {}}
    for f in photo_files:
        name = str(f.get("name", "")).strip()
        if not name.lower().endswith(IMAGE_EXTS):
            continue
        stem = os.path.splitext(name)[0].strip().lower()
        if stem == "generica":
            index["generica"]["1"] = f
            continue
        m = re.match(r"^(\d{2})(?:\.(\d+))?$", stem)
        if not m:
            continue
        div2 = m.group(1)
        slot = "2" if m.group(2) == "1" else "1"
        index.setdefault(div2, {})[slot] = f
    return index


def match_photos_for_ateco(
    ateco_code: str,
    photo_index: dict[str, dict[str, dict]],
    num_photos: int = 1,
) -> tuple[str, str, str, str, str]:
    digits = normalize_ateco_code(ateco_code)
    div2 = digits[:2] if len(digits) >= 2 else ""
    bucket = photo_index.get(div2, {})
    gen_1 = photo_index.get("generica", {}).get("1")

    id1 = name1 = id2 = name2 = ""
    matches = []

    if num_photos >= 1:
        p1 = bucket.get("1") or gen_1
        if p1:
            id1, name1 = p1["id"], p1["name"]
            matches.append(f"Div {div2} (1)" if bucket.get("1") else "Generica (1)")

    if num_photos >= 2:
        p2 = bucket.get("2")
        if p2:
            id2, name2 = p2["id"], p2["name"]
            matches.append(f"Div {div2}.1 (2)")
        else:
            matches.append("2ª foto assente")

    if num_photos == 0:
        return "", "", "", "", "0 foto (escluse)"

    return id1, name1, id2, name2, " | ".join(matches) if matches else "Nessuna foto"


def prepare_segment_dataframe(df_raw: pd.DataFrame) -> pd.DataFrame:
    df = df_raw.copy()
    if df.empty:
        return pd.DataFrame(columns=["Intestazione", "Email"] + EXTRA_COLS)

    col_map = {}
    ateco_source_col = None
    int_source_col = None
    email_source_col = None

    for c in df.columns:
        low = str(c).strip().lower()
        if low in ATECO_ALIASES and ateco_source_col is None:
            ateco_source_col = c
        elif low in INTESTAZIONE_ALIASES and int_source_col is None:
            int_source_col = c
        elif low in EMAIL_ALIASES and email_source_col is None:
            email_source_col = c

    if "Intestazione" not in df.columns and int_source_col:
        col_map[int_source_col] = "Intestazione"
    if "Email" not in df.columns and email_source_col:
        col_map[email_source_col] = "Email"
    if "Codice_ATECO" not in df.columns and ateco_source_col:
        col_map[ateco_source_col] = "Codice_ATECO"

    if col_map:
        df = df.rename(columns=col_map)

    if "Intestazione" not in df.columns:
        df["Intestazione"] = df.iloc[:, 0].astype(str) if len(df.columns) > 0 else ""
    if "Email" not in df.columns:
        df["Email"] = ""

    for col in EXTRA_COLS:
        if col not in df.columns:
            df[col] = False if col == "Personalizza" else (1 if col == "Num_Foto_ATECO" else "")

    df = df.fillna("")
    df["Intestazione"] = df["Intestazione"].astype(str).str.strip()
    df["Email"] = df["Email"].astype(str).str.strip()
    df["Codice_ATECO"] = df["Codice_ATECO"].apply(normalize_ateco_code)
    df["Personalizza"] = df["Personalizza"].apply(is_truthy)
    return df.reset_index(drop=True)


# ==============================================================================
# STATO INIZIALE E CALLBACK RIORDINO BLOCCHI
# ==============================================================================
def default_blocks():
    return [
        {
            "id": "logo_top",
            "type": "logo",
            "label": "Logo (in alto)",
            "file_id": "",
            "file_name": "",
            "align": "center",
            "pos_x_cm": 0.0,
            "margin_top_cm": 0.2,
            "margin_bottom_cm": 0.3,
            "width_cm": 5.5,
            "height_cm": 0.0,
        },
        {
            "id": "intestazione",
            "type": "heading",
            "label": "Intestazione",
            "text": "**Spett.le [intestazione nome lista]**",
            "font_family": "Arial, sans-serif",
            "font_size": 22,
            "color": "#0F4C81",
            "bg_color": "#FFFFFF",
            "align": "left",
            "pos_x_cm": 0.0,
            "margin_top_cm": 0.2,
            "margin_bottom_cm": 0.2,
            "width_cm": 16.5,
            "height_cm": 0.0,
            "padding": 6,
        },
        {
            "id": "corpo_1",
            "type": "text",
            "label": "Corpo_1",
            "text": "Gentile cliente,\nscrivi qui il testo principale. Usa **grassetto**, *corsivo* o __sottolineato__ sulle singole parole.",
            "font_family": "Arial, sans-serif",
            "font_size": 15,
            "color": "#1E293B",
            "bg_color": "#FFFFFF",
            "align": "left",
            "pos_x_cm": 0.0,
            "margin_top_cm": 0.2,
            "margin_bottom_cm": 0.3,
            "width_cm": 16.5,
            "height_cm": 0.0,
            "padding": 8,
        },
        {
            "id": "img_1",
            "type": "image",
            "label": "IMG_1",
            "file_id": "",
            "file_name": "",
            "align": "center",
            "pos_x_cm": 0.0,
            "margin_top_cm": 0.2,
            "margin_bottom_cm": 0.3,
            "width_cm": 12.0,
            "height_cm": 0.0,
        },
    ]


def move_block_up(idx: int):
    blocks = st.session_state["blocks"]
    if 0 < idx < len(blocks):
        blocks[idx - 1], blocks[idx] = blocks[idx], blocks[idx - 1]
        st.session_state["blocks"] = list(blocks)


def move_block_down(idx: int):
    blocks = st.session_state["blocks"]
    if 0 <= idx < len(blocks) - 1:
        blocks[idx + 1], blocks[idx] = blocks[idx], blocks[idx + 1]
        st.session_state["blocks"] = list(blocks)


def delete_block(idx: int):
    blocks = st.session_state["blocks"]
    if 0 <= idx < len(blocks):
        blocks.pop(idx)
        st.session_state["blocks"] = list(blocks)


if "blocks" not in st.session_state:
    st.session_state["blocks"] = default_blocks()
if "footer_logo_id" not in st.session_state:
    st.session_state["footer_logo_id"] = ""
if "footer_logo_width_cm" not in st.session_state:
    st.session_state["footer_logo_width_cm"] = 4.0
if "mail_subject" not in st.session_state:
    st.session_state["mail_subject"] = "Comunicazione riservata a [intestazione nome lista]"


# ==============================================================================
# COMPILATORE HTML EMAIL (POSIZIONAMENTO IN CM + FORMATTAZIONE INLINE)
# ==============================================================================
def cm_to_px(cm_val: float) -> int:
    return int(round(float(cm_val) * 37.795))


def format_inline_text(raw_text: str) -> str:
    text = str(raw_text or "")
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text, flags=re.DOTALL)
    text = re.sub(r"__(.+?)__", r"<u>\1</u>", text, flags=re.DOTALL)
    text = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<i>\1</i>", text, flags=re.DOTALL)
    return text.replace("\n", "<br>")


def compute_box_margins(blk: dict) -> str:
    align = blk.get("align", "left")
    pos_x = float(blk.get("pos_x_cm", 0.0))
    mt = cm_to_px(blk.get("margin_top_cm", 0.2))
    mb = cm_to_px(blk.get("margin_bottom_cm", 0.2))

    if align == "libero" or pos_x > 0:
        ml = max(0, cm_to_px(pos_x))
        return f"margin-top:{mt}px;margin-bottom:{mb}px;margin-left:{ml}px;margin-right:auto;"
    if align == "center":
        return f"margin-top:{mt}px;margin-bottom:{mb}px;margin-left:auto;margin-right:auto;"
    if align == "right":
        return f"margin-top:{mt}px;margin-bottom:{mb}px;margin-left:auto;margin-right:0;"
    return f"margin-top:{mt}px;margin-bottom:{mb}px;margin-left:0;margin-right:auto;"


def build_email_html(
    blocks,
    footer_logo_id,
    footer_logo_w_cm,
    informative_text,
    docs_map,
    override_row: dict | None = None,
    photo_name_to_id: dict[str, str] | None = None,
    num_photos_ateco: int = 1,
):
    sections = []
    plain_lines = []
    ov = override_row or {}
    p_map = photo_name_to_id or {}

    ai_full = str(ov.get("AI_Testo_Completo", "")).strip()
    ai_intro = str(ov.get("AI_Intro", "")).strip()
    ai_corpo = str(ov.get("AI_Corpo", "")).strip()
    ai_box1 = str(ov.get("AI_Box_1", "")).strip()
    ai_box2 = str(ov.get("AI_Box_2", "")).strip()

    ov_foto_name = str(ov.get("Foto_ATECO_File", "")).strip()
    ov_foto_id = p_map.get(ov_foto_name, "")
    ov_foto2_name = str(ov.get("Foto_ATECO_File_2", "")).strip()
    ov_foto2_id = p_map.get(ov_foto2_name, "")

    row_num_photos = ov.get("Num_Foto_ATECO", num_photos_ateco)
    try:
        eff_num_photos = int(row_num_photos)
    except Exception:
        eff_num_photos = int(num_photos_ateco)

    if ai_full:
        sections.append(
            '<div style="width:100%;margin:8px 0 14px 0;padding:10px;background:#FFFFFF;'
            'border-radius:6px;font-family:Arial,sans-serif;font-size:15px;color:#1E293B;'
            'line-height:1.55;box-sizing:border-box;">'
            f"{format_inline_text(ai_full)}</div>"
        )
        plain_lines.append(ai_full)

    first_text_replaced = False
    image_slots_used = 0
    box_counter = 0

    for b in blocks:
        btype = b["type"]
        align = b.get("align", "left")
        text_align = align if align in ("left", "center", "right") else "left"
        margins_css = compute_box_margins(b)
        w_px = max(20, cm_to_px(b.get("width_cm", 16.5)))
        h_cm = float(b.get("height_cm", 0.0))
        h_px = cm_to_px(h_cm) if h_cm > 0 else 0

        if ai_full and btype in ("text", "box"):
            continue

        if btype in ("logo", "image"):
            fid = b.get("file_id", "")
            label_shown = b.get("label", "IMMAGINE")
            if btype == "image":
                image_slots_used += 1
                if eff_num_photos == 0 and (ov_foto_id or ov_foto2_id):
                    continue
                if image_slots_used == 1 and ov_foto_id and eff_num_photos >= 1:
                    fid = ov_foto_id
                    label_shown = ov_foto_name or label_shown
                elif image_slots_used == 2 and ov_foto2_id and eff_num_photos >= 2:
                    fid = ov_foto2_id
                    label_shown = ov_foto2_name or label_shown
            if fid:
                h_style = f"height:{h_px}px;object-fit:contain;" if h_px > 0 else "height:auto;"
                sections.append(
                    f'<div style="width:{w_px}px;max-width:100%;{margins_css}text-align:{text_align};">'
                    f'<img src="{drive_image_url(fid)}" alt="{label_shown}" '
                    f'style="display:block;max-width:100%;width:{w_px}px;{h_style}border-radius:4px;" />'
                    f"</div>"
                )
                plain_lines.append(f"[{label_shown}]")

        elif btype in ("heading", "text"):
            raw_text = b.get("text", "")
            if btype == "text":
                if not first_text_replaced and ai_intro:
                    raw_text = ai_intro
                    first_text_replaced = True
                elif ai_corpo:
                    raw_text = ai_corpo
            html_text = format_inline_text(raw_text)
            bg = b.get("bg_color", "#FFFFFF")
            pad = int(b.get("padding", 6))
            h_css = f"min-height:{h_px}px;" if h_px > 0 else ""
            sections.append(
                f'<div style="width:{w_px}px;max-width:100%;{h_css}{margins_css}'
                f'background:{bg};padding:{pad}px;border-radius:6px;text-align:{text_align};'
                f'font-family:{b.get("font_family", "Arial, sans-serif")};'
                f'font-size:{int(b.get("font_size", 15))}px;color:{b.get("color", "#1E293B")};'
                f'line-height:1.5;box-sizing:border-box;">'
                f"{html_text}</div>"
            )
            plain_lines.append(raw_text)

        elif btype == "box":
            shape = b.get("shape", "box")
            bg = b.get("bg_color", "#E3EEF8")
            border_col = b.get("border_color", "#0F4C81")
            border_w = int(b.get("border_width", 2))
            radius = int(b.get("border_radius", 8))
            if shape == "line":
                sections.append(
                    f'<div style="width:{w_px}px;max-width:100%;{margins_css}'
                    f'border-top:{border_w}px solid {border_col};"></div>'
                )
            else:
                box_counter += 1
                box_text = b.get("text", "")
                if box_counter == 1 and ai_box1:
                    box_text = ai_box1
                elif box_counter == 2 and ai_box2:
                    box_text = ai_box2
                h_css = f"min-height:{h_px}px;" if h_px > 0 else ""
                inner = format_inline_text(box_text)
                sections.append(
                    f'<div style="width:{w_px}px;max-width:100%;{h_css}{margins_css}'
                    f'background:{bg};border:{border_w}px solid {border_col};border-radius:{radius}px;'
                    f'padding:14px;text-align:{text_align};color:{b.get("text_color", "#0F2942")};'
                    f'font-family:Arial,sans-serif;font-size:14px;box-sizing:border-box;">{inner}</div>'
                )
                if box_text.strip():
                    plain_lines.append(box_text.strip())

        elif btype == "button":
            btn_text = b.get("text", "Scopri di più")
            bg = b.get("bg_color", "#0F4C81")
            fg = b.get("text_color", "#FFFFFF")
            btn_h_px = max(24, h_px if h_px > 0 else cm_to_px(1.2))
            link_type = b.get("link_type", "url")
            href = b.get("url", "#")
            if link_type == "drive_doc" and b.get("doc_id"):
                doc_obj = docs_map.get(b["doc_id"])
                href = doc_obj["webViewLink"] if doc_obj else f"https://drive.google.com/file/d/{b['doc_id']}/view"
            sections.append(
                f'<div style="width:{w_px}px;max-width:100%;{margins_css}text-align:center;">'
                f'<a href="{href}" target="_blank" style="display:block;width:100%;height:{btn_h_px}px;'
                f'line-height:{btn_h_px}px;background:{bg};color:{fg};text-decoration:none;font-weight:bold;'
                f'font-family:Arial,sans-serif;font-size:15px;border-radius:6px;text-align:center;">'
                f"{btn_text}</a></div>"
            )
            plain_lines.append(f"[PULSANTE: {btn_text} -> {href}]")

    if eff_num_photos >= 2 and ov_foto2_id and image_slots_used < 2:
        w_px = max(20, cm_to_px(12.0))
        sections.append(
            f'<div style="width:{w_px}px;max-width:100%;margin:8px auto 12px auto;text-align:center;">'
            f'<img src="{drive_image_url(ov_foto2_id)}" alt="{ov_foto2_name}" '
            f'style="display:block;max-width:100%;width:{w_px}px;height:auto;border-radius:4px;" />'
            f"</div>"
        )
        plain_lines.append(f"[{ov_foto2_name}]")

    footer_parts = []
    if footer_logo_id:
        fw_px = max(20, cm_to_px(footer_logo_w_cm))
        footer_parts.append(
            f'<div style="text-align:center;margin-bottom:10px;">'
            f'<img src="{drive_image_url(footer_logo_id)}" style="max-width:100%;width:{fw_px}px;height:auto;" />'
            f"</div>"
        )
    if informative_text:
        info_html = informative_text.replace("\n", "<br>")
        footer_parts.append(
            f'<div style="font-size:11px;color:#5B738B;line-height:1.4;text-align:justify;">{info_html}</div>'
        )
        plain_lines.append("\n--- INFORMATIVE ---\n" + informative_text)

    footer_parts.append(
        '<div style="margin-top:14px;text-align:center;font-size:12px;color:#5B738B;">'
        'Se non desideri più ricevere queste comunicazioni, '
        '<a href="{{UNSUBSCRIBE_URL}}" style="color:#0F4C81;font-weight:bold;">clicca qui per disiscriverti</a>.'
        "</div>"
    )

    full_html = (
        '<div style="width:680px;max-width:100%;margin:0 auto;background:#FFFFFF;border:1px solid #D6E4F0;'
        'border-radius:10px;padding:24px;font-family:Arial,sans-serif;box-sizing:border-box;">'
        + "".join(sections)
        + '<div style="margin-top:24px;padding-top:16px;border-top:1px solid #D6E4F0;">'
        + "".join(footer_parts)
        + "</div></div>"
    )
    return full_html, "\n\n".join(plain_lines)


def inject_row_placeholders(html_str: str, row_dict: dict) -> str:
    intestazione = str(row_dict.get("Intestazione", "")).strip()
    out = re.sub(r"\[intestazione nome lista\]", intestazione, html_str, flags=re.IGNORECASE)
    out = re.sub(r"\{\{nominativo\}\}", intestazione, out, flags=re.IGNORECASE)
    out = re.sub(r"\{\{codice_ateco\}\}", str(row_dict.get("Codice_ATECO", "")).strip(), out, flags=re.IGNORECASE)
    return out


# ==============================================================================
# MOTORE UNICO: COMPOSIZIONE + PERSONALIZZAZIONE ATECO/OLLAMA + AUTOMAZIONE
# ==============================================================================
def render_composer_and_automation_page(
    mode_key: str,
    contact_files: list[dict],
    photo_files: list[dict],
    ateco_photo_files: list[dict],
    doc_files: list[dict],
    saved_templates: list[dict],
    informative_text: str,
    docs_map: dict,
):
    photo_options = {"— Nessuna immagine —": ""} | {f["name"]: f["id"] for f in photo_files}
    photo_id_to_name = {v: k for k, v in photo_options.items()}
    ateco_photo_name_to_id = {f["name"]: f["id"] for f in ateco_photo_files}
    photo_name_to_id = {f["name"]: f["id"] for f in photo_files} | ateco_photo_name_to_id
    photo_index = build_photo_ateco_index(ateco_photo_files)

    if mode_key == "SOCI":
        st.markdown("### Mail Soci — Composizione, Personalizzazione ATECO & Automazione")
        st.caption("Stesso editor completo di Composizione & Automazione, con personalizzazione automatica foto ATECO e testi (anche con Ollama) per i Soci.")
        default_camp_name = "Campagna Soci"
    elif mode_key == "PROSPECT":
        st.markdown("### Mail Prospect — Composizione, Personalizzazione ATECO & Automazione")
        st.caption("Stesso editor completo di Composizione & Automazione, con personalizzazione automatica foto ATECO e testi (anche con Ollama) per i Prospect.")
        default_camp_name = "Campagna Prospect"
    else:
        default_camp_name = "Campagna Alpha"

    # --- TASTO RAPIDO "SCEGLI TEMPLATE" (PRECOMPILA SENZA INVIARE) ---
    with st.container():
        tpl_col1, tpl_col2 = st.columns([3, 1])
        if saved_templates:
            tpl_map = {f["name"]: f["id"] for f in saved_templates}
            with tpl_col1:
                sel_tpl_quick = st.selectbox(
                    "Scegli template già fatto (Drive)",
                    ["— Seleziona template —"] + list(tpl_map.keys()),
                    key=f"sel_tpl_quick_{mode_key}",
                )
            with tpl_col2:
                st.write("")
                if st.button("📋 Scegli template", key=f"btn_choose_tpl_{mode_key}"):
                    if sel_tpl_quick == "— Seleziona template —":
                        st.warning("Seleziona prima un template dall'elenco.")
                    else:
                        loaded = load_template_from_google_doc(tpl_map[sel_tpl_quick])
                        if loaded and "blocks" in loaded:
                            apply_template_payload_to_session(loaded)
                            st.success(f"Template '{sel_tpl_quick}' caricato. Ora scegli destinatari, data e ora.")
                            st.rerun()
                        else:
                            st.warning("Questo Google Doc non contiene metadati di layout salvati da autoprov.")

    with st.expander("📂 Dettagli archivio template salvati (da Google Docs)", expanded=False):
        if saved_templates:
            tpl_map = {f["name"]: f["id"] for f in saved_templates}
            sel_tpl_name = st.selectbox("Seleziona template salvato", list(tpl_map.keys()), key=f"sel_tpl_{mode_key}")
            if st.button("Ricarica blocchi dal Google Doc", key=f"btn_ld_tpl_{mode_key}"):
                loaded = load_template_from_google_doc(tpl_map[sel_tpl_name])
                if loaded and "blocks" in loaded:
                    apply_template_payload_to_session(loaded)
                    st.success(f"Template '{sel_tpl_name}' ricaricato correttamente!")
                    st.rerun()
                else:
                    st.warning("Questo Google Doc non contiene metadati di layout salvati da autoprov.")
        else:
            st.info("Nessun template salvato nella cartella Testi Mail su Drive.")

    # --- 1. DESTINATARI, LISTE CONTATTI E LIBRERIA FOTO ---
    st.markdown("### 1. Destinatari, Liste Contatti e Libreria Foto")
    col_list, col_photo = st.columns(2)

    selected_contact_obj = None
    contacts_df = pd.DataFrame()

    with col_list:
        st.markdown("**Lista Contatti (Drive)**")
        list_choices = ["— Nessuna lista (solo invio manuale A:) —", "➕ Carica nuova lista (.xlsx)"] + [
            f["name"] for f in contact_files
        ]
        chosen_list = st.selectbox("Scegli lista contatti", list_choices, key=f"chosen_list_{mode_key}")

        if chosen_list == "➕ Carica nuova lista (.xlsx)":
            st.info(
                "**Come organizzare il file Excel:**\n"
                "- **Riga 1 (intestazioni):** inserisci `Intestazione` (o `Nominativo`), `Email` e `Codice_ATECO` (o `ATECO`).\n"
                "- **Più mail per lo stesso contatto:** puoi inserirle nella stessa cella separate da `;` (es. `a@x.it; b@x.it`) oppure aggiungere colonne `Email_2`, `PEC`, ecc.\n"
                "- Il file viene caricato automaticamente su Drive e convertito in Foglio Google."
            )
            up_xlsx = st.file_uploader("Carica file Excel (.xlsx)", type=["xlsx"], key=f"up_xlsx_{mode_key}")
            if up_xlsx and st.button("Carica lista su Google Drive", key=f"btn_up_xlsx_{mode_key}"):
                with st.spinner("Caricamento e conversione su Drive..."):
                    created = upload_excel_as_sheet(up_xlsx, FOLDER_CONTATTI)
                st.success(f"Lista '{created['name']}' caricata su Drive!")
                st.rerun()
        elif chosen_list != "— Nessuna lista (solo invio manuale A:) —":
            selected_contact_obj = next((f for f in contact_files if f["name"] == chosen_list), None)
            if selected_contact_obj:
                try:
                    contacts_df = read_contacts_dataframe(selected_contact_obj)
                    st.caption(f"Contatti rilevati (righe): **{len(contacts_df)}**")
                    with st.expander("Anteprima contatti (prime 5 righe)", key=f"exp_cnt_{mode_key}"):
                        st.dataframe(contacts_df.head(5), use_container_width=True)
                except Exception as exc:
                    st.error(f"Impossibile leggere la lista: {exc}")

    with col_photo:
        st.markdown("**Libreria Foto / Loghi (Drive)**")
        photo_choice = st.selectbox(
            "Foto disponibili su Drive",
            ["➕ Carica nuova foto"] + [f["name"] for f in photo_files],
            key=f"photo_choice_{mode_key}",
        )
        if photo_choice == "➕ Carica nuova foto":
            up_img = st.file_uploader("Carica immagine (PNG/JPG)", type=["png", "jpg", "jpeg", "webp"], key=f"up_img_{mode_key}")
            if up_img and st.button("Carica foto su Google Drive", key=f"btn_up_img_{mode_key}"):
                with st.spinner("Caricamento immagine su Drive..."):
                    created_img = upload_image_to_drive(up_img, FOLDER_FOTO)
                st.success(f"Immagine '{created_img['name']}' caricata e resa visibile nelle email!")
                st.rerun()
        else:
            sel_img_obj = next((f for f in photo_files if f["name"] == photo_choice), None)
            if sel_img_obj:
                st.image(drive_image_url(sel_img_obj["id"]), width=180, caption=sel_img_obj["name"])
        st.caption(f"Cartella foto ATECO (`05_foto_ateco`): **{len(ateco_photo_files)}** file rilevati.")

    c_to, c_cc, c_sub = st.columns([1, 1, 1.4])
    with c_to:
        to_manual = st.text_input("A: (singole email separate da virgola)", placeholder="cliente@esempio.it", key=f"to_man_{mode_key}")
    with c_cc:
        cc_manual = st.text_input("CC: (copia conoscenza)", placeholder="copia@confeserfidi.it", key=f"cc_man_{mode_key}")
    with c_sub:
        st.session_state["mail_subject"] = st.text_input(
            "Oggetto della mail",
            value=st.session_state["mail_subject"],
            help="Puoi usare il segnaposto [intestazione nome lista]",
            key=f"subj_{mode_key}",
        )

    # --- PERSONALIZZAZIONE AUTOMATICA (ATECO FOTO 1/2 + OGGETTO/CORPO/BOX + OLLAMA) ---
    k_prev = f"perso_prev_{mode_key}"
    k_show = f"perso_show_{mode_key}"
    k_ver = f"perso_ver_{mode_key}"
    k_zones = f"perso_zones_{mode_key}"
    k_instr = f"perso_instr_{mode_key}"
    k_photo_flag = f"perso_photo_{mode_key}"
    k_num_photos = f"perso_num_photos_{mode_key}"

    with st.expander("✨ Personalizzazione Automatica (05_foto_ateco -> 1 o 2 Foto + Oggetto / Corpo / Box con Ollama)", expanded=(mode_key in ("SOCI", "PROSPECT"))):
        st.caption(
            "Scegli quante foto ATECO includere da `05_foto_ateco` (prime 2 cifre: es. `01` e `01.1`), quali blocchi personalizzare "
            "(incluso **Oggetto**, **Corpo** e **Box**) e le indicazioni per Ollama."
        )

        pf1, pf2 = st.columns([2, 1])
        with pf1:
            auto_foto = st.checkbox(
                "Personalizza foto in automatico da 05_foto_ateco (prime 2 cifre: es. 01 e 01.1)",
                value=True,
                key=f"chk_afoto_{mode_key}",
            )
        with pf2:
            num_photos_ateco = st.radio(
                "Foto ATECO per mail",
                options=[0, 1, 2],
                index=1,
                horizontal=True,
                format_func=lambda x: f"{x} foto" if x != 1 else "1 foto",
                key=f"rad_num_photos_{mode_key}",
            )

        st.markdown("**Scegli cosa personalizzare (Oggetto, Corpo o Box):**")
        pz1, pz2, pz3, pz4, pz5, pz6 = st.columns(6)
        with pz1:
            p_oggetto = st.checkbox("Oggetto", value=False, key=f"pz_subj_{mode_key}")
        with pz2:
            p_tutto = st.checkbox("Intero testo", value=False, key=f"pz_all_{mode_key}")
        with pz3:
            p_intro = st.checkbox("Introduzione", value=False, disabled=p_tutto, key=f"pz_intro_{mode_key}")
        with pz4:
            p_corpo = st.checkbox("Corpo", value=False, disabled=p_tutto, key=f"pz_corpo_{mode_key}")
        with pz5:
            p_box1 = st.checkbox("Box 1", value=True, disabled=p_tutto, key=f"pz_b1_{mode_key}")
        with pz6:
            p_box2 = st.checkbox("Box 2", value=False, disabled=p_tutto, key=f"pz_b2_{mode_key}")

        available_text_blocks = [b.get("label", b.get("id", "")) for b in st.session_state["blocks"] if b.get("type") == "text"]
        available_box_blocks = [b.get("label", b.get("id", "")) for b in st.session_state["blocks"] if b.get("type") == "box"]
        sel_blocks_col1, sel_blocks_col2 = st.columns(2)
        with sel_blocks_col1:
            chosen_corpo_labels = st.multiselect(
                "Corpi specifici da includere (opzionale)",
                options=available_text_blocks,
                default=available_text_blocks[:1] if p_corpo and available_text_blocks else [],
                key=f"ms_corpo_{mode_key}",
            )
        with sel_blocks_col2:
            chosen_box_labels = st.multiselect(
                "Box specifici da includere (opzionale)",
                options=available_box_blocks,
                default=available_box_blocks[:1] if p_box1 and available_box_blocks else [],
                key=f"ms_box_{mode_key}",
            )

        zone_scelte = []
        if p_oggetto:
            zone_scelte.append("OGGETTO")
        if p_tutto:
            zone_scelte.append("TUTTO")
        else:
            if p_intro:
                zone_scelte.append("INTRO")
            if p_corpo or chosen_corpo_labels:
                zone_scelte.append("CORPO")
            if p_box1 or chosen_box_labels:
                zone_scelte.append("BOX_1")
            if p_box2:
                zone_scelte.append("BOX_2")
        zone_effettive = ";".join(zone_scelte)

        default_istruzioni = (
            "Personalizza oggetto e testo per un'impresa socia Confeserfidi in base al settore del codice ATECO (prime 2 cifre), "
            "seguendo tono formale e senza inventare dati, tassi o agevolazioni non indicate."
            if mode_key == "SOCI"
            else "Personalizza oggetto e testo per una potenziale impresa cliente in base al settore del codice ATECO (prime 2 cifre), "
            "seguendo tono professionale e diretto e senza inventare offerte o promesse non indicate."
        )
        istruzioni_ollama = st.text_area(
            "Indicazioni per Ollama (valide per oggetto, corpo e box)",
            value=default_istruzioni,
            height=90,
            key=f"txt_oll_{mode_key}",
        )

        oa1, oa2 = st.columns(2)
        with oa1:
            if st.button("🎯 Personalizza Oggetto con Ollama (ATECO)", key=f"btn_oll_subj_{mode_key}"):
                sample_row = contacts_df.iloc[0].to_dict() if not contacts_df.empty else {"Intestazione": "", "Codice_ATECO": ""}
                with st.spinner("Generazione oggetto con Ollama..."):
                    try:
                        new_subj = ollama_personalize_target(
                            target_label="Oggetto email",
                            current_text=st.session_state["mail_subject"],
                            instructions=istruzioni_ollama,
                            company_row=sample_row,
                            mode_key=mode_key,
                        )
                        if new_subj:
                            st.session_state["mail_subject"] = new_subj
                            st.success("Oggetto aggiornato con Ollama!")
                            st.rerun()
                    except Exception as exc:
                        st.error(f"Errore Ollama sull'oggetto: {exc}")

        with oa2:
            if st.button("✨ Personalizza in automatico", type="primary", key=f"btn_perso_go_{mode_key}"):
                if contacts_df.empty:
                    st.warning("Carica o seleziona prima una lista contatti qui sopra.")
                else:
                    df_work = prepare_segment_dataframe(contacts_df)
                    df_work["_Foto_Orig"] = df_work["Foto_ATECO_File"].astype(str)
                    df_work["_Foto2_Orig"] = df_work["Foto_ATECO_File_2"].astype(str)
                    df_work["_Match_Orig"] = df_work["Foto_Match"].astype(str)

                    df_work["Personalizza"] = True
                    df_work["Num_Foto_ATECO"] = int(num_photos_ateco)

                    if auto_foto:
                        f1_names, f2_names, f_matches = [], [], []
                        for code in df_work["Codice_ATECO"]:
                            _, fname1, _, fname2, mlabel = match_photos_for_ateco(
                                code, photo_index, num_photos=int(num_photos_ateco)
                            )
                            f1_names.append(fname1)
                            f2_names.append(fname2)
                            f_matches.append(mlabel)
                        df_work["Foto_ATECO_File"] = f1_names
                        df_work["Foto_ATECO_File_2"] = f2_names
                        df_work["Foto_Match"] = f_matches

                    st.session_state[k_prev] = df_work
                    st.session_state[k_show] = True
                    st.session_state[k_zones] = zone_effettive
                    st.session_state[k_instr] = istruzioni_ollama.strip()
                    st.session_state[k_photo_flag] = auto_foto
                    st.session_state[k_num_photos] = int(num_photos_ateco)
                    st.session_state[k_ver] = st.session_state.get(k_ver, 0) + 1
                    st.rerun()

    df_final_customized: pd.DataFrame | None = None
    row_overrides_by_email: dict[str, dict] = {}

    if st.session_state.get(k_show) and k_prev in st.session_state:
        st.markdown("#### Anteprima lista: scegli quali imprese personalizzare")
        df_prev: pd.DataFrame = st.session_state[k_prev]
        ver = st.session_state.get(k_ver, 0)

        b_s1, b_s2, b_s3, _ = st.columns([1, 1, 1.5, 2])
        with b_s1:
            if st.button("☑️ Seleziona tutte", key=f"btn_all_{mode_key}"):
                df_prev = df_prev.copy()
                df_prev["Personalizza"] = True
                st.session_state[k_prev] = df_prev
                st.session_state[k_ver] = ver + 1
                st.rerun()
        with b_s2:
            if st.button("⬜ Deseleziona tutte", key=f"btn_none_{mode_key}"):
                df_prev = df_prev.copy()
                df_prev["Personalizza"] = False
                st.session_state[k_prev] = df_prev
                st.session_state[k_ver] = ver + 1
                st.rerun()
        with b_s3:
            if st.button("🤖 Genera testi Ollama (zone scelte)", key=f"btn_oll_batch_{mode_key}"):
                z_cur = st.session_state.get(k_zones, "")
                ins_cur = st.session_state.get(k_instr, "")
                if not z_cur:
                    st.warning("Seleziona almeno una zona (Oggetto, Introduzione, Corpo, Box 1, Box 2 o Intero testo).")
                else:
                    df_oll = df_prev.copy()
                    base_corpo = "\n".join(b.get("text", "") for b in st.session_state["blocks"] if b.get("type") == "text")
                    base_boxes = [b.get("text", "") for b in st.session_state["blocks"] if b.get("type") == "box"]
                    base_b1 = base_boxes[0] if len(base_boxes) > 0 else ""
                    base_b2 = base_boxes[1] if len(base_boxes) > 1 else ""
                    ok_oll = 0
                    with st.spinner("Elaborazione con Ollama sulle imprese flaggate..."):
                        for idx_o in df_oll.index:
                            if not bool(df_oll.at[idx_o, "Personalizza"]):
                                continue
                            row_d = df_oll.loc[idx_o].to_dict()
                            try:
                                if "OGGETTO" in z_cur:
                                    df_oll.at[idx_o, "AI_Oggetto"] = ollama_personalize_target(
                                        "Oggetto", st.session_state["mail_subject"], ins_cur, row_d, mode_key
                                    )
                                if "TUTTO" in z_cur:
                                    df_oll.at[idx_o, "AI_Testo_Completo"] = ollama_personalize_target(
                                        "Intero testo mail", base_corpo, ins_cur, row_d, mode_key
                                    )
                                else:
                                    if "INTRO" in z_cur:
                                        df_oll.at[idx_o, "AI_Intro"] = ollama_personalize_target(
                                            "Introduzione", base_corpo[:300], ins_cur, row_d, mode_key
                                        )
                                    if "CORPO" in z_cur:
                                        df_oll.at[idx_o, "AI_Corpo"] = ollama_personalize_target(
                                            f"Corpo ({', '.join(chosen_corpo_labels) or 'Corpo_1'})",
                                            base_corpo,
                                            ins_cur,
                                            row_d,
                                            mode_key,
                                        )
                                    if "BOX_1" in z_cur:
                                        df_oll.at[idx_o, "AI_Box_1"] = ollama_personalize_target(
                                            f"Box 1 ({', '.join(chosen_box_labels) or 'Box_1'})",
                                            base_b1,
                                            ins_cur,
                                            row_d,
                                            mode_key,
                                        )
                                    if "BOX_2" in z_cur:
                                        df_oll.at[idx_o, "AI_Box_2"] = ollama_personalize_target(
                                            "Box 2", base_b2, ins_cur, row_d, mode_key
                                        )
                                df_oll.at[idx_o, "Stato_AI"] = "GENERATO_OLLAMA"
                                ok_oll += 1
                            except Exception as exc:
                                df_oll.at[idx_o, "Stato_AI"] = f"ERRORE_OLLAMA: {exc}"
                    st.session_state[k_prev] = df_oll
                    st.session_state[k_ver] = ver + 1
                    st.success(f"Ollama completato su {ok_oll} imprese.")
                    st.rerun()

        vis_cols = [
            "Personalizza",
            "Intestazione",
            "Email",
            "Codice_ATECO",
            "Num_Foto_ATECO",
            "Foto_ATECO_File",
            "Foto_ATECO_File_2",
            "Foto_Match",
        ]
        photo_opts_list = sorted(
            set(
                [""]
                + list(ateco_photo_name_to_id.keys())
                + [str(x) for x in df_prev["Foto_ATECO_File"].tolist() if str(x)]
                + [str(x) for x in df_prev["Foto_ATECO_File_2"].tolist() if str(x)]
            )
        )

        edited_df = st.data_editor(
            df_prev[vis_cols],
            hide_index=True,
            use_container_width=True,
            key=f"ed_prev_{mode_key}_{ver}",
            disabled=["Email", "Codice_ATECO", "Foto_Match"],
            column_config={
                "Personalizza": st.column_config.CheckboxColumn("Personalizza", default=True),
                "Intestazione": st.column_config.TextColumn("Intestazione"),
                "Num_Foto_ATECO": st.column_config.SelectboxColumn("N. Foto", options=[0, 1, 2]),
                "Foto_ATECO_File": st.column_config.SelectboxColumn("Foto 1 (XX)", options=photo_opts_list),
                "Foto_ATECO_File_2": st.column_config.SelectboxColumn("Foto 2 (XX.1)", options=photo_opts_list),
            },
        )

        df_out = df_prev.copy()
        for col in ["Personalizza", "Intestazione", "Num_Foto_ATECO", "Foto_ATECO_File", "Foto_ATECO_File_2"]:
            df_out[col] = edited_df[col].values

        z_s = st.session_state.get(k_zones, "")
        ins_s = st.session_state.get(k_instr, "")
        pf_s = st.session_state.get(k_photo_flag, True)

        for idx in df_out.index:
            if bool(df_out.at[idx, "Personalizza"]):
                df_out.at[idx, "Zone_AI"] = z_s
                df_out.at[idx, "Istruzioni_Ollama"] = ins_s
                if not str(df_out.at[idx, "Stato_AI"]).startswith("GENERATO_OLLAMA"):
                    if z_s:
                        df_out.at[idx, "Stato_AI"] = "DA_GENERARE"
                    elif pf_s:
                        df_out.at[idx, "Stato_AI"] = "FOTO_ASSEGNATA"
                    else:
                        df_out.at[idx, "Stato_AI"] = "NON_RICHIESTA"
            else:
                df_out.at[idx, "Foto_ATECO_File"] = df_out.at[idx, "_Foto_Orig"]
                df_out.at[idx, "Foto_ATECO_File_2"] = df_out.at[idx, "_Foto2_Orig"]
                df_out.at[idx, "Foto_Match"] = df_out.at[idx, "_Match_Orig"]
                df_out.at[idx, "Zone_AI"] = ""
                df_out.at[idx, "Stato_AI"] = "NON_RICHIESTA"

        df_final_customized = df_out.drop(columns=["_Foto_Orig", "_Foto2_Orig", "_Match_Orig"], errors="ignore")

        st.caption(
            f"Imprese flaggate: **{int(edited_df['Personalizza'].sum())}/{len(edited_df)}** | "
            f"Con Foto 1: **{int((edited_df['Foto_ATECO_File'].astype(str).str.strip() != '').sum())}** | "
            f"Con Foto 2: **{int((edited_df['Foto_ATECO_File_2'].astype(str).str.strip() != '').sum())}** | "
            f"Zone testo: **{z_s or 'Nessuna (solo foto)'}**"
        )

        with st.expander("✍️ Personalizza oggetto / testo di una singola impresa (opzionale)", expanded=False):
            labels_imp = [f"{i + 1}. {r['Intestazione'] or r['Email']} (ATECO: {r['Codice_ATECO'] or 'n/d'})" for i, r in df_final_customized.iterrows()]
            sel_imp_idx = st.selectbox("Scegli impresa", range(len(labels_imp)), format_func=lambda x: labels_imp[x], key=f"sel_imp_ov_{mode_key}")
            imp_dict = df_final_customized.iloc[sel_imp_idx].to_dict()
            o_subj = st.text_input("AI_Oggetto", value=str(imp_dict.get("AI_Oggetto", "")), key=f"ov_s_{mode_key}_{sel_imp_idx}")
            o_intro = st.text_area("AI_Intro", value=str(imp_dict.get("AI_Intro", "")), height=60, key=f"ov_i_{mode_key}_{sel_imp_idx}")
            o_corpo = st.text_area("AI_Corpo", value=str(imp_dict.get("AI_Corpo", "")), height=60, key=f"ov_c_{mode_key}_{sel_imp_idx}")
            o_b1 = st.text_area("AI_Box_1", value=str(imp_dict.get("AI_Box_1", "")), height=60, key=f"ov_b1_{mode_key}_{sel_imp_idx}")
            o_b2 = st.text_area("AI_Box_2", value=str(imp_dict.get("AI_Box_2", "")), height=60, key=f"ov_b2_{mode_key}_{sel_imp_idx}")
            o_all = st.text_area("AI_Testo_Completo", value=str(imp_dict.get("AI_Testo_Completo", "")), height=60, key=f"ov_all_{mode_key}_{sel_imp_idx}")
            if st.button("Salva ritocco impresa", key=f"btn_ov_save_{mode_key}_{sel_imp_idx}"):
                df_mod = st.session_state[k_prev].copy()
                df_mod.at[sel_imp_idx, "AI_Oggetto"] = o_subj.strip()
                df_mod.at[sel_imp_idx, "AI_Intro"] = o_intro.strip()
                df_mod.at[sel_imp_idx, "AI_Corpo"] = o_corpo.strip()
                df_mod.at[sel_imp_idx, "AI_Box_1"] = o_b1.strip()
                df_mod.at[sel_imp_idx, "AI_Box_2"] = o_b2.strip()
                df_mod.at[sel_imp_idx, "AI_Testo_Completo"] = o_all.strip()
                st.session_state[k_prev] = df_mod
                st.success("Ritocco salvato per l'impresa selezionata.")
                st.rerun()

        for _, r_item in df_final_customized.iterrows():
            em_key = str(r_item.get("Email", "")).strip().lower()
            if em_key:
                row_overrides_by_email[em_key] = r_item.to_dict()

    st.markdown("---")

    # --- 2. COMPOSIZIONE LAYOUT EMAIL ---
    st.markdown("### 2. Composizione Layout Email (Misure in cm + Formattazione singole parole)")
    add_c1, add_c2, add_c3, add_c4, add_c5 = st.columns(5)
    with add_c1:
        if st.button("➕ Aggiungi Corpo", key=f"add_corpo_{mode_key}"):
            n = sum(1 for b in st.session_state["blocks"] if b["type"] == "text") + 1
            st.session_state["blocks"].append(
                {
                    "id": f"corpo_{uuid.uuid4().hex[:6]}",
                    "type": "text",
                    "label": f"Corpo_{n}",
                    "text": f"Nuovo testo Corpo_{n}...",
                    "font_family": "Arial, sans-serif",
                    "font_size": 15,
                    "color": "#1E293B",
                    "bg_color": "#FFFFFF",
                    "align": "left",
                    "pos_x_cm": 0.0,
                    "margin_top_cm": 0.2,
                    "margin_bottom_cm": 0.2,
                    "width_cm": 16.5,
                    "height_cm": 0.0,
                    "padding": 8,
                }
            )
            st.rerun()
    with add_c2:
        if st.button("➕ Aggiungi IMG", key=f"add_img_{mode_key}"):
            n = sum(1 for b in st.session_state["blocks"] if b["type"] == "image") + 1
            st.session_state["blocks"].append(
                {
                    "id": f"img_{uuid.uuid4().hex[:6]}",
                    "type": "image",
                    "label": f"IMG_{n}",
                    "file_id": "",
                    "file_name": "",
                    "align": "center",
                    "pos_x_cm": 0.0,
                    "margin_top_cm": 0.2,
                    "margin_bottom_cm": 0.3,
                    "width_cm": 10.0,
                    "height_cm": 0.0,
                }
            )
            st.rerun()
    with add_c3:
        if st.button("➕ Aggiungi Box / Linea", key=f"add_box_{mode_key}"):
            st.session_state["blocks"].append(
                {
                    "id": f"box_{uuid.uuid4().hex[:6]}",
                    "type": "box",
                    "label": "Box / Forma",
                    "shape": "box",
                    "text": "Riquadro **evidenziato**",
                    "bg_color": "#E3EEF8",
                    "border_color": "#0F4C81",
                    "text_color": "#0F2942",
                    "border_width": 2,
                    "border_radius": 8,
                    "align": "center",
                    "pos_x_cm": 0.0,
                    "margin_top_cm": 0.2,
                    "margin_bottom_cm": 0.3,
                    "width_cm": 16.5,
                    "height_cm": 1.5,
                }
            )
            st.rerun()
    with add_c4:
        if st.button("➕ Aggiungi Tasto (CTA)", key=f"add_btn_{mode_key}"):
            st.session_state["blocks"].append(
                {
                    "id": f"btn_{uuid.uuid4().hex[:6]}",
                    "type": "button",
                    "label": "Tasto CTA",
                    "text": "Scarica documento",
                    "bg_color": "#0F4C81",
                    "text_color": "#FFFFFF",
                    "align": "center",
                    "pos_x_cm": 0.0,
                    "margin_top_cm": 0.3,
                    "margin_bottom_cm": 0.3,
                    "width_cm": 6.0,
                    "height_cm": 1.2,
                    "link_type": "url",
                    "url": "https://www.confeserfidi.it",
                    "doc_id": "",
                }
            )
            st.rerun()
    with add_c5:
        if st.button("🔄 Ripristina layout base", key=f"reset_blk_{mode_key}"):
            st.session_state["blocks"] = default_blocks()
            st.rerun()

    ed_col, prev_col = st.columns([1.15, 1])

    with ed_col:
        blocks = st.session_state["blocks"]
        for i, blk in enumerate(blocks):
            with st.expander(f"{i + 1}. {blk['label']}", expanded=(i < 3), key=f"exp_blk_{mode_key}_{blk['id']}"):
                m1, m2, m3, m4 = st.columns([1, 1, 2, 1])
                with m1:
                    st.button("⬆️ Su", key=f"up_{mode_key}_{blk['id']}", on_click=move_block_up, args=(i,), disabled=(i == 0))
                with m2:
                    st.button("⬇️ Giù", key=f"dn_{mode_key}_{blk['id']}", on_click=move_block_down, args=(i,), disabled=(i == len(blocks) - 1))
                with m3:
                    align_opts = ["left", "center", "right", "libero"]
                    cur_al = blk.get("align", "left")
                    if cur_al not in align_opts:
                        cur_al = "left"
                    blk["align"] = st.selectbox(
                        "Allineamento",
                        align_opts,
                        index=align_opts.index(cur_al),
                        format_func=lambda x: {"left": "Sinistra", "center": "Centro", "right": "Destra", "libero": "Libero (usa cm da sinistra)"}[x],
                        key=f"al_{mode_key}_{blk['id']}",
                    )
                with m4:
                    st.button("🗑️", key=f"del_{mode_key}_{blk['id']}", on_click=delete_block, args=(i,))

                p1, p2, p3, p4, p5 = st.columns(5)
                with p1:
                    blk["pos_x_cm"] = st.number_input("Da sx (cm)", 0.0, 16.0, float(blk.get("pos_x_cm", 0.0)), 0.2, key=f"px_{mode_key}_{blk['id']}")
                with p2:
                    blk["margin_top_cm"] = st.number_input("Sopra (cm)", -3.0, 15.0, float(blk.get("margin_top_cm", 0.2)), 0.2, key=f"mt_{mode_key}_{blk['id']}")
                with p3:
                    blk["margin_bottom_cm"] = st.number_input("Sotto (cm)", 0.0, 10.0, float(blk.get("margin_bottom_cm", 0.2)), 0.2, key=f"mb_{mode_key}_{blk['id']}")
                with p4:
                    default_w = float(blk.get("width_cm", 10.0 if blk["type"] in ("logo", "image") else 16.5))
                    blk["width_cm"] = st.number_input("Largh. (cm)", 1.0, 17.0, min(17.0, max(1.0, default_w)), 0.2, key=f"w_{mode_key}_{blk['id']}")
                with p5:
                    blk["height_cm"] = st.number_input("Alt. (cm, 0=auto)", 0.0, 20.0, float(blk.get("height_cm", 0.0)), 0.2, key=f"h_{mode_key}_{blk['id']}")

                if blk["type"] in ("logo", "image"):
                    cur_name = photo_id_to_name.get(blk.get("file_id", ""), "— Nessuna immagine —")
                    sel_p = st.selectbox(
                        "Seleziona immagine da Drive",
                        list(photo_options.keys()),
                        index=list(photo_options.keys()).index(cur_name) if cur_name in photo_options else 0,
                        key=f"imgsel_{mode_key}_{blk['id']}",
                    )
                    blk["file_id"] = photo_options[sel_p]
                    blk["file_name"] = sel_p

                elif blk["type"] in ("heading", "text"):
                    blk["text"] = st.text_area(
                        "Testo (usa **grassetto**, *corsivo*, __sottolineato__ sulle singole parole)",
                        value=blk.get("text", ""),
                        height=100,
                        key=f"txt_{mode_key}_{blk['id']}",
                    )
                    f1, f2, f3, f4 = st.columns(4)
                    with f1:
                        fonts = ["Arial, sans-serif", "Georgia, serif", "Verdana, sans-serif", "Tahoma, sans-serif", "'Trebuchet MS', sans-serif"]
                        cur_ff = blk.get("font_family", fonts[0])
                        blk["font_family"] = st.selectbox("Font", fonts, index=fonts.index(cur_ff) if cur_ff in fonts else 0, key=f"ff_{mode_key}_{blk['id']}")
                    with f2:
                        blk["font_size"] = st.number_input("Dim. (px)", 10, 48, int(blk.get("font_size", 15)), key=f"fs_{mode_key}_{blk['id']}")
                    with f3:
                        blk["color"] = st.color_picker("Colore testo", blk.get("color", "#1E293B"), key=f"col_{mode_key}_{blk['id']}")
                    with f4:
                        blk["bg_color"] = st.color_picker("Sfondo", blk.get("bg_color", "#FFFFFF"), key=f"bg_{mode_key}_{blk['id']}")

                elif blk["type"] == "box":
                    blk["shape"] = st.selectbox("Tipo elemento", ["box", "line"], index=0 if blk.get("shape") == "box" else 1, key=f"sh_{mode_key}_{blk['id']}")
                    if blk["shape"] == "box":
                        blk["text"] = st.text_area("Testo interno (supporta **grassetto**, *corsivo*, __sottolineato__)", value=blk.get("text", ""), height=65, key=f"btxt_{mode_key}_{blk['id']}")
                    bc1, bc2, bc3, bc4 = st.columns(4)
                    with bc1:
                        blk["bg_color"] = st.color_picker("Sfondo", blk.get("bg_color", "#E3EEF8"), key=f"bbg_{mode_key}_{blk['id']}")
                    with bc2:
                        blk["border_color"] = st.color_picker("Bordo/Linea", blk.get("border_color", "#0F4C81"), key=f"bbd_{mode_key}_{blk['id']}")
                    with bc3:
                        blk["text_color"] = st.color_picker("Testo", blk.get("text_color", "#0F2942"), key=f"btc_{mode_key}_{blk['id']}")
                    with bc4:
                        blk["border_width"] = st.number_input("Spessore (px)", 1, 10, int(blk.get("border_width", 2)), key=f"bbw_{mode_key}_{blk['id']}")

                elif blk["type"] == "button":
                    blk["text"] = st.text_input("Testo del tasto", value=blk.get("text", "Clicca qui"), key=f"bt_{mode_key}_{blk['id']}")
                    bt1, bt2 = st.columns(2)
                    with bt1:
                        blk["bg_color"] = st.color_picker("Sfondo tasto", blk.get("bg_color", "#0F4C81"), key=f"btbg_{mode_key}_{blk['id']}")
                    with bt2:
                        blk["text_color"] = st.color_picker("Colore testo", blk.get("text_color", "#FFFFFF"), key=f"btfg_{mode_key}_{blk['id']}")
                    blk["link_type"] = st.radio(
                        "Destinazione del tasto",
                        ["url", "drive_doc"],
                        format_func=lambda x: "Link URL personalizzato" if x == "url" else "Documento da cartella Drive",
                        horizontal=True,
                        key=f"btlt_{mode_key}_{blk['id']}",
                    )
                    if blk["link_type"] == "url":
                        blk["url"] = st.text_input("URL", value=blk.get("url", "https://"), key=f"btu_{mode_key}_{blk['id']}")
                    else:
                        doc_opts = {"— Seleziona documento —": ""} | {f["name"]: f["id"] for f in doc_files}
                        doc_id_to_name = {v: k for k, v in doc_opts.items()}
                        cur_d = doc_id_to_name.get(blk.get("doc_id", ""), "— Seleziona documento —")
                        sel_d = st.selectbox("Documento su Drive", list(doc_opts.keys()), index=list(doc_opts.keys()).index(cur_d) if cur_d in doc_opts else 0, key=f"btd_{mode_key}_{blk['id']}")
                        blk["doc_id"] = doc_opts[sel_d]

        with st.expander("Footer (Logo finale + Informative automatiche)", expanded=False, key=f"exp_ft_{mode_key}"):
            cur_fl = photo_id_to_name.get(st.session_state["footer_logo_id"], "— Nessuna immagine —")
            sel_fl = st.selectbox("Logo finale", list(photo_options.keys()), index=list(photo_options.keys()).index(cur_fl) if cur_fl in photo_options else 0, key=f"sel_fl_{mode_key}")
            st.session_state["footer_logo_id"] = photo_options[sel_fl]
            st.session_state["footer_logo_width_cm"] = st.number_input("Larghezza logo finale (cm)", 1.0, 15.0, float(st.session_state["footer_logo_width_cm"]), 0.5, key=f"fl_w_{mode_key}")
            if informative_text:
                st.success("File Google Doc 'Informative' collegato correttamente.")
            else:
                st.warning("File Google Doc 'Informative' non trovato.")

    sample_ov = next(iter(row_overrides_by_email.values()), None)
    eff_num_photos_preview = int(st.session_state.get(k_num_photos, 1))
    final_html, plain_preview = build_email_html(
        st.session_state["blocks"],
        st.session_state["footer_logo_id"],
        st.session_state["footer_logo_width_cm"],
        informative_text,
        docs_map,
        override_row=sample_ov,
        photo_name_to_id=photo_name_to_id,
        num_photos_ateco=eff_num_photos_preview,
    )
    preview_subject = st.session_state["mail_subject"]
    if sample_ov:
        final_html = inject_row_placeholders(final_html, sample_ov)
        if str(sample_ov.get("AI_Oggetto", "")).strip():
            preview_subject = str(sample_ov.get("AI_Oggetto", "")).strip()

    with prev_col:
        st.markdown("**Anteprima Live della Mail**")
        st.caption(f"Oggetto: {preview_subject}")
        components.html(final_html, height=640, scrolling=True)

    st.markdown("---")

    # --- 3. SALVATAGGIO TEMPLATE, MAIL DI PROVA E PIANIFICAZIONE INVIO ---
    st.markdown("### 3. Salvataggio Template, Mail di Prova e Pianificazione Invio")
    t1, t2 = st.columns(2)
    with t1:
        tpl_title = st.text_input("Nome Template Google Doc da salvare su Drive", value=f"Template_{date.today().isoformat()}", key=f"tpl_t_{mode_key}")
        if st.button("💾 Salva template riutilizzabile su Google Docs", key=f"btn_save_tpl_{mode_key}"):
            state_payload = {
                "subject": st.session_state["mail_subject"],
                "blocks": st.session_state["blocks"],
                "footer_logo_id": st.session_state["footer_logo_id"],
                "footer_logo_width_cm": st.session_state["footer_logo_width_cm"],
            }
            saved = save_template_to_google_doc(tpl_title, state_payload, plain_preview)
            st.success(f"Template salvato su Drive: [{saved['name']}]({saved['webViewLink']})")

    with t2:
        test_email = st.text_input("Indirizzo per Mail di Prova", value=st.session_state.get("user_email", ""), placeholder="tua.mail@confeserfidi.it", key=f"test_em_{mode_key}")
        if st.button("🧪 Invia mail di prova ora", key=f"btn_send_test_{mode_key}"):
            if not test_email.strip():
                st.warning("Inserisci un indirizzo email di prova.")
            else:
                res = call_apps_script(
                    {
                        "action": "send_direct_email",
                        "to": test_email.strip(),
                        "cc": cc_manual.strip(),
                        "subject": "[PROVA] " + preview_subject,
                        "html_body": final_html,
                        "nominativo": "Cliente di Prova",
                        "campaign": "Test",
                    }
                )
                if res.get("ok"):
                    st.success(f"Mail di prova inviata a {test_email}!")
                else:
                    st.error(f"Errore invio prova: {res.get('error')}")

    st.markdown("#### Pianifica Automazione (es. Campagna Alpha, Campagna Beta)")
    p1, p2, p3, p4 = st.columns(4)
    with p1:
        camp_name = st.text_input("Nome Automazione / Campagna", value=default_camp_name, key=f"camp_n_{mode_key}")
    with p2:
        start_d = st.date_input("Data inizio invio", value=date.today(), key=f"start_d_{mode_key}")
    with p3:
        send_t = st.time_input("Ora invio", value=time(9, 0), key=f"send_t_{mode_key}")
    with p4:
        daily_n = st.number_input("Contatti (righe) al giorno", min_value=1, max_value=500, value=10, key=f"daily_n_{mode_key}")

    effective_df = df_final_customized if df_final_customized is not None else contacts_df
    tot_contacts = len(effective_df)
    if tot_contacts > 0:
        days_needed = math.ceil(tot_contacts / max(1, int(daily_n)))
        est_end = start_d + timedelta(days=max(0, days_needed - 1))
        st.info(
            f"📅 **Stima completamento:** con **{tot_contacts}** contatti e **{daily_n}** contatti/giorno, "
            f"l'automazione terminerà il **{est_end.strftime('%d/%m/%Y')}** ({days_needed} giorni)."
        )
    else:
        est_end = start_d

    b_auto, b_single = st.columns(2)
    with b_auto:
        if st.button("🚀 Salva Google Doc e Avvia Automazione su Lista", key=f"btn_start_auto_{mode_key}"):
            if df_final_customized is not None and not df_final_customized.empty:
                with st.spinner("Salvataggio lista personalizzata su Drive, Google Doc e attivazione automazione..."):
                    if mode_key in ("SOCI", "PROSPECT"):
                        call_apps_script(
                            {
                                "action": "save_segment_list",
                                "segment": mode_key,
                                "rows": df_final_customized.to_dict(orient="records"),
                            }
                        )
                    base_title = selected_contact_obj["name"] if selected_contact_obj else f"{camp_name}_Lista"
                    created_sheet = upload_dataframe_as_sheet(
                        df_final_customized,
                        f"{base_title}_{mode_key}_{datetime.now().strftime('%Y%m%d_%H%M')}",
                        FOLDER_CONTATTI,
                    )
                    sheet_contact_id = created_sheet["id"]
                    nome_lista_eff = created_sheet["name"]
                    state_payload = {
                        "subject": st.session_state["mail_subject"],
                        "blocks": st.session_state["blocks"],
                        "footer_logo_id": st.session_state["footer_logo_id"],
                        "footer_logo_width_cm": st.session_state["footer_logo_width_cm"],
                    }
                    saved_doc = save_template_to_google_doc(f"{camp_name}_{date.today().isoformat()}", state_payload, plain_preview)
                    res = call_apps_script(
                        {
                            "action": "upsert_automation",
                            "automation": {
                                "Nome_Campagna": camp_name,
                                "ID_File_Contatti": sheet_contact_id,
                                "Nome_File_Contatti": nome_lista_eff,
                                "ID_Doc_Template": saved_doc["id"],
                                "Oggetto": st.session_state["mail_subject"],
                                "CC": cc_manual.strip(),
                                "Stato": "Attiva",
                                "Data_Inizio": start_d.isoformat(),
                                "Ora_Invio": send_t.strftime("%H:%M"),
                                "Contatti_Giorno": int(daily_n),
                                "Contatti_Inviati": 0,
                                "Totale_Contatti": int(tot_contacts),
                                "Data_Fine_Stimata": est_end.isoformat(),
                                "HTML_Body": final_html,
                                "Link_Doc_Mail": saved_doc["webViewLink"],
                                "Num_Foto_ATECO": eff_num_photos_preview,
                            },
                        }
                    )
                if res.get("ok"):
                    st.success(f"Automazione '{camp_name}' attivata! (ID: {res.get('id_automazione')})")
                else:
                    st.error(f"Errore attivazione: {res.get('error')}")
            elif not selected_contact_obj:
                st.error("Seleziona prima una lista contatti dalla cartella Drive.")
            else:
                with st.spinner("Salvataggio Doc su Drive e registrazione automazione..."):
                    sheet_contact_id = ensure_google_sheet_copy(selected_contact_obj)
                    state_payload = {
                        "subject": st.session_state["mail_subject"],
                        "blocks": st.session_state["blocks"],
                        "footer_logo_id": st.session_state["footer_logo_id"],
                        "footer_logo_width_cm": st.session_state["footer_logo_width_cm"],
                    }
                    saved_doc = save_template_to_google_doc(f"{camp_name}_{date.today().isoformat()}", state_payload, plain_preview)
                    res = call_apps_script(
                        {
                            "action": "upsert_automation",
                            "automation": {
                                "Nome_Campagna": camp_name,
                                "ID_File_Contatti": sheet_contact_id,
                                "Nome_File_Contatti": selected_contact_obj["name"],
                                "ID_Doc_Template": saved_doc["id"],
                                "Oggetto": st.session_state["mail_subject"],
                                "CC": cc_manual.strip(),
                                "Stato": "Attiva",
                                "Data_Inizio": start_d.isoformat(),
                                "Ora_Invio": send_t.strftime("%H:%M"),
                                "Contatti_Giorno": int(daily_n),
                                "Contatti_Inviati": 0,
                                "Totale_Contatti": int(tot_contacts),
                                "Data_Fine_Stimata": est_end.isoformat(),
                                "HTML_Body": final_html,
                                "Link_Doc_Mail": saved_doc["webViewLink"],
                                "Num_Foto_ATECO": eff_num_photos_preview,
                            },
                        }
                    )
                if res.get("ok"):
                    st.success(f"Automazione '{camp_name}' attivata! (ID: {res.get('id_automazione')})")
                else:
                    st.error(f"Errore attivazione: {res.get('error')}")

    with b_single:
        if st.button("📨 Invia subito agli indirizzi manuali in 'A:'", key=f"btn_send_man_{mode_key}"):
            recipients = [e.strip() for e in re.split(r"[;,]+", to_manual) if "@" in e]
            if not recipients:
                st.warning("Inserisci almeno un indirizzo email valido nel campo 'A:'.")
            else:
                ok_count = 0
                for rcpt in recipients:
                    ov_item = row_overrides_by_email.get(rcpt.lower())
                    if ov_item:
                        h_rcpt, _ = build_email_html(
                            st.session_state["blocks"],
                            st.session_state["footer_logo_id"],
                            st.session_state["footer_logo_width_cm"],
                            informative_text,
                            docs_map,
                            override_row=ov_item,
                            photo_name_to_id=photo_name_to_id,
                            num_photos_ateco=eff_num_photos_preview,
                        )
                        h_rcpt = inject_row_placeholders(h_rcpt, ov_item)
                        nom_val = str(ov_item.get("Intestazione", ""))
                        subj_rcpt = str(ov_item.get("AI_Oggetto", "")).strip() or st.session_state["mail_subject"]
                        subj_rcpt = inject_row_placeholders(subj_rcpt, ov_item)
                    else:
                        h_rcpt = final_html
                        nom_val = ""
                        subj_rcpt = st.session_state["mail_subject"]
                    r = call_apps_script(
                        {
                            "action": "send_direct_email",
                            "to": rcpt,
                            "cc": cc_manual.strip(),
                            "subject": subj_rcpt,
                            "html_body": h_rcpt,
                            "nominativo": nom_val,
                            "campaign": camp_name,
                        }
                    )
                    if r.get("ok"):
                        ok_count += 1
                    else:
                        st.error(f"Errore verso {rcpt}: {r.get('error')}")
                if ok_count:
                    st.success(f"Inviate {ok_count} email dirette.")


# ==============================================================================
# NAVIGAZIONE PRINCIPALE (MENU A SINISTRA)
# ==============================================================================
pagina = st.sidebar.radio(
    "Menu autoprov",
    [
        "1. Composizione & Automazione",
        "Mail Soci",
        "Mail Prospect",
        "2. Lista Automazioni",
        "3. Gestione Trigger & Disiscritti",
    ],
)

if st.sidebar.button("Aggiorna elenchi Drive"):
    list_drive_files.clear()
    read_google_doc_text.clear()
    st.rerun()

contact_files = list_drive_files(
    FOLDER_CONTATTI,
    "mimeType='application/vnd.google-apps.spreadsheet' or mimeType='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'",
)
photo_files = list_drive_files(FOLDER_FOTO, "mimeType contains 'image/'")
ateco_photo_files = list_drive_files(get_foto_ateco_folder_id(), "mimeType contains 'image/'")
doc_files = list_drive_files(FOLDER_DOCUMENTI)
saved_templates = list_drive_files(FOLDER_TESTI_MAIL, "mimeType='application/vnd.google-apps.document'")
informative_text = read_google_doc_text(get_informative_doc_id())
docs_map = {f["id"]: f for f in doc_files}

# ==============================================================================
# PAGINA 1 / MAIL SOCI / MAIL PROSPECT
# ==============================================================================
if pagina in ("1. Composizione & Automazione", "Mail Soci", "Mail Prospect"):
    mode_map = {
        "1. Composizione & Automazione": "COMPOSIZIONE",
        "Mail Soci": "SOCI",
        "Mail Prospect": "PROSPECT",
    }
    render_composer_and_automation_page(
        mode_key=mode_map[pagina],
        contact_files=contact_files,
        photo_files=photo_files,
        ateco_photo_files=ateco_photo_files,
        doc_files=doc_files,
        saved_templates=saved_templates,
        informative_text=informative_text,
        docs_map=docs_map,
    )

# ==============================================================================
# PAGINA 2: LISTA AUTOMAZIONI
# ==============================================================================
elif pagina == "2. Lista Automazioni":
    st.subheader("Lista Automazioni e Dettaglio Invii")
    auto_df = read_master_sheet_tab("Automazioni")
    log_df = read_master_sheet_tab("Log_Invii")

    if auto_df.empty:
        st.info("Nessuna automazione registrata al momento nel Foglio Master.")
    else:
        for idx_row, row in auto_df.iterrows():
            id_auto = str(row.get("ID_Automazione", ""))
            nome_c = str(row.get("Nome_Campagna", "Senza nome"))
            stato = str(row.get("Stato", ""))
            ora = str(row.get("Ora_Invio", ""))
            qta = str(row.get("Contatti_Giorno", ""))
            fine = str(row.get("Data_Fine_Stimata", ""))
            inviati = str(row.get("Contatti_Inviati", "0"))
            tot = str(row.get("Totale_Contatti", "0"))
            link_doc = str(row.get("Link_Doc_Mail", ""))

            with st.expander(f"📌 {nome_c} — Stato: {stato} | {inviati}/{tot} contatti | {qta}/giorno alle {ora} | Fine stimata: {fine}"):
                c1, c2, c3, c4 = st.columns(4)
                with c1:
                    if stato == "Attiva":
                        if st.button("⏸️ Metti in pausa", key=f"pause_{id_auto}"):
                            st.json(call_apps_script({"action": "update_status", "id_automazione": id_auto, "stato": "In pausa"}))
                            st.rerun()
                    else:
                        if st.button("▶️ Riprendi", key=f"resume_{id_auto}"):
                            st.json(call_apps_script({"action": "update_status", "id_automazione": id_auto, "stato": "Attiva"}))
                            st.rerun()
                with c2:
                    if st.button("⚡ Esegui invio ora", key=f"run_{id_auto}"):
                        res = call_apps_script({"action": "run_now", "id_automazione": id_auto})
                        st.success(f"Esecuzione completata: {res}")
                with c3:
                    if link_doc:
                        st.markdown(f"[📄 Apri Google Doc Mail]({link_doc})")
                with c4:
                    st.caption(f"Lista: {row.get('Nome_File_Contatti', '')}")

                with st.form(f"edit_form_{id_auto}"):
                    ec1, ec2, ec3 = st.columns(3)
                    with ec1:
                        new_qta = st.number_input("Contatti/giorno", 1, 500, int(float(qta or 10)))
                    with ec2:
                        new_ora = st.text_input("Ora invio (HH:MM)", value=ora[:5] if ora else "09:00")
                    with ec3:
                        new_cc = st.text_input("CC", value=str(row.get("CC", "")))
                    if st.form_submit_button("Salva modifiche automazione"):
                        updated = row.to_dict()
                        updated["Contatti_Giorno"] = int(new_qta)
                        updated["Ora_Invio"] = new_ora
                        updated["CC"] = new_cc
                        res = call_apps_script({"action": "upsert_automation", "automation": updated})
                        if res.get("ok"):
                            st.success("Automazione aggiornata!")
                            st.rerun()
                        else:
                            st.error(res.get("error"))

                if not log_df.empty and "ID_Automazione" in log_df.columns:
                    sub_log = log_df[log_df["ID_Automazione"].astype(str) == id_auto]
                    if sub_log.empty:
                        st.caption("Nessuna email ancora inviata per questa automazione.")
                    else:
                        st.dataframe(sub_log, use_container_width=True)
                        st.markdown("**Reinvia mail a un singolo contatto:**")
                        r1, r2 = st.columns([2, 1])
                        with r1:
                            email_choices = sub_log["Email"].dropna().astype(str).unique().tolist()
                            sel_resend = st.selectbox("Seleziona email", email_choices, key=f"rsel_{id_auto}")
                        with r2:
                            if st.button("🔁 Reinvia mail", key=f"rbtn_{id_auto}"):
                                match_r = sub_log[sub_log["Email"].astype(str) == sel_resend].iloc[0]
                                res = call_apps_script(
                                    {
                                        "action": "resend_contact",
                                        "id_automazione": id_auto,
                                        "email": sel_resend,
                                        "nominativo": str(match_r.get("Nominativo", "")),
                                        "riga_origine": str(match_r.get("Riga_Origine", "")),
                                    }
                                )
                                if res.get("ok"):
                                    st.success(f"Reinvio eseguito verso {sel_resend}!")
                                else:
                                    st.error(f"Errore reinvio: {res.get('error')}")


# ==============================================================================
# PAGINA 3: GESTIONE TRIGGER & DISISCRITTI
# ==============================================================================
else:
    st.subheader("Gestione Trigger e Lista Disiscritti")

    st.markdown("#### 1. Elimina automazioni / programmazioni")
    auto_df = read_master_sheet_tab("Automazioni")
    if auto_df.empty:
        st.info("Nessuna automazione presente.")
    else:
        for _, row in auto_df.iterrows():
            id_auto = str(row.get("ID_Automazione", ""))
            col_a, col_b = st.columns([3, 1])
            with col_a:
                st.write(f"**{row.get('Nome_Campagna')}** (`{id_auto}`) — Stato: `{row.get('Stato')}` — Ore `{row.get('Ora_Invio')}` ({row.get('Contatti_Giorno')}/giorno)")
            with col_b:
                if st.button("🗑️ Elimina automazione", key=f"del_auto_{id_auto}"):
                    res = call_apps_script({"action": "delete_automation", "id_automazione": id_auto})
                    if res.get("ok"):
                        st.success("Automazione eliminata.")
                        st.rerun()
                    else:
                        st.error(res.get("error"))

    st.markdown("---")
    st.markdown("#### 2. Trigger temporizzato centrale (Google Apps Script)")
    minuti = st.number_input("Frequenza controllo automatico (minuti)", min_value=5, max_value=60, value=15, step=5)
    tc1, tc2 = st.columns(2)
    with tc1:
        if st.button("⏱️ Attiva / Aggiorna trigger centrale"):
            st.json(call_apps_script({"action": "reset_trigger", "every_minutes": int(minuti)}))
    with tc2:
        if st.button("🛑 Elimina tutti i trigger di Apps Script"):
            st.json(call_apps_script({"action": "remove_all_triggers"}))

    st.markdown("---")
    st.markdown("#### 3. Lista Disiscritti (Blacklist globale)")
    unsub_df = read_master_sheet_tab("Disiscritti")
    if unsub_df.empty:
        st.info("Nessun indirizzo disiscritto al momento.")
    else:
        st.dataframe(unsub_df, use_container_width=True)
```[cite: 1, 2, 3]

---

### `Codice.gs` completo

```javascript
const CONFIG_DEFAULTS = {
  MASTER_SPREADSHEET_ID: SpreadsheetApp.getActiveSpreadsheet().getId(),
  FOLDER_FOTO_ID: "1KoUiFpRjhNPwAWpP9n4VR_VhVk9ASzKz",
  FOLDER_FOTO_ATECO_ID: "INSERISCI_ID_05_FOTO_ATECO",
  SENDER_EMAIL: "contatti@confeserfidi.it",
  SENDER_NAME: "Confeserfidi",
  DEFAULT_DAILY_LIMIT: 10,
  TRIGGER_EVERY_MINUTES: 15
};

const SHEETS = {
  AUTOMAZIONI: "Automazioni",
  LOG_INVII: "Log_Invii",
  DISISCRITTI: "Disiscritti",
  CONFIGURAZIONE: "Configurazione",
  SOCI: "SOCI",
  PROSPECT: "PROSPECT"
};

const CONTACT_HEADERS = [
  "Intestazione",
  "Email",
  "Codice_ATECO",
  "Personalizza",
  "Num_Foto_ATECO",
  "Foto_ATECO_File",
  "Foto_ATECO_File_2",
  "Foto_Match",
  "Stato_AI",
  "Zone_AI",
  "Istruzioni_Ollama",
  "AI_Oggetto",
  "AI_Testo_Completo",
  "AI_Intro",
  "AI_Corpo",
  "AI_Box_1",
  "AI_Box_2",
  "Note"
];

function setupAutoprovMaster() {
  const ss = getMasterSpreadsheet();
  ensureSheetWithHeaders_(ss, SHEETS.AUTOMAZIONI, [
    "ID_Automazione",
    "Nome_Campagna",
    "ID_File_Contatti",
    "Nome_File_Contatti",
    "ID_Doc_Template",
    "Oggetto",
    "CC",
    "Stato",
    "Data_Inizio",
    "Ora_Invio",
    "Contatti_Giorno",
    "Contatti_Inviati",
    "Totale_Contatti",
    "Data_Fine_Stimata",
    "Ultimo_Invio",
    "HTML_Body",
    "Link_Doc_Mail",
    "Num_Foto_ATECO"
  ]);

  ensureSheetWithHeaders_(ss, SHEETS.LOG_INVII, [
    "ID_Automazione",
    "Nome_Campagna",
    "Riga_Origine",
    "Nominativo",
    "Email",
    "Stato",
    "Data_Ora_Invio",
    "Dettaglio_Errore",
    "Link_Doc_Mail"
  ]);

  ensureSheetWithHeaders_(ss, SHEETS.DISISCRITTI, [
    "Email",
    "Data_Ora_Disiscrizione",
    "Campagna_Origine",
    "Note"
  ]);

  ensureSheetWithHeaders_(ss, SHEETS.CONFIGURAZIONE, [
    "Chiave",
    "Valore"
  ]);

  ensureSheetWithHeaders_(ss, SHEETS.SOCI, CONTACT_HEADERS);
  ensureSheetWithHeaders_(ss, SHEETS.PROSPECT, CONTACT_HEADERS);

  installCentralTrigger(CONFIG_DEFAULTS.TRIGGER_EVERY_MINUTES);
  return { ok: true, message: "Foglio Master e trigger centrale inizializzati." };
}

function installCentralTrigger(everyMinutes) {
  const mins = Number(everyMinutes) || CONFIG_DEFAULTS.TRIGGER_EVERY_MINUTES;
  const triggers = ScriptApp.getProjectTriggers();
  triggers.forEach(function(t) {
    if (t.getHandlerFunction() === "runScheduledAutomations") {
      ScriptApp.deleteTrigger(t);
    }
  });

  ScriptApp.newTrigger("runScheduledAutomations")
    .timeBased()
    .everyMinutes(mins)
    .create();

  return { ok: true, everyMinutes: mins };
}

function clearAllProjectTriggers() {
  const triggers = ScriptApp.getProjectTriggers();
  triggers.forEach(function(t) {
    ScriptApp.deleteTrigger(t);
  });
  return { ok: true, removed: triggers.length };
}

function doGet(e) {
  const params = (e && e.parameter) || {};
  if (params.action === "unsubscribe") {
    const email = decodeURIComponent(params.email || "").trim().toLowerCase();
    const campaign = decodeURIComponent(params.campaign || "Generica").trim();
    const message = registerUnsubscribe_(email, campaign);
    return HtmlService.createHtmlOutput(buildUnsubscribePage_(email, message))
      .setTitle("Gestione Disiscrizione - autoprov");
  }

  return ContentService.createTextOutput(JSON.stringify({
    ok: true,
    service: "autoprov-engine",
    triggersCount: ScriptApp.getProjectTriggers().length
  })).setMimeType(ContentService.MimeType.JSON);
}

function doPost(e) {
  try {
    const raw = (e && e.postData && e.postData.contents) || "{}";
    const payload = JSON.parse(raw);
    const action = payload.action;

    let result;
    switch (action) {
      case "setup":
        result = setupAutoprovMaster();
        break;
      case "save_template_doc":
        result = saveTemplateDoc_(payload);
        break;
      case "upsert_automation":
        result = upsertAutomation_(payload.automation || {});
        break;
      case "save_segment_list":
        result = saveSegmentList_(payload.segment || "SOCI", payload.rows || []);
        break;
      case "update_status":
        result = updateAutomationStatus_(payload.id_automazione, payload.stato);
        break;
      case "delete_automation":
        result = deleteAutomation_(payload.id_automazione);
        break;
      case "resend_contact":
        result = resendSingleContact_(
          payload.id_automazione,
          payload.email,
          payload.nominativo,
          payload.riga_origine
        );
        break;
      case "send_direct_email":
        result = sendPersonalizedMail_({
          to: payload.to,
          cc: payload.cc || "",
          subjectTemplate: payload.subject || "",
          htmlTemplate: payload.html_body || "",
          docId: payload.doc_id || "",
          nominativo: payload.nominativo || "",
          campaignName: payload.campaign || "Invio Diretto",
          webAppUrl: ScriptApp.getService().getUrl(),
          customFields: payload.custom_fields || {}
        });
        break;
      case "run_now":
        result = runScheduledAutomations(payload.id_automazione || null);
        break;
      case "reset_trigger":
        result = installCentralTrigger(payload.every_minutes || CONFIG_DEFAULTS.TRIGGER_EVERY_MINUTES);
        break;
      case "remove_all_triggers":
        result = clearAllProjectTriggers();
        break;
      default:
        result = { ok: false, error: "Azione non riconosciuta: " + action };
    }

    return ContentService.createTextOutput(JSON.stringify(result))
      .setMimeType(ContentService.MimeType.JSON);
  } catch (err) {
    return ContentService.createTextOutput(JSON.stringify({
      ok: false,
      error: err.message || String(err)
    })).setMimeType(ContentService.MimeType.JSON);
  }
}

function saveSegmentList_(segment, rows) {
  const segName = String(segment || "").toUpperCase() === "PROSPECT" ? SHEETS.PROSPECT : SHEETS.SOCI;
  const ss = getMasterSpreadsheet();
  const sheet = ensureSheetWithHeaders_(ss, segName, CONTACT_HEADERS);
  const headers = sheet.getRange(1, 1, 1, sheet.getLastColumn()).getDisplayValues()[0];

  if (sheet.getLastRow() > 1) {
    sheet.getRange(2, 1, sheet.getLastRow() - 1, sheet.getLastColumn()).clearContent();
  }

  const list = Array.isArray(rows) ? rows : [];
  if (list.length > 0) {
    const matrix = list.map(function(item) {
      return headers.map(function(h) {
        const val = item[h];
        if (val === true) return "TRUE";
        if (val === false) return "FALSE";
        return val !== undefined && val !== null ? String(val) : "";
      });
    });

    const atecoColIdx = headers.indexOf("Codice_ATECO");
    if (atecoColIdx !== -1) {
      sheet.getRange(2, atecoColIdx + 1, matrix.length, 1).setNumberFormat("@");
    }
    sheet.getRange(2, 1, matrix.length, headers.length).setValues(matrix);
  }

  return { ok: true, sheet: segName, saved: list.length };
}

function saveTemplateDoc_(payload) {
  const folderId = String(payload.folder_id || "1x-gg1DotyebWezW1Ij4Gor-YWydSnGUx").trim();
  const safeTitle = String(payload.title || "").trim() ||
    ("Template_" + Utilities.formatDate(new Date(), Session.getScriptTimeZone(), "yyyyMMdd_HHmm"));
  const plainText = String(payload.plain_preview || "");
  const stateJson = JSON.stringify(payload.state_payload || {});

  const doc = DocumentApp.create(safeTitle);
  if (plainText.trim()) {
    doc.getBody().setText(plainText);
  }
  doc.saveAndClose();

  const file = DriveApp.getFileById(doc.getId());
  file.setDescription(stateJson);

  const targetFolder = DriveApp.getFolderById(folderId);
  file.moveTo(targetFolder);

  return {
    ok: true,
    id: file.getId(),
    name: file.getName(),
    webViewLink: file.getUrl()
  };
}

function readDocFallbackHtml_(docId) {
  const cleanId = String(docId || "").trim();
  if (!cleanId) return "";
  try {
    const doc = DocumentApp.openById(cleanId);
    const text = String(doc.getBody().getText() || "").trim();
    if (!text) return "";
    const escaped = text
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/\n/g, "<br>");
    return '<div style="max-width:680px;margin:0 auto;background:#ffffff;border:1px solid #d6e4f0;border-radius:10px;padding:24px;font-family:Arial,sans-serif;color:#1e293b;line-height:1.5;">' + escaped + "</div>";
  } catch (err) {
    return "";
  }
}

function runScheduledAutomations(targetAutomationId) {
  const ss = getMasterSpreadsheet();
  const autoSheet = ss.getSheetByName(SHEETS.AUTOMAZIONI);
  if (!autoSheet) return { ok: false, error: "Scheda Automazioni mancante." };

  const data = autoSheet.getDataRange().getValues();
  if (data.length <= 1) return { ok: true, processed: 0 };

  const headers = data[0];
  const idx = mapHeaders_(headers);
  const unsubscribedSet = getUnsubscribedSet_(ss);
  const now = new Date();
  const webAppUrl = ScriptApp.getService().getUrl();
  let totalSentInRun = 0;

  for (let r = 1; r < data.length; r++) {
    const row = data[r];
    const idAuto = String(row[idx.ID_Automazione] || "").trim();
    if (!idAuto) continue;
    if (targetAutomationId && idAuto !== targetAutomationId) continue;

    const status = String(row[idx.Stato] || "").trim();
    if (status !== "Attiva") continue;

    if (!isDueNow_(now, row[idx.Data_Inizio], row[idx.Ora_Invio])) continue;

    const dailyLimit = Math.max(1, Number(row[idx.Contatti_Giorno] || CONFIG_DEFAULTS.DEFAULT_DAILY_LIMIT));
    const alreadySentToday = countSentToday_(ss, idAuto, now);
    const remainingQuota = dailyLimit - alreadySentToday;
    if (remainingQuota <= 0) continue;

    const contactsFileId = String(row[idx.ID_File_Contatti] || "").trim();
    const contacts = readContactsFromSpreadsheet_(contactsFileId);
    const sentEmailsSet = getSentEmailsSet_(ss, idAuto);
    const autoNumPhotos = idx.Num_Foto_ATECO !== undefined ? Number(row[idx.Num_Foto_ATECO] || 1) : 1;

    let processedRowsToday = 0;
    let totalSentOverall = Number(row[idx.Contatti_Inviati] || 0);

    for (let c = 0; c < contacts.length; c++) {
      if (processedRowsToday >= remainingQuota) break;

      const contact = contacts[c];
      const alreadyDone = contact.emails.length > 0 && contact.emails.every(function(em) {
        return sentEmailsSet.indexOf(em.toLowerCase()) !== -1;
      });
      if (alreadyDone) continue;

      for (let m = 0; m < contact.emails.length; m++) {
        const emailAddr = contact.emails[m].trim();
        if (!emailAddr) continue;

        const lowerEmail = emailAddr.toLowerCase();
        if (unsubscribedSet.indexOf(lowerEmail) !== -1) {
          appendLog_(ss, {
            idAutomazione: idAuto,
            nomeCampagna: row[idx.Nome_Campagna],
            rigaOrigine: contact.rowNumber,
            nominativo: contact.nominativo,
            email: emailAddr,
            stato: "Saltata (Disiscritto)",
            errore: "Indirizzo presente nella lista Disiscritti",
            linkDoc: row[idx.Link_Doc_Mail] || ""
          });
          continue;
        }

        const cf = Object.assign({}, contact.customFields || {}, {
          Num_Foto_ATECO: contact.customFields && contact.customFields.Num_Foto_ATECO !== ""
            ? contact.customFields.Num_Foto_ATECO
            : autoNumPhotos
        });

        const sendResult = sendPersonalizedMail_({
          to: emailAddr,
          cc: row[idx.CC] || "",
          subjectTemplate: row[idx.Oggetto] || "",
          htmlTemplate: row[idx.HTML_Body] || "",
          docId: row[idx.ID_Doc_Template] || "",
          nominativo: contact.nominativo,
          campaignName: row[idx.Nome_Campagna] || "",
          webAppUrl: webAppUrl,
          customFields: cf
        });

        appendLog_(ss, {
          idAutomazione: idAuto,
          nomeCampagna: row[idx.Nome_Campagna],
          rigaOrigine: contact.rowNumber,
          nominativo: contact.nominativo,
          email: emailAddr,
          stato: sendResult.ok ? "Inviata" : "Fallita",
          errore: sendResult.ok ? "" : sendResult.error,
          linkDoc: row[idx.Link_Doc_Mail] || ""
        });

        if (sendResult.ok) {
          sentEmailsSet.push(lowerEmail);
          totalSentInRun++;
        }
      }

      processedRowsToday++;
      totalSentOverall++;
    }

    const totalContacts = Number(row[idx.Totale_Contatti] || contacts.length);
    const newStatus = totalSentOverall >= totalContacts ? "Completata" : "Attiva";
    const endEstimate = estimateEndDate_(now, Math.max(0, totalContacts - totalSentOverall), dailyLimit, row[idx.Ora_Invio]);

    autoSheet.getRange(r + 1, idx.Contatti_Inviati + 1).setValue(totalSentOverall);
    autoSheet.getRange(r + 1, idx.Stato + 1).setValue(newStatus);
    autoSheet.getRange(r + 1, idx.Ultimo_Invio + 1).setValue(now);
    autoSheet.getRange(r + 1, idx.Data_Fine_Stimata + 1).setValue(endEstimate);
  }

  return { ok: true, sentCount: totalSentInRun };
}

function resendSingleContact_(idAutomazione, email, nominativo, rigaOrigine) {
  const ss = getMasterSpreadsheet();
  const autoSheet = ss.getSheetByName(SHEETS.AUTOMAZIONI);
  const data = autoSheet.getDataRange().getValues();
  const idx = mapHeaders_(data[0]);
  const webAppUrl = ScriptApp.getService().getUrl();

  for (let r = 1; r < data.length; r++) {
    if (String(data[r][idx.ID_Automazione]).trim() === String(idAutomazione).trim()) {
      const row = data[r];
      const sendResult = sendPersonalizedMail_({
        to: email,
        cc: row[idx.CC] || "",
        subjectTemplate: row[idx.Oggetto] || "",
        htmlTemplate: row[idx.HTML_Body] || "",
        docId: row[idx.ID_Doc_Template] || "",
        nominativo: nominativo || "",
        campaignName: row[idx.Nome_Campagna] || "",
        webAppUrl: webAppUrl
      });

      appendLog_(ss, {
        idAutomazione: idAutomazione,
        nomeCampagna: row[idx.Nome_Campagna],
        rigaOrigine: rigaOrigine || "",
        nominativo: nominativo || "",
        email: email,
        stato: sendResult.ok ? "Inviata (Reinvio)" : "Fallita",
        errore: sendResult.ok ? "" : sendResult.error,
        linkDoc: row[idx.Link_Doc_Mail] || ""
      });

      return { ok: sendResult.ok, error: sendResult.error || "" };
    }
  }

  return { ok: false, error: "Automazione non trovata." };
}

function getAtecoFolder_() {
  const id = String(CONFIG_DEFAULTS.FOLDER_FOTO_ATECO_ID || "").trim();
  if (id && id.indexOf("INSERISCI_ID_") !== 0) {
    return DriveApp.getFolderById(id);
  }
  return DriveApp.getFolderById(CONFIG_DEFAULTS.FOLDER_FOTO_ID);
}

function resolveAtecoPhotoBlobs_(customFields) {
  const cf = customFields || {};
  const numPhotos = Number(cf.Num_Foto_ATECO !== undefined ? cf.Num_Foto_ATECO : 1);
  if (numPhotos <= 0) return { blobs: [], names: [] };

  const folder = getAtecoFolder_();
  const files = folder.getFiles();
  const mapByStem = {};

  while (files.hasNext()) {
    const f = files.next();
    const fname = String(f.getName() || "").trim();
    const dotIdx = fname.lastIndexOf(".");
    const stem = (dotIdx > 0 ? fname.slice(0, dotIdx) : fname).toLowerCase();
    mapByStem[stem] = f;
  }

  const atecoDigits = String(cf.Codice_ATECO || "").replace(/\D/g, "");
  const div2 = atecoDigits.length >= 2 ? atecoDigits.slice(0, 2) : "";

  const chosenFiles = [];
  const chosenNames = [];

  if (numPhotos >= 1) {
    const f1 = (cf.Foto_ATECO_File && findFileByExactName_(folder, cf.Foto_ATECO_File)) ||
      (div2 && mapByStem[div2]) ||
      mapByStem["generica"] || null;
    if (f1) {
      chosenFiles.push(f1.getBlob().setName("ateco_1"));
      chosenNames.push(f1.getName());
    }
  }

  if (numPhotos >= 2) {
    const f2 = (cf.Foto_ATECO_File_2 && findFileByExactName_(folder, cf.Foto_ATECO_File_2)) ||
      (div2 && mapByStem[div2 + ".1"]) || null;
    if (f2) {
      chosenFiles.push(f2.getBlob().setName("ateco_2"));
      chosenNames.push(f2.getName());
    }
  }

  return { blobs: chosenFiles, names: chosenNames };
}

function findFileByExactName_(folder, name) {
  const it = folder.getFilesByName(String(name).trim());
  return it.hasNext() ? it.next() : null;
}

function sendPersonalizedMail_(opts) {
  try {
    const recipient = String(opts.to || "").trim();
    if (!recipient || recipient.indexOf("@") === -1) {
      return { ok: false, error: "Indirizzo destinatario non valido." };
    }

    const cf = opts.customFields || {};
    const safeName = String(opts.nominativo || "").trim();
    const subjectSource = String(cf.AI_Oggetto || "").trim() || String(opts.subjectTemplate || "");
    const subject = applyPlaceholders_(subjectSource, safeName, cf);
    const baseUrl = String(ScriptApp.getService().getUrl() || opts.webAppUrl || "").trim();
    const unsubUrl = baseUrl
      ? (baseUrl + "?action=unsubscribe&email=" + encodeURIComponent(recipient) + "&campaign=" + encodeURIComponent(opts.campaignName))
      : "#";

    let rawHtml = String(opts.htmlTemplate || "").trim();
    if (!rawHtml && opts.docId) {
      rawHtml = readDocFallbackHtml_(opts.docId);
    }

    let html = applyPlaceholders_(rawHtml, safeName, cf);

    if (html.indexOf("{{UNSUBSCRIBE_URL}}") !== -1) {
      html = html.split("{{UNSUBSCRIBE_URL}}").join(unsubUrl);
    } else {
      html += '<div style="margin-top:24px;padding-top:12px;border-top:1px solid #d6e4f0;font-size:12px;color:#5b738b;text-align:center;">Se non desideri più ricevere queste comunicazioni, <a href="' + unsubUrl + '" style="color:#0f4c81;">clicca qui per disiscriverti</a>.</div>';
    }

    const mailOptions = {
      to: recipient,
      subject: subject,
      htmlBody: html,
      name: CONFIG_DEFAULTS.SENDER_NAME,
      replyTo: CONFIG_DEFAULTS.SENDER_EMAIL
    };

    if (opts.cc && String(opts.cc).trim()) {
      mailOptions.cc = String(opts.cc).trim();
    }

    const photoPack = resolveAtecoPhotoBlobs_(cf);
    if (photoPack.blobs.length > 0) {
      const inlineImages = {};
      photoPack.blobs.forEach(function(blob, i) {
        inlineImages["ateco_photo_" + (i + 1)] = blob;
      });
      mailOptions.inlineImages = inlineImages;
    }

    MailApp.sendEmail(mailOptions);
    return { ok: true };
  } catch (err) {
    return { ok: false, error: err.message || String(err) };
  }
}

function formatTextForHtml_(val) {
  const s = String(val || "").trim();
  if (!s) return "";
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/\r?\n/g, "<br>");
}

function applyPlaceholders_(text, nominativo, customFields) {
  const cf = customFields || {};
  let out = String(text || "")
    .replace(/\[intestazione nome lista\]/gi, nominativo)
    .replace(/\{\{nominativo\}\}/gi, nominativo)
    .replace(/\{\{codice_ateco\}\}/gi, String(cf.Codice_ATECO || ""));

  const replacements = {
    "{{AI_OGGETTO}}": formatTextForHtml_(cf.AI_Oggetto),
    "{{AI_TESTO_COMPLETO}}": formatTextForHtml_(cf.AI_Testo_Completo),
    "{{AI_INTRO}}": formatTextForHtml_(cf.AI_Intro),
    "{{AI_CORPO}}": formatTextForHtml_(cf.AI_Corpo),
    "{{AI_BOX_1}}": formatTextForHtml_(cf.AI_Box_1),
    "{{AI_BOX_2}}": formatTextForHtml_(cf.AI_Box_2)
  };

  Object.keys(replacements).forEach(function(token) {
    if (out.indexOf(token) !== -1) {
      out = out.split(token).join(replacements[token]);
    }
  });

  return out;
}

function readContactsFromSpreadsheet_(spreadsheetId) {
  const sheet = SpreadsheetApp.openById(spreadsheetId).getSheets()[0];
  const values = sheet.getDataRange().getDisplayValues();
  if (values.length <= 1) return [];

  const rawHeaders = values[0].map(function(h) { return String(h || "").trim(); });
  const headersLower = rawHeaders.map(function(h) { return h.toLowerCase(); });

  const nameCol = headersLower.findIndex(function(h) {
    return ["intestazione", "nominativo", "nome", "azienda", "ragione sociale"].indexOf(h) !== -1;
  });
  const emailCols = headersLower
    .map(function(h, i) {
      return (h.indexOf("mail") !== -1 || h.indexOf("pec") !== -1) ? i : -1;
    })
    .filter(function(i) {
      return i !== -1;
    });

  const contacts = [];
  for (let r = 1; r < values.length; r++) {
    const row = values[r];
    const nominativo = nameCol >= 0 ? String(row[nameCol] || "").trim() : String(row[0] || "").trim();
    const rawEmails = [];

    if (emailCols.length > 0) {
      emailCols.forEach(function(cIdx) {
        if (row[cIdx]) rawEmails.push(String(row[cIdx]));
      });
    } else {
      row.forEach(function(cell) {
        const s = String(cell || "");
        if (s.indexOf("@") !== -1) rawEmails.push(s);
      });
    }

    const emails = rawEmails
      .join(";")
      .split(/[;,\n]+/)
      .map(function(e) { return e.trim(); })
      .filter(function(e) { return e.indexOf("@") !== -1; });

    const uniqueEmails = [];
    emails.forEach(function(em) {
      if (uniqueEmails.indexOf(em) === -1) uniqueEmails.push(em);
    });

    const rowMap = {};
    rawHeaders.forEach(function(h, i) {
      if (h) rowMap[h] = String(row[i] || "").trim();
    });

    if (nominativo || uniqueEmails.length > 0) {
      contacts.push({
        rowNumber: r + 1,
        nominativo: nominativo,
        emails: uniqueEmails,
        customFields: {
          Codice_ATECO: rowMap.Codice_ATECO || "",
          Num_Foto_ATECO: rowMap.Num_Foto_ATECO || "",
          Foto_ATECO_File: rowMap.Foto_ATECO_File || "",
          Foto_ATECO_File_2: rowMap.Foto_ATECO_File_2 || "",
          AI_Oggetto: rowMap.AI_Oggetto || "",
          AI_Testo_Completo: rowMap.AI_Testo_Completo || "",
          AI_Intro: rowMap.AI_Intro || "",
          AI_Corpo: rowMap.AI_Corpo || "",
          AI_Box_1: rowMap.AI_Box_1 || "",
          AI_Box_2: rowMap.AI_Box_2 || ""
        }
      });
    }
  }
  return contacts;
}

function upsertAutomation_(auto) {
  const ss = getMasterSpreadsheet();
  const sheet = ss.getSheetByName(SHEETS.AUTOMAZIONI);
  const data = sheet.getDataRange().getValues();
  const idx = mapHeaders_(data[0]);

  const id = String(auto.ID_Automazione || ("AUTO_" + Utilities.getUuid().slice(0, 8))).trim();
  const rowValues = [
    id,
    auto.Nome_Campagna || "",
    auto.ID_File_Contatti || "",
    auto.Nome_File_Contatti || "",
    auto.ID_Doc_Template || "",
    auto.Oggetto || "",
    auto.CC || "",
    auto.Stato || "Attiva",
    auto.Data_Inizio || "",
    auto.Ora_Invio || "09:00",
    Number(auto.Contatti_Giorno || CONFIG_DEFAULTS.DEFAULT_DAILY_LIMIT),
    Number(auto.Contatti_Inviati || 0),
    Number(auto.Totale_Contatti || 0),
    auto.Data_Fine_Stimata || "",
    auto.Ultimo_Invio || "",
    auto.HTML_Body || "",
    auto.Link_Doc_Mail || "",
    Number(auto.Num_Foto_ATECO !== undefined ? auto.Num_Foto_ATECO : 1)
  ];

  for (let r = 1; r < data.length; r++) {
    if (String(data[r][idx.ID_Automazione]).trim() === id) {
      sheet.getRange(r + 1, 1, 1, rowValues.length).setValues([rowValues]);
      return { ok: true, id_automazione: id, updated: true };
    }
  }

  sheet.appendRow(rowValues);
  return { ok: true, id_automazione: id, created: true };
}

function updateAutomationStatus_(idAutomazione, newStatus) {
  const ss = getMasterSpreadsheet();
  const sheet = ss.getSheetByName(SHEETS.AUTOMAZIONI);
  const data = sheet.getDataRange().getValues();
  const idx = mapHeaders_(data[0]);

  for (let r = 1; r < data.length; r++) {
    if (String(data[r][idx.ID_Automazione]).trim() === String(idAutomazione).trim()) {
      sheet.getRange(r + 1, idx.Stato + 1).setValue(newStatus);
      return { ok: true };
    }
  }
  return { ok: false, error: "Automazione non trovata." };
}

function deleteAutomation_(idAutomazione) {
  const ss = getMasterSpreadsheet();
  const sheet = ss.getSheetByName(SHEETS.AUTOMAZIONI);
  const data = sheet.getDataRange().getValues();
  const idx = mapHeaders_(data[0]);

  for (let r = data.length - 1; r >= 1; r--) {
    if (String(data[r][idx.ID_Automazione]).trim() === String(idAutomazione).trim()) {
      sheet.deleteRow(r + 1);
      return { ok: true };
    }
  }
  return { ok: false, error: "Automazione non trovata." };
}

function registerUnsubscribe_(email, campaign) {
  if (!email || email.indexOf("@") === -1) return "Indirizzo email non valido.";
  const ss = getMasterSpreadsheet();
  const set = getUnsubscribedSet_(ss);
  if (set.indexOf(email) !== -1) return "Questo indirizzo risulta già disiscritto.";

  const sheet = ss.getSheetByName(SHEETS.DISISCRITTI);
  sheet.appendRow([email, new Date(), campaign, "Disiscrizione tramite link in email"]);
  return "La tua disiscrizione è stata registrata correttamente.";
}

function buildUnsubscribePage_(email, message) {
  const emailBox = email
    ? '<p style="color:#475569;font-size:13px;"><strong>Indirizzo:</strong> ' + email + "</p>"
    : "";
  return (
    '<!DOCTYPE html><html><body style="font-family:Arial,sans-serif;background:#f4f8fb;padding:40px;text-align:center;">' +
    '<div style="max-width:480px;margin:auto;background:#ffffff;border-radius:10px;padding:32px;border:1px solid #d6e4f0;">' +
    '<h2 style="color:#0f4c81;margin-top:0;">autoprov — Confeserfidi</h2>' +
    '<p style="color:#1e293b;font-size:15px;">' + message + "</p>" +
    emailBox +
    "</div></body></html>"
  );
}

function appendLog_(ss, entry) {
  const sheet = ss.getSheetByName(SHEETS.LOG_INVII);
  sheet.appendRow([
    entry.idAutomazione,
    entry.nomeCampagna,
    entry.rigaOrigine,
    entry.nominativo,
    entry.email,
    entry.stato,
    new Date(),
    entry.errore || "",
    entry.linkDoc || ""
  ]);
}

function countSentToday_(ss, idAutomazione, now) {
  const sheet = ss.getSheetByName(SHEETS.LOG_INVII);
  if (!sheet) return 0;
  const data = sheet.getDataRange().getValues();
  if (data.length <= 1) return 0;
  const idx = mapHeaders_(data[0]);
  const tz = Session.getScriptTimeZone();
  const todayStr = Utilities.formatDate(now, tz, "yyyy-MM-dd");
  const distinctRows = [];

  for (let r = 1; r < data.length; r++) {
    const row = data[r];
    if (String(row[idx.ID_Automazione]).trim() !== String(idAutomazione).trim()) continue;
    const stato = String(row[idx.Stato] || "");
    if (stato.indexOf("Inviata") !== 0) continue;
    const dt = row[idx.Data_Ora_Invio];
    if (dt instanceof Date && Utilities.formatDate(dt, tz, "yyyy-MM-dd") === todayStr) {
      const key = String(row[idx.Riga_Origine] || row[idx.Email]);
      if (distinctRows.indexOf(key) === -1) distinctRows.push(key);
    }
  }
  return distinctRows.length;
}

function getSentEmailsSet_(ss, idAutomazione) {
  const list = [];
  const sheet = ss.getSheetByName(SHEETS.LOG_INVII);
  if (!sheet) return list;
  const data = sheet.getDataRange().getValues();
  if (data.length <= 1) return list;
  const idx = mapHeaders_(data[0]);

  for (let r = 1; r < data.length; r++) {
    const row = data[r];
    if (String(row[idx.ID_Automazione]).trim() === String(idAutomazione).trim()) {
      const stato = String(row[idx.Stato] || "");
      if (stato.indexOf("Inviata") === 0) {
        const em = String(row[idx.Email] || "").trim().toLowerCase();
        if (em && list.indexOf(em) === -1) list.push(em);
      }
    }
  }
  return list;
}

function getUnsubscribedSet_(ss) {
  const list = [];
  const sheet = ss.getSheetByName(SHEETS.DISISCRITTI);
  if (!sheet) return list;
  const data = sheet.getDataRange().getValues();
  for (let r = 1; r < data.length; r++) {
    const em = String(data[r][0] || "").trim().toLowerCase();
    if (em && list.indexOf(em) === -1) list.push(em);
  }
  return list;
}

function isDueNow_(now, startDateVal, timeVal) {
  const tz = Session.getScriptTimeZone();
  const startDate = parseDate_(startDateVal);
  if (startDate) {
    const startDayStr = Utilities.formatDate(startDate, tz, "yyyy-MM-dd");
    const todayStr = Utilities.formatDate(now, tz, "yyyy-MM-dd");
    if (todayStr < startDayStr) return false;
  }

  const targetMinutes = parseTimeToMinutes_(timeVal);
  if (targetMinutes === null) return true;
  const currentMinutes = now.getHours() * 60 + now.getMinutes();
  return currentMinutes >= targetMinutes;
}

function parseDate_(val) {
  if (!val) return null;
  if (val instanceof Date && !isNaN(val.getTime())) return val;
  const d = new Date(val);
  return isNaN(d.getTime()) ? null : d;
}

function parseTimeToMinutes_(val) {
  if (!val) return 9 * 60;
  if (val instanceof Date && !isNaN(val.getTime())) {
    return val.getHours() * 60 + val.getMinutes();
  }
  const match = String(val).trim().match(/^(\d{1,2}):(\d{2})/);
  if (!match) return null;
  return Number(match[1]) * 60 + Number(match[2]);
}

function estimateEndDate_(now, remainingContacts, dailyLimit, timeVal) {
  if (remainingContacts <= 0) return now;
  const daysNeeded = Math.ceil(remainingContacts / Math.max(1, dailyLimit));
  const end = new Date(now.getTime());
  end.setDate(end.getDate() + Math.max(0, daysNeeded - 1));
  const mins = parseTimeToMinutes_(timeVal);
  if (mins !== null) {
    end.setHours(Math.floor(mins / 60), mins % 60, 0, 0);
  }
  return end;
}

function getMasterSpreadsheet() {
  return SpreadsheetApp.openById(CONFIG_DEFAULTS.MASTER_SPREADSHEET_ID);
}

function ensureSheetWithHeaders_(ss, sheetName, headers) {
  let sheet = ss.getSheetByName(sheetName);
  if (!sheet) {
    sheet = ss.insertSheet(sheetName);
  }
  if (sheet.getLastRow() === 0) {
    sheet.appendRow(headers);
  }
  return sheet;
}

function mapHeaders_(headerRow) {
  const map = {};
  headerRow.forEach(function(h, i) {
    const key = String(h || "").trim();
    if (key) map[key] = i;
  });
  return map;
}
