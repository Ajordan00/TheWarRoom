"""
llm_client.py — LLM routing layer for War Room Trading Bot.

Routing priority (cross-fallback):
  - Primary provider is determined by model_config["provider"].
  - On ANY failure, sleeps 5s then tries the other provider once.
  - No OpenRouter. No multi-retry loops for the same API.

Providers:
  groq   — Groq API  (llama models, fast free tier)
  gemini — Google Gemini API (gemini-2.5-flash free tier)
"""

import json
import os
import time

import requests
from dotenv import load_dotenv

# Ensure .env is loaded even if this module is imported before config/agent_config.
load_dotenv()

# ── Constants ─────────────────────────────────────────────────────────────────
# Read keys lazily (not once at import) so they reflect the environment even when
# it is populated after this module is first imported.

def _groq_key() -> str:
    return os.getenv("GROQ_API_KEY", "")

def _gemini_key() -> str:
    return os.getenv("GEMINI_API_KEY", "")

SAFE_FALLBACK_VERDICT: dict = {
    # lowercase to match every downstream comparison ("pass"/"enter"/"watchlist")
    "verdict":     "pass",
    "conviction":  0,
    "thesis":      "LLM unavailable — safe fallback applied.",
    "bull_reason": "",
    "bear_risk":   "",
    "rationale":   "Fallback: no LLM response.",
    "is_fallback": True,
}

# Fallback model names used when cross-falling to the other provider
_GROQ_FALLBACK_MODEL   = "llama-3.3-70b-versatile"
_GEMINI_FALLBACK_MODEL = "gemini-2.5-flash"


# ── Groq backend ──────────────────────────────────────────────────────────────

def _call_groq(system: str, user: str, model_name: str, label: str) -> dict | None:
    """
    Call the Groq API. Returns parsed dict on success, None on any failure.
    Never raises — all exceptions are caught and logged.
    """
    groq_key = _groq_key()
    if not groq_key:
        print(f"  [llm_client] Groq API key missing for {label}.")
        return None

    headers = {
        "Authorization": f"Bearer {groq_key}",
        "Content-Type":  "application/json",
    }
    payload = {
        "model":           model_name,
        "messages":        [
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
        "response_format": {"type": "json_object"},
        "temperature":     0.3,
        "max_tokens":      1000,
    }

    try:
        response = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers=headers,
            json=payload,
            timeout=30,
        )

        if response.status_code != 200:
            print(f"  [llm_client] Groq failed (Status {response.status_code}) on {label}.")
            return None

        data = response.json()

        # FIX: guard missing/empty choices before indexing
        choices = data.get("choices")
        if not choices:
            print(f"  [llm_client] Groq: no 'choices' in response for {label}.")
            return None

        content = choices[0]["message"]["content"]

        # FIX: guard null content (some models return content=null)
        if not content:
            print(f"  [llm_client] Groq: null content for {label}.")
            return None

        return json.loads(content)

    except requests.exceptions.RequestException as e:
        print(f"  [llm_client] Groq request error for {label}: {e}")
        return None
    except json.JSONDecodeError:
        print(f"  [llm_client] Groq JSON parse failed for {label}.")
        return None
    except Exception as e:
        print(f"  [llm_client] Groq unexpected error for {label}: {e}")
        return None


# ── Gemini backend ────────────────────────────────────────────────────────────

def _call_gemini(system: str, user: str, model_name: str, label: str) -> dict | None:
    """
    Call Google Gemini via direct REST. Returns parsed dict on success, None on failure.
    Never raises — all exceptions are caught and logged.
    """
    gemini_key = _gemini_key()
    if not gemini_key:
        print(f"  [llm_client] Gemini API key missing for {label}.")
        return None

    # Pass the key via header, not the URL query string — query params leak into
    # proxy/server access logs.
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model_name}:generateContent"
    )
    headers = {"Content-Type": "application/json", "x-goog-api-key": gemini_key}
    payload = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents":           [{"parts": [{"text": user}]}],
        "generationConfig": {
            "response_mime_type": "application/json",
            "temperature":        0.3,
        },
    }

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=30)

        if response.status_code != 200:
            print(f"  [llm_client] Gemini failed (Status {response.status_code}) on {label}.")
            return None

        resp_json = response.json()

        # FIX: guard missing/empty candidates
        candidates = resp_json.get("candidates")
        if not candidates:
            print(f"  [llm_client] Gemini returned empty candidates for {label}.")
            return None

        # FIX: guard missing content parts
        try:
            content = candidates[0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError):
            print(f"  [llm_client] Gemini unexpected response structure for {label}.")
            return None

        # FIX: guard null/empty content
        if not content:
            print(f"  [llm_client] Gemini: null/empty content for {label}.")
            return None

        # FIX: validate rebuttal field isn't the schema placeholder text
        parsed = json.loads(content)
        if isinstance(parsed, dict):
            rebuttal = parsed.get("rebuttal", "")
            if rebuttal and len(rebuttal.strip()) < 20:
                print(f"  [llm_client] Gemini: rebuttal content looks like placeholder for {label} — treating as failure.")
                return None

        return parsed

    except requests.exceptions.RequestException as e:
        print(f"  [llm_client] Gemini request error for {label}: {e}")
        return None
    except json.JSONDecodeError:
        print(f"  [llm_client] Gemini JSON parse failed for {label}.")
        return None
    except Exception as e:
        print(f"  [llm_client] Gemini unexpected error for {label}: {e}")
        return None


# ── Public API ────────────────────────────────────────────────────────────────

def call_llm(system: str, user: str, model_config: dict, label: str) -> dict:
    """
    Public entrypoint used by all agents.

    model_config must contain:
      "provider": "groq" | "gemini"
      "model":    model name string

    Routing:
      1. Call primary provider.
      2. On failure, sleep 5s then call the other provider once.
      3. On total failure, return SAFE_FALLBACK_VERDICT.

    Args:
        system:       System-prompt string.
        user:         User-turn prompt string.
        model_config: Dict with "provider" and "model" keys.
        label:        Human-readable label for logging (e.g. "Bear-R1").

    Returns:
        Parsed JSON dict, or SAFE_FALLBACK_VERDICT on total failure.
    """
    provider   = model_config.get("provider", "groq")
    model_name = model_config.get("model", "llama-3.1-8b-instant")

    # ── Primary: Groq ─────────────────────────────────────────────────────────
    if provider == "groq":
        result = _call_groq(system, user, model_name, label)
        if isinstance(result, dict) and not result.get("is_fallback"):
            return result

        print(f"  [llm_client] Groq failed for {label}. Sleeping 5s, then falling back to Gemini...")
        time.sleep(5)
        fallback = _call_gemini(system, user, _GEMINI_FALLBACK_MODEL, f"{label}-Fallback")
        if isinstance(fallback, dict) and not fallback.get("is_fallback"):
            return fallback

        return {**SAFE_FALLBACK_VERDICT, "agent": label}

    # ── Primary: Gemini ───────────────────────────────────────────────────────
    elif provider == "gemini":
        result = _call_gemini(system, user, model_name, label)
        if isinstance(result, dict) and not result.get("is_fallback"):
            return result

        print(f"  [llm_client] Gemini failed for {label}. Sleeping 5s, then falling back to Groq...")
        time.sleep(5)
        fallback = _call_groq(system, user, _GROQ_FALLBACK_MODEL, f"{label}-Fallback")
        if isinstance(fallback, dict) and not fallback.get("is_fallback"):
            return fallback

        return {**SAFE_FALLBACK_VERDICT, "agent": label}

    # ── Unknown provider ──────────────────────────────────────────────────────
    print(f"  [llm_client] Unknown provider '{provider}' for {label}.")
    return {**SAFE_FALLBACK_VERDICT, "agent": label}
