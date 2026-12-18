from __future__ import annotations

import json
from typing import Iterator, Optional
import requests

OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_MODEL = "qwen2.5:7b"
DEFAULT_TIMEOUT = 120

SYSTEM_EMAIL_AUTOPROV = """
Sei un assistente di redazione per Confeserfidi (ambito autoprov).
Scrivi esclusivamente in italiano professionale, chiaro e sintetico.
Regole obbligatorie:
- Usa SOLO i dati, i nomi, i ruoli, le sigle e i riferimenti forniti nel prompt o nel Foglio Master.
- Non inventare importi, scadenze, norme, agevolazioni o categorie di destinatari (es. non sostituire PMI con P.A. se non richiesto).
- Mantieni un tono cortese e concreto, adatto a una comunicazione operativa/B2B.
""".strip()


class OllamaError(RuntimeError):
    """Errore di comunicazione o risposta da Ollama."""


def _base_url(base_url: Optional[str] = None) -> str:
    return (base_url or OLLAMA_BASE_URL).rstrip("/")


def is_ollama_online(base_url: Optional[str] = None, timeout: float = 3.0) -> bool:
    """Verifica rapidamente se il server locale di Ollama è raggiungibile."""
    try:
        resp = requests.get(f"{_base_url(base_url)}/api/tags", timeout=timeout)
        return resp.ok
    except requests.RequestException:
        return False


def list_models(base_url: Optional[str] = None, timeout: float = 10.0) -> list[str]:
    """Restituisce i nomi dei modelli installati in locale."""
    try:
        resp = requests.get(f"{_base_url(base_url)}/api/tags", timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        models = data.get("models", [])
        return [m.get("name", "") for m in models if m.get("name")]
    except requests.RequestException as exc:
        raise OllamaError(f"Impossibile leggere i modelli da Ollama: {exc}") from exc


def build_email_prompt(
    destinatario: str = "",
    azienda: str = "",
    oggetto_richiesto: str = "",
    contesto: str = "",
    note_aggiuntive: str = "",
    max_parole: int = 150,
) -> str:
    """Costruisce un prompt strutturato a partire dai campi del Foglio Master."""
    parti = [
        f"Destinatario: {destinatario or 'Non specificato'}",
        f"Azienda/Ente: {azienda or 'Non specificato'}",
        f"Argomento/Obiettivo: {oggetto_richiesto or 'Non specificato'}",
        f"Contesto/Dati verificati: {contesto or 'Nessun dato aggiuntivo'}",
    ]
    if note_aggiuntive:
        parti.append(f"Note operative: {note_aggiuntive}")
    parti.append(
        f"Vincoli: scrivi oggetto + corpo email in italiano, massimo {max_parole} parole circa."
    )
    return "\n".join(parti)


def generate_text(
    prompt: str,
    system_prompt: str = SYSTEM_EMAIL_AUTOPROV,
    model: str = DEFAULT_MODEL,
    temperature: float = 0.3,
    num_ctx: Optional[int] = None,
    timeout: int = DEFAULT_TIMEOUT,
    base_url: Optional[str] = None,
) -> str:
    """Genera una risposta completa (non in streaming) da Ollama."""
    options: dict[str, object] = {"temperature": temperature}
    if num_ctx is not None:
        options["num_ctx"] = num_ctx

    payload = {
        "model": model,
        "system": system_prompt,
        "prompt": prompt,
        "stream": False,
        "options": options,
    }

    try:
        resp = requests.post(
            f"{_base_url(base_url)}/api/generate",
            json=payload,
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        return (data.get("response") or "").strip()
    except requests.ConnectionError as exc:
        raise OllamaError(
            f"Ollama non raggiungibile su {_base_url(base_url)}. Avvia l'app Ollama e riprova."
        ) from exc
    except requests.Timeout as exc:
        raise OllamaError(
            f"Timeout dopo {timeout}s durante la generazione con '{model}'."
        ) from exc
    except requests.RequestException as exc:
        raise OllamaError(f"Errore HTTP da Ollama: {exc}") from exc
    except ValueError as exc:
        raise OllamaError("Risposta JSON non valida da Ollama.") from exc


def generate_text_stream(
    prompt: str,
    system_prompt: str = SYSTEM_EMAIL_AUTOPROV,
    model: str = DEFAULT_MODEL,
    temperature: float = 0.3,
    num_ctx: Optional[int] = None,
    timeout: int = DEFAULT_TIMEOUT,
    base_url: Optional[str] = None,
) -> Iterator[str]:
    """Genera la risposta in streaming (utile con st.write_stream in Streamlit)."""
    options: dict[str, object] = {"temperature": temperature}
    if num_ctx is not None:
        options["num_ctx"] = num_ctx

    payload = {
        "model": model,
        "system": system_prompt,
        "prompt": prompt,
        "stream": True,
        "options": options,
    }

    try:
        with requests.post(
            f"{_base_url(base_url)}/api/generate",
            json=payload,
            stream=True,
            timeout=timeout,
        ) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines(decode_unicode=True):
                if not line:
                    continue
                chunk = json.loads(line)
                piece = chunk.get("response")
                if piece:
                    yield piece
                if chunk.get("done"):
                    break
    except requests.ConnectionError as exc:
        raise OllamaError(
            f"Ollama non raggiungibile su {_base_url(base_url)}. Avvia l'app Ollama e riprova."
        ) from exc
    except requests.Timeout as exc:
        raise OllamaError(
            f"Timeout dopo {timeout}s durante lo streaming con '{model}'."
        ) from exc
    except requests.RequestException as exc:
        raise OllamaError(f"Errore HTTP durante lo streaming da Ollama: {exc}") from exc
    except ValueError as exc:
        raise OllamaError("Chunk JSON non valido nello stream di Ollama.") from exc


def genera_email_ollama(
    prompt_utente: str,
    system_prompt: str = SYSTEM_EMAIL_AUTOPROV,
    model: str = DEFAULT_MODEL,
    temperature: float = 0.3,
    timeout: int = DEFAULT_TIMEOUT,
) -> str:
    """Wrapper comodo per app.py che restituisce sempre una stringa (anche in caso di errore)."""
    try:
        return generate_text(
            prompt=prompt_utente,
            system_prompt=system_prompt,
            model=model,
            temperature=temperature,
            timeout=timeout,
        )
    except OllamaError as exc:
        return f"[{exc}]"
