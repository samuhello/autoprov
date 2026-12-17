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
# FUNZIONI UTILITY DRIVE / SHEETS / DOCS / APPS SCRIPT
# ==============================================================================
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


@st.cache_data(ttl=60, show_spinner=False)
def list_drive_files(folder_id: str, extra_query: str = ""):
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
# LOGICA ATECO, FOTO AUTOMATICHE E COLONNE PERSONALIZZAZIONE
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
    "Foto_ATECO_File",
    "Foto_Match",
    "Stato_AI",
    "Zone_AI",
    "Istruzioni_Ollama",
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


def build_photo_ateco_index(photo_files: list[dict]) -> dict[str, dict]:
    index: dict[str, dict] = {}
    for f in photo_files:
        name = str(f.get("name", "")).strip()
        if not name.lower().endswith(IMAGE_EXTS):
            continue
        stem = os.path.splitext(name)[0].strip().lower()
        if stem == "generica":
            index["generica"] = f
        else:
            digits = re.sub(r"\D", "", stem)
            if digits:
                index[digits] = f
    return index


def match_photo_for_ateco(ateco_code: str, photo_index: dict[str, dict]) -> tuple[str, str, str]:
    """Restituisce (file_id, file_name, match_label)."""
    digits = normalize_ateco_code(ateco_code)
    if len(digits) >= 6 and digits[:6] in photo_index:
        obj = photo_index[digits[:6]]
        return obj["id"], obj["name"], "Esatto (6 cifre)"
    if len(digits) >= 4 and digits[:4] in photo_index:
        obj = photo_index[digits[:4]]
        return obj["id"], obj["name"], "Classe (4 cifre)"
    if len(digits) >= 2 and digits[:2] in photo_index:
        obj = photo_index[digits[:2]]
        return obj["id"], obj["name"], "Divisione (2 cifre)"
    if "generica" in photo_index:
        obj = photo_index["generica"]
        return obj["id"], obj["name"], "Generica (fallback)"
    return "", "", "Nessuna foto"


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
            df[col] = False if col == "Personalizza" else ""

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
    """Converte **grassetto**, *corsivo*, __sottolineato__ e a capo in HTML inline."""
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

    if ai_full:
        sections.append(
            '<div style="width:100%;margin:8px 0 14px 0;padding:10px;background:#FFFFFF;'
            'border-radius:6px;font-family:Arial,sans-serif;font-size:15px;color:#1E293B;'
            'line-height:1.55;box-sizing:border-box;">'
            f"{format_inline_text(ai_full)}</div>"
        )
        plain_lines.append(ai_full)

    first_text_replaced = False
    first_image_replaced = False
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
            if btype == "image" and not first_image_replaced and ov_foto_id:
                fid = ov_foto_id
                label_shown = ov_foto_name or label_shown
                first_image_replaced = True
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
# SEZIONE CONDIVISA: MAIL SOCI & MAIL PROSPECT
# ==============================================================================
def render_segment_workflow(
    segment: str,
    contact_files: list[dict],
    photo_files: list[dict],
    informative_text: str,
    docs_map: dict,
):
    is_soci = segment == "SOCI"
    titolo_sez = "Mail Soci" if is_soci else "Mail Prospect"
    descr_sez = (
        "Gestione liste Soci, assegnazione automatica foto ATECO e preparazione personalizzazione (anche con Ollama)."
        if is_soci
        else "Gestione liste Prospect, assegnazione automatica foto ATECO e preparazione personalizzazione (anche con Ollama)."
    )

    st.subheader(titolo_sez)
    st.caption(descr_sez)

    k_df = f"seg_df_{segment}"
    k_prev = f"seg_prev_{segment}"
    k_show_prev = f"seg_show_prev_{segment}"
    k_ver = f"seg_ver_{segment}"
    k_zones = f"seg_zones_{segment}"
    k_instr = f"seg_instr_{segment}"
    k_auto_photo = f"seg_autophoto_{segment}"

    photo_index = build_photo_ateco_index(photo_files)
    photo_name_to_id = {f["name"]: f["id"] for f in photo_files}
    photo_choices = [""] + sorted(photo_name_to_id.keys())

    # 1. Caricamento lista
    st.markdown("#### 1. Carica o seleziona la lista imprese")
    c1, c2 = st.columns([1.4, 1.6])

    selected_drive_obj = None
    with c1:
        list_opts = ["— Seleziona da Drive —"] + [f["name"] for f in contact_files]
        chosen_drive = st.selectbox("Lista su Google Drive (Contatti)", list_opts, key=f"sel_drv_{segment}")
        if chosen_drive != "— Seleziona da Drive —":
            selected_drive_obj = next((f for f in contact_files if f["name"] == chosen_drive), None)
            if st.button("Carica lista selezionata da Drive", key=f"btn_ld_drv_{segment}") and selected_drive_obj:
                with st.spinner("Lettura lista da Drive..."):
                    df_loaded = read_contacts_dataframe(selected_drive_obj)
                st.session_state[k_df] = prepare_segment_dataframe(df_loaded)
                st.session_state[k_show_prev] = False
                st.success(f"Caricate {len(st.session_state[k_df])} righe da '{chosen_drive}'.")

        master_tab_df = read_master_sheet_tab(segment)
        if not master_tab_df.empty:
            if st.button(f"Carica da scheda '{segment}' del Foglio Master", key=f"btn_ld_tab_{segment}"):
                st.session_state[k_df] = prepare_segment_dataframe(master_tab_df)
                st.session_state[k_show_prev] = False
                st.success(f"Caricate {len(st.session_state[k_df])} righe dalla scheda {segment}.")

    with c2:
        up_file = st.file_uploader(
            "Oppure carica file Excel (.xlsx) o CSV",
            type=["xlsx", "xls", "csv"],
            key=f"up_seg_{segment}",
        )
        save_to_drive_too = st.checkbox("Salva anche su Google Drive (cartella Contatti)", value=False, key=f"chk_updrv_{segment}")
        if up_file is not None and st.button("Importa lista file", key=f"btn_imp_{segment}"):
            if up_file.name.lower().endswith(".csv"):
                df_file = pd.read_csv(io.BytesIO(up_file.getvalue()), dtype=str)
            else:
                df_file = pd.read_excel(io.BytesIO(up_file.getvalue()), dtype=str)
            st.session_state[k_df] = prepare_segment_dataframe(df_file)
            st.session_state[k_show_prev] = False
            if save_to_drive_too and up_file.name.lower().endswith(".xlsx"):
                upload_excel_as_sheet(up_file, FOLDER_CONTATTI)
            st.success(f"Importate {len(st.session_state[k_df])} righe da '{up_file.name}'.")

    df_current: pd.DataFrame | None = st.session_state.get(k_df)
    if df_current is None or df_current.empty:
        st.info(f"Carica o seleziona una lista imprese per **{titolo_sez}**.")
        return

    st.caption(f"Imprese caricate: **{len(df_current)}**")

    # 2. Scelta dove mettere la personalizzazione + indicazioni Ollama + tasto Personalizza in automatico
    st.markdown("---")
    st.markdown("#### 2. Imposta personalizzazione (testo + foto ATECO)")

    auto_photo_enabled = st.checkbox(
        "Personalizza foto in automatico in base al codice ATECO (riutilizza la stessa foto per codici uguali)",
        value=True,
        key=f"auto_photo_{segment}",
    )

    st.markdown("**Dove applicare la personalizzazione testuale:**")
    z_col1, z_col2, z_col3, z_col4, z_col5 = st.columns(5)
    with z_col1:
        opt_tutto = st.checkbox("Intero testo mail", value=False, key=f"z_all_{segment}")
    with z_col2:
        opt_intro = st.checkbox("Introduzione", value=False, disabled=opt_tutto, key=f"z_intro_{segment}")
    with z_col3:
        opt_corpo = st.checkbox("Singolo corpo", value=False, disabled=opt_tutto, key=f"z_corpo_{segment}")
    with z_col4:
        opt_box1 = st.checkbox("Box 1", value=True, disabled=opt_tutto, key=f"z_b1_{segment}")
    with z_col5:
        opt_box2 = st.checkbox("Box 2", value=False, disabled=opt_tutto, key=f"z_b2_{segment}")

    zone_list = []
    if opt_tutto:
        zone_list = ["TUTTO"]
    else:
        if opt_intro:
            zone_list.append("INTRO")
        if opt_corpo:
            zone_list.append("CORPO")
        if opt_box1:
            zone_list.append("BOX_1")
        if opt_box2:
            zone_list.append("BOX_2")
    zone_str = ";".join(zone_list)

    default_instr = (
        "Adatta il testo al settore del codice ATECO dell'impresa in modo chiaro e formale per un Socio Confeserfidi. "
        "Non inventare tassi, agevolazioni o condizioni non indicate."
        if is_soci
        else "Adatta il testo al settore del codice ATECO dell'impresa in modo professionale e diretto per un potenziale cliente. "
        "Non inventare offerte, tassi o promesse non indicate."
    )
    istruzioni_txt = st.text_area(
        "Indicazioni precise per Ollama (verranno seguite per il testo personalizzato)",
        value=default_instr,
        height=95,
        key=f"instr_area_{segment}",
    )

    if st.button("✨ Personalizza in automatico", type="primary", key=f"btn_perso_auto_{segment}"):
        df_work = df_current.copy()
        df_work["_Foto_Orig"] = df_work["Foto_ATECO_File"].astype(str)
        df_work["_Match_Orig"] = df_work["Foto_Match"].astype(str)

        # Di default tutte le imprese partono selezionate (casella flaggata)
        df_work["Personalizza"] = True

        if auto_photo_enabled:
            matched_names = []
            matched_labels = []
            for code in df_work["Codice_ATECO"]:
                _, fname, mlabel = match_photo_for_ateco(code, photo_index)
                matched_names.append(fname)
                matched_labels.append(mlabel)
            df_work["Foto_ATECO_File"] = matched_names
            df_work["Foto_Match"] = matched_labels

        st.session_state[k_prev] = df_work
        st.session_state[k_show_prev] = True
        st.session_state[k_zones] = zone_str
        st.session_state[k_instr] = istruzioni_txt.strip()
        st.session_state[k_auto_photo] = auto_photo_enabled
        st.session_state[k_ver] = st.session_state.get(k_ver, 0) + 1
        st.rerun()

    # 3. Anteprima lista con checkbox flaggate di default e scelta singole imprese
    if not (st.session_state.get(k_show_prev) and k_prev in st.session_state):
        return

    st.markdown("---")
    st.markdown("#### 3. Anteprima lista: scegli quali imprese personalizzare")
    st.caption(
        "Tutte le caselle sono già flaggate per impostazione predefinita. "
        "Puoi spuntare o togliere la spunta alle singole imprese e modificare intestazione o foto."
    )

    df_prev: pd.DataFrame = st.session_state[k_prev]
    ver = st.session_state.get(k_ver, 0)

    b_all, b_none, _ = st.columns([1, 1, 3])
    with b_all:
        if st.button("☑️ Seleziona tutte", key=f"sel_all_{segment}"):
            df_prev = df_prev.copy()
            df_prev["Personalizza"] = True
            st.session_state[k_prev] = df_prev
            st.session_state[k_ver] = ver + 1
            st.rerun()
    with b_none:
        if st.button("⬜ Deseleziona tutte", key=f"desel_all_{segment}"):
            df_prev = df_prev.copy()
            df_prev["Personalizza"] = False
            st.session_state[k_prev] = df_prev
            st.session_state[k_ver] = ver + 1
            st.rerun()

    vis_cols = ["Personalizza", "Intestazione", "Email", "Codice_ATECO", "Foto_ATECO_File", "Foto_Match"]
    merged_photo_opts = sorted(set(photo_choices + [str(x) for x in df_prev["Foto_ATECO_File"].tolist() if str(x)]))

    edited_df = st.data_editor(
        df_prev[vis_cols],
        hide_index=True,
        use_container_width=True,
        key=f"ed_list_{segment}_{ver}",
        disabled=["Email", "Codice_ATECO", "Foto_Match"],
        column_config={
            "Personalizza": st.column_config.CheckboxColumn("Personalizza", default=True),
            "Intestazione": st.column_config.TextColumn("Intestazione"),
            "Foto_ATECO_File": st.column_config.SelectboxColumn("Foto ATECO", options=merged_photo_opts),
        },
    )

    def build_updated_df() -> pd.DataFrame:
        out = df_prev.copy()
        for col in ["Personalizza", "Intestazione", "Foto_ATECO_File"]:
            out[col] = edited_df[col].values

        z_sel = st.session_state.get(k_zones, "")
        ins_sel = st.session_state.get(k_instr, "")
        p_flag = st.session_state.get(k_auto_photo, True)

        for idx in out.index:
            if bool(out.at[idx, "Personalizza"]):
                out.at[idx, "Zone_AI"] = z_sel
                out.at[idx, "Istruzioni_Ollama"] = ins_sel
                if z_sel:
                    out.at[idx, "Stato_AI"] = "DA_GENERARE"
                elif p_flag:
                    out.at[idx, "Stato_AI"] = "FOTO_ASSEGNATA"
                else:
                    out.at[idx, "Stato_AI"] = "NON_RICHIESTA"
            else:
                out.at[idx, "Foto_ATECO_File"] = out.at[idx, "_Foto_Orig"]
                out.at[idx, "Foto_Match"] = out.at[idx, "_Match_Orig"]
                out.at[idx, "Zone_AI"] = ""
                out.at[idx, "Stato_AI"] = "NON_RICHIESTA"

        return out.drop(columns=["_Foto_Orig", "_Match_Orig"], errors="ignore")

    df_updated = build_updated_df()
    n_sel = int(edited_df["Personalizza"].sum())
    n_photo = int((edited_df["Foto_ATECO_File"].astype(str).str.strip() != "").sum())

    m1, m2, m3 = st.columns(3)
    m1.metric("Imprese in lista", len(edited_df))
    m2.metric("Flaggate da personalizzare", n_sel)
    m3.metric("Con foto ATECO abbinata", n_photo)

    # 4. Anteprima email + ritocco singolo per impresa
    st.markdown("---")
    st.markdown("#### 4. Anteprima email e ritocco singola impresa")
    row_labels = [
        f"{i + 1}. {r['Intestazione'] or r['Email']} — ATECO: {r['Codice_ATECO'] or 'n/d'} — Foto: {r['Foto_ATECO_File'] or 'nessuna'}"
        for i, r in df_updated.iterrows()
    ]
    sel_i = st.selectbox("Seleziona un'impresa per anteprima e ritocco", range(len(row_labels)), format_func=lambda x: row_labels[x], key=f"sel_row_prev_{segment}")
    cur_r = df_updated.iloc[sel_i].to_dict()

    c_left, c_right = st.columns([1, 1.3])
    with c_left:
        ov_i = st.text_area("AI_Intro (opzionale)", value=str(cur_r.get("AI_Intro", "")), height=65, key=f"t_ai_i_{segment}_{sel_i}")
        ov_c = st.text_area("AI_Corpo (opzionale)", value=str(cur_r.get("AI_Corpo", "")), height=65, key=f"t_ai_c_{segment}_{sel_i}")
        ov_b1 = st.text_area("AI_Box_1 (opzionale)", value=str(cur_r.get("AI_Box_1", "")), height=65, key=f"t_ai_b1_{segment}_{sel_i}")
        ov_b2 = st.text_area("AI_Box_2 (opzionale)", value=str(cur_r.get("AI_Box_2", "")), height=65, key=f"t_ai_b2_{segment}_{sel_i}")
        ov_all = st.text_area("AI_Testo_Completo (opzionale)", value=str(cur_r.get("AI_Testo_Completo", "")), height=65, key=f"t_ai_all_{segment}_{sel_i}")

        if st.button("Salva ritocco su questa impresa", key=f"btn_save_row_{segment}_{sel_i}"):
            df_mod = st.session_state[k_prev].copy()
            df_mod.at[sel_i, "AI_Intro"] = ov_i.strip()
            df_mod.at[sel_i, "AI_Corpo"] = ov_c.strip()
            df_mod.at[sel_i, "AI_Box_1"] = ov_b1.strip()
            df_mod.at[sel_i, "AI_Box_2"] = ov_b2.strip()
            df_mod.at[sel_i, "AI_Testo_Completo"] = ov_all.strip()
            st.session_state[k_prev] = df_mod
            st.success("Testo salvato per questa impresa.")
            st.rerun()

    with c_right:
        temp_row = dict(cur_r)
        temp_row["AI_Intro"] = ov_i.strip()
        temp_row["AI_Corpo"] = ov_c.strip()
        temp_row["AI_Box_1"] = ov_b1.strip()
        temp_row["AI_Box_2"] = ov_b2.strip()
        temp_row["AI_Testo_Completo"] = ov_all.strip()

        raw_html, _ = build_email_html(
            st.session_state["blocks"],
            st.session_state["footer_logo_id"],
            st.session_state["footer_logo_width_cm"],
            informative_text,
            docs_map,
            override_row=temp_row,
            photo_name_to_id=photo_name_to_id,
        )
        final_row_html = inject_row_placeholders(raw_html, temp_row)
        components.html(final_row_html, height=580, scrolling=True)

    # 5. Salvataggio su Foglio Master / esportazione / pianificazione automazione
    st.markdown("---")
    st.markdown("#### 5. Salva su Foglio Master o pianifica automazione")

    s_col1, s_col2 = st.columns(2)
    with s_col1:
        if st.button(f"💾 Salva lista in scheda '{segment}' del Foglio Master", key=f"btn_save_master_{segment}"):
            with st.spinner(f"Salvataggio scheda {segment}..."):
                res = call_apps_script(
                    {
                        "action": "save_segment_list",
                        "segment": segment,
                        "rows": df_updated.to_dict(orient="records"),
                    }
                )
            if res.get("ok"):
                st.success(f"Salvati {res.get('saved', 0)} record nella scheda {segment}.")
                st.session_state[k_df] = df_updated
            else:
                st.error(f"Errore salvataggio: {res.get('error')}")

    with s_col2:
        xlsx_buf = io.BytesIO()
        with pd.ExcelWriter(xlsx_buf, engine="openpyxl") as writer:
            df_updated.to_excel(writer, index=False, sheet_name=segment)
        st.download_button(
            f"⬇️ Scarica {segment} elaborata (.xlsx)",
            data=xlsx_buf.getvalue(),
            file_name=f"autoprov_{segment.lower()}_elaborata.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key=f"dl_xlsx_{segment}",
        )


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
doc_files = list_drive_files(FOLDER_DOCUMENTI)
saved_templates = list_drive_files(FOLDER_TESTI_MAIL, "mimeType='application/vnd.google-apps.document'")

photo_options = {"— Nessuna immagine —": ""} | {f["name"]: f["id"] for f in photo_files}
photo_id_to_name = {v: k for k, v in photo_options.items()}
docs_map = {f["id"]: f for f in doc_files}
informative_text = read_google_doc_text(get_informative_doc_id())

# ==============================================================================
# PAGINA 1: COMPOSIZIONE & AUTOMAZIONE
# ==============================================================================
if pagina == "1. Composizione & Automazione":
    with st.expander("📂 Ricarica un template salvato in precedenza (da Google Docs)", expanded=False):
        if saved_templates:
            tpl_map = {f["name"]: f["id"] for f in saved_templates}
            sel_tpl_name = st.selectbox("Seleziona template salvato", list(tpl_map.keys()))
            if st.button("Ricarica blocchi dal Google Doc"):
                loaded = load_template_from_google_doc(tpl_map[sel_tpl_name])
                if loaded and "blocks" in loaded:
                    st.session_state["blocks"] = loaded["blocks"]
                    st.session_state["mail_subject"] = loaded.get("subject", st.session_state["mail_subject"])
                    st.session_state["footer_logo_id"] = loaded.get("footer_logo_id", "")
                    st.session_state["footer_logo_width_cm"] = loaded.get("footer_logo_width_cm", 4.0)
                    st.success(f"Template '{sel_tpl_name}' ricaricato correttamente!")
                    st.rerun()
                else:
                    st.warning("Questo Google Doc non contiene metadati di layout salvati da autoprov.")
        else:
            st.info("Nessun template salvato nella cartella Testi Mail su Drive.")

    st.markdown("### 1. Destinatari, Liste Contatti e Libreria Foto")
    col_list, col_photo = st.columns(2)

    selected_contact_obj = None
    contacts_df = pd.DataFrame()

    with col_list:
        st.markdown("**Lista Contatti (Drive)**")
        list_choices = ["— Nessuna lista (solo invio manuale A:) —", "➕ Carica nuova lista (.xlsx)"] + [
            f["name"] for f in contact_files
        ]
        chosen_list = st.selectbox("Scegli lista contatti", list_choices)

        if chosen_list == "➕ Carica nuova lista (.xlsx)":
            st.info(
                "**Come organizzare il file Excel:**\n"
                "- **Riga 1 (intestazioni):** inserisci una colonna `Intestazione` (o `Nominativo`) e una colonna `Email`.\n"
                "- **Più mail per lo stesso contatto:** puoi inserirle nella stessa cella separate da `;` (es. `a@x.it; b@x.it`) oppure aggiungere colonne `Email_2`, `PEC`, ecc.\n"
                "- Il file viene caricato automaticamente su Drive e convertito in Foglio Google."
            )
            up_xlsx = st.file_uploader("Carica file Excel (.xlsx)", type=["xlsx"])
            if up_xlsx and st.button("Carica lista su Google Drive"):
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
                    with st.expander("Anteprima contatti (prime 5 righe)"):
                        st.dataframe(contacts_df.head(5), use_container_width=True)
                except Exception as exc:
                    st.error(f"Impossibile leggere la lista: {exc}")

    with col_photo:
        st.markdown("**Libreria Foto / Loghi (Drive)**")
        photo_choice = st.selectbox(
            "Foto disponibili su Drive",
            ["➕ Carica nuova foto"] + [f["name"] for f in photo_files],
        )
        if photo_choice == "➕ Carica nuova foto":
            up_img = st.file_uploader("Carica immagine (PNG/JPG)", type=["png", "jpg", "jpeg", "webp"])
            if up_img and st.button("Carica foto su Google Drive"):
                with st.spinner("Caricamento immagine su Drive..."):
                    created_img = upload_image_to_drive(up_img, FOLDER_FOTO)
                st.success(f"Immagine '{created_img['name']}' caricata e resa visibile nelle email!")
                st.rerun()
        else:
            sel_img_obj = next((f for f in photo_files if f["name"] == photo_choice), None)
            if sel_img_obj:
                st.image(drive_image_url(sel_img_obj["id"]), width=180, caption=sel_img_obj["name"])

    c_to, c_cc, c_sub = st.columns([1, 1, 1.4])
    with c_to:
        to_manual = st.text_input("A: (singole email separate da virgola)", placeholder="cliente@esempio.it")
    with c_cc:
        cc_manual = st.text_input("CC: (copia conoscenza)", placeholder="copia@confeserfidi.it")
    with c_sub:
        st.session_state["mail_subject"] = st.text_input(
            "Oggetto della mail",
            value=st.session_state["mail_subject"],
            help="Puoi usare il segnaposto [intestazione nome lista]",
        )

    st.markdown("---")

    st.markdown("### 2. Composizione Layout Email (Misure in cm + Formattazione singole parole)")
    st.caption(
        "Larghezza foglio email: ~17 cm. Usa **grassetto**, *corsivo*, __sottolineato__ sulle singole parole. "
        "Imposta 'Da sx (cm)' o scegli allineamento rapido per spostare ogni elemento dove preferisci."
    )

    add_c1, add_c2, add_c3, add_c4, add_c5 = st.columns(5)
    with add_c1:
        if st.button("➕ Aggiungi Corpo"):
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
        if st.button("➕ Aggiungi IMG"):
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
        if st.button("➕ Aggiungi Box / Linea"):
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
        if st.button("➕ Aggiungi Tasto (CTA)"):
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
        if st.button("🔄 Ripristina layout base"):
            st.session_state["blocks"] = default_blocks()
            st.rerun()

    ed_col, prev_col = st.columns([1.15, 1])

    with ed_col:
        blocks = st.session_state["blocks"]
        for i, blk in enumerate(blocks):
            with st.expander(f"{i + 1}. {blk['label']}", expanded=(i < 3)):
                m1, m2, m3, m4 = st.columns([1, 1, 2, 1])
                with m1:
                    st.button(
                        "⬆️ Su",
                        key=f"up_{blk['id']}",
                        on_click=move_block_up,
                        args=(i,),
                        disabled=(i == 0),
                    )
                with m2:
                    st.button(
                        "⬇️ Giù",
                        key=f"dn_{blk['id']}",
                        on_click=move_block_down,
                        args=(i,),
                        disabled=(i == len(blocks) - 1),
                    )
                with m3:
                    align_opts = ["left", "center", "right", "libero"]
                    cur_al = blk.get("align", "left")
                    if cur_al not in align_opts:
                        cur_al = "left"
                    blk["align"] = st.selectbox(
                        "Allineamento",
                        align_opts,
                        index=align_opts.index(cur_al),
                        format_func=lambda x: {
                            "left": "Sinistra",
                            "center": "Centro",
                            "right": "Destra",
                            "libero": "Libero (usa cm da sinistra)",
                        }[x],
                        key=f"al_{blk['id']}",
                    )
                with m4:
                    st.button(
                        "🗑️",
                        key=f"del_{blk['id']}",
                        on_click=delete_block,
                        args=(i,),
                    )

                p1, p2, p3, p4, p5 = st.columns(5)
                with p1:
                    blk["pos_x_cm"] = st.number_input(
                        "Da sx (cm)",
                        0.0,
                        16.0,
                        float(blk.get("pos_x_cm", 0.0)),
                        0.2,
                        key=f"px_{blk['id']}",
                    )
                with p2:
                    blk["margin_top_cm"] = st.number_input(
                        "Sopra (cm)",
                        -3.0,
                        15.0,
                        float(blk.get("margin_top_cm", 0.2)),
                        0.2,
                        key=f"mt_{blk['id']}",
                    )
                with p3:
                    blk["margin_bottom_cm"] = st.number_input(
                        "Sotto (cm)",
                        0.0,
                        10.0,
                        float(blk.get("margin_bottom_cm", 0.2)),
                        0.2,
                        key=f"mb_{blk['id']}",
                    )
                with p4:
                    default_w = float(blk.get("width_cm", 10.0 if blk["type"] in ("logo", "image") else 16.5))
                    blk["width_cm"] = st.number_input(
                        "Largh. (cm)",
                        1.0,
                        17.0,
                        min(17.0, max(1.0, default_w)),
                        0.2,
                        key=f"w_{blk['id']}",
                    )
                with p5:
                    blk["height_cm"] = st.number_input(
                        "Alt. (cm, 0=auto)",
                        0.0,
                        20.0,
                        float(blk.get("height_cm", 0.0)),
                        0.2,
                        key=f"h_{blk['id']}",
                    )

                if blk["type"] in ("logo", "image"):
                    cur_name = photo_id_to_name.get(blk.get("file_id", ""), "— Nessuna immagine —")
                    sel_p = st.selectbox(
                        "Seleziona immagine da Drive",
                        list(photo_options.keys()),
                        index=list(photo_options.keys()).index(cur_name) if cur_name in photo_options else 0,
                        key=f"imgsel_{blk['id']}",
                    )
                    blk["file_id"] = photo_options[sel_p]
                    blk["file_name"] = sel_p

                elif blk["type"] in ("heading", "text"):
                    blk["text"] = st.text_area(
                        "Testo (usa **grassetto**, *corsivo*, __sottolineato__ sulle singole parole)",
                        value=blk.get("text", ""),
                        height=100,
                        key=f"txt_{blk['id']}",
                    )
                    f1, f2, f3, f4 = st.columns(4)
                    with f1:
                        fonts = [
                            "Arial, sans-serif",
                            "Georgia, serif",
                            "Verdana, sans-serif",
                            "Tahoma, sans-serif",
                            "'Trebuchet MS', sans-serif",
                        ]
                        cur_ff = blk.get("font_family", fonts[0])
                        blk["font_family"] = st.selectbox(
                            "Font",
                            fonts,
                            index=fonts.index(cur_ff) if cur_ff in fonts else 0,
                            key=f"ff_{blk['id']}",
                        )
                    with f2:
                        blk["font_size"] = st.number_input(
                            "Dim. (px)",
                            10,
                            48,
                            int(blk.get("font_size", 15)),
                            key=f"fs_{blk['id']}",
                        )
                    with f3:
                        blk["color"] = st.color_picker(
                            "Colore testo",
                            blk.get("color", "#1E293B"),
                            key=f"col_{blk['id']}",
                        )
                    with f4:
                        blk["bg_color"] = st.color_picker(
                            "Sfondo",
                            blk.get("bg_color", "#FFFFFF"),
                            key=f"bg_{blk['id']}",
                        )

                elif blk["type"] == "box":
                    blk["shape"] = st.selectbox(
                        "Tipo elemento",
                        ["box", "line"],
                        index=0 if blk.get("shape") == "box" else 1,
                        key=f"sh_{blk['id']}",
                    )
                    if blk["shape"] == "box":
                        blk["text"] = st.text_area(
                            "Testo interno (supporta **grassetto**, *corsivo*, __sottolineato__)",
                            value=blk.get("text", ""),
                            height=65,
                            key=f"btxt_{blk['id']}",
                        )
                    bc1, bc2, bc3, bc4 = st.columns(4)
                    with bc1:
                        blk["bg_color"] = st.color_picker("Sfondo", blk.get("bg_color", "#E3EEF8"), key=f"bbg_{blk['id']}")
                    with bc2:
                        blk["border_color"] = st.color_picker("Bordo/Linea", blk.get("border_color", "#0F4C81"), key=f"bbd_{blk['id']}")
                    with bc3:
                        blk["text_color"] = st.color_picker("Testo", blk.get("text_color", "#0F2942"), key=f"btc_{blk['id']}")
                    with bc4:
                        blk["border_width"] = st.number_input("Spessore (px)", 1, 10, int(blk.get("border_width", 2)), key=f"bbw_{blk['id']}")

                elif blk["type"] == "button":
                    blk["text"] = st.text_input("Testo del tasto", value=blk.get("text", "Clicca qui"), key=f"bt_{blk['id']}")
                    bt1, bt2 = st.columns(2)
                    with bt1:
                        blk["bg_color"] = st.color_picker("Sfondo tasto", blk.get("bg_color", "#0F4C81"), key=f"btbg_{blk['id']}")
                    with bt2:
                        blk["text_color"] = st.color_picker("Colore testo", blk.get("text_color", "#FFFFFF"), key=f"btfg_{blk['id']}")

                    blk["link_type"] = st.radio(
                        "Destinazione del tasto",
                        ["url", "drive_doc"],
                        format_func=lambda x: "Link URL personalizzato" if x == "url" else "Documento da cartella Drive",
                        horizontal=True,
                        key=f"btlt_{blk['id']}",
                    )
                    if blk["link_type"] == "url":
                        blk["url"] = st.text_input("URL", value=blk.get("url", "https://"), key=f"btu_{blk['id']}")
                    else:
                        doc_opts = {"— Seleziona documento —": ""} | {f["name"]: f["id"] for f in doc_files}
                        doc_id_to_name = {v: k for k, v in doc_opts.items()}
                        cur_d = doc_id_to_name.get(blk.get("doc_id", ""), "— Seleziona documento —")
                        sel_d = st.selectbox(
                            "Documento su Drive",
                            list(doc_opts.keys()),
                            index=list(doc_opts.keys()).index(cur_d) if cur_d in doc_opts else 0,
                            key=f"btd_{blk['id']}",
                        )
                        blk["doc_id"] = doc_opts[sel_d]

        with st.expander("Footer (Logo finale + Informative automatiche)", expanded=False):
            cur_fl = photo_id_to_name.get(st.session_state["footer_logo_id"], "— Nessuna immagine —")
            sel_fl = st.selectbox(
                "Logo finale",
                list(photo_options.keys()),
                index=list(photo_options.keys()).index(cur_fl) if cur_fl in photo_options else 0,
            )
            st.session_state["footer_logo_id"] = photo_options[sel_fl]
            st.session_state["footer_logo_width_cm"] = st.number_input(
                "Larghezza logo finale (cm)",
                1.0,
                15.0,
                float(st.session_state["footer_logo_width_cm"]),
                0.5,
            )
            if informative_text:
                st.success("File Google Doc 'Informative' collegato correttamente.")
            else:
                st.warning("File Google Doc 'Informative' non trovato: condividilo con il Service Account o inserisci INFORMATIVE_DOC_ID nei Secrets.")

    final_html, plain_preview = build_email_html(
        st.session_state["blocks"],
        st.session_state["footer_logo_id"],
        st.session_state["footer_logo_width_cm"],
        informative_text,
        docs_map,
    )

    with prev_col:
        st.markdown("**Anteprima Live della Mail**")
        st.caption(f"Oggetto: {st.session_state['mail_subject']}")
        components.html(final_html, height=640, scrolling=True)

    st.markdown("---")

    st.markdown("### 3. Salvataggio Template, Mail di Prova e Pianificazione Invio")

    t1, t2 = st.columns(2)
    with t1:
        tpl_title = st.text_input("Nome Template Google Doc da salvare su Drive", value=f"Template_{date.today().isoformat()}")
        if st.button("💾 Salva template riutilizzabile su Google Docs"):
            state_payload = {
                "subject": st.session_state["mail_subject"],
                "blocks": st.session_state["blocks"],
                "footer_logo_id": st.session_state["footer_logo_id"],
                "footer_logo_width_cm": st.session_state["footer_logo_width_cm"],
            }
            saved = save_template_to_google_doc(tpl_title, state_payload, plain_preview)
            st.success(f"Template salvato su Drive: [{saved['name']}]({saved['webViewLink']})")

    with t2:
        test_email = st.text_input("Indirizzo per Mail di Prova", value=st.session_state.get("user_email", ""), placeholder="tua.mail@confeserfidi.it")
        if st.button("🧪 Invia mail di prova ora"):
            if not test_email.strip():
                st.warning("Inserisci un indirizzo email di prova.")
            else:
                res = call_apps_script(
                    {
                        "action": "send_direct_email",
                        "to": test_email.strip(),
                        "cc": cc_manual.strip(),
                        "subject": "[PROVA] " + st.session_state["mail_subject"],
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
        camp_name = st.text_input("Nome Automazione / Campagna", value="Campagna Alpha")
    with p2:
        start_d = st.date_input("Data inizio invio", value=date.today())
    with p3:
        send_t = st.time_input("Ora invio", value=time(9, 0))
    with p4:
        daily_n = st.number_input("Contatti (righe) al giorno", min_value=1, max_value=500, value=10)

    tot_contacts = len(contacts_df)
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
        if st.button("🚀 Salva Google Doc e Avvia Automazione su Lista"):
            if not selected_contact_obj:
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
                            },
                        }
                    )
                if res.get("ok"):
                    st.success(f"Automazione '{camp_name}' attivata! (ID: {res.get('id_automazione')})")
                else:
                    st.error(f"Errore attivazione: {res.get('error')}")

    with b_single:
        if st.button("📨 Invia subito agli indirizzi manuali in 'A:'"):
            recipients = [e.strip() for e in re.split(r"[;,]+", to_manual) if "@" in e]
            if not recipients:
                st.warning("Inserisci almeno un indirizzo email valido nel campo 'A:'.")
            else:
                ok_count = 0
                for rcpt in recipients:
                    r = call_apps_script(
                        {
                            "action": "send_direct_email",
                            "to": rcpt,
                            "cc": cc_manual.strip(),
                            "subject": st.session_state["mail_subject"],
                            "html_body": final_html,
                            "nominativo": "",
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
# SEZIONI MAIL SOCI & MAIL PROSPECT
# ==============================================================================
elif pagina == "Mail Soci":
    render_segment_workflow("SOCI", contact_files, photo_files, informative_text, docs_map)

elif pagina == "Mail Prospect":
    render_segment_workflow("PROSPECT", contact_files, photo_files, informative_text, docs_map)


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
