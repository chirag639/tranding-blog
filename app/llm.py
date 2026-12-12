"""LLM providers with automatic fallback.

Set any of these as GitHub Secrets; the agent tries them in this order and moves
to the next one if a provider fails or runs out of free quota:

  GEMINI_API_KEY      (Google AI Studio - free tier)          model: GEMINI_MODEL
  GROQ_API_KEY        (console.groq.com - free tier)          model: GROQ_MODEL
  OPENROUTER_API_KEY  (openrouter.ai - has free models)       model: OPENROUTER_MODEL
  ANTHROPIC_API_KEY   (Claude API - paid, best quality)       model: ANTHROPIC_MODEL
  LLM_BASE_URL + LLM_API_KEY + LLM_MODEL  (any OpenAI-compatible API)

LLM_ORDER (optional) e.g. "anthropic,gemini,groq" changes the order.
MOCK_LLM=1 uses a fake writer for offline testing.
"""
import os
import time

import requests

from .common import log

TIMEOUT = 180


class LLMError(Exception):
    pass


def _openai_compatible(base_url, key, model, system, prompt, extra_headers=None):
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    headers.update(extra_headers or {})
    r = requests.post(f"{base_url.rstrip('/')}/chat/completions", headers=headers, timeout=TIMEOUT, json={
        "model": model,
        "temperature": 0.7,
        "max_tokens": 8000,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
    })
    if r.status_code != 200:
        raise LLMError(f"{r.status_code}: {r.text[:300]}")
    return r.json()["choices"][0]["message"]["content"]


def _gemini(system, prompt):
    key = os.environ["GEMINI_API_KEY"]
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    r = requests.post(url, headers={"x-goog-api-key": key}, timeout=TIMEOUT, json={
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.7, "maxOutputTokens": 12000},
    })
    if r.status_code != 200:
        raise LLMError(f"{r.status_code}: {r.text[:300]}")
    parts = r.json()["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def _groq(system, prompt):
    return _openai_compatible("https://api.groq.com/openai/v1", os.environ["GROQ_API_KEY"],
                              os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"), system, prompt)


def _openrouter(system, prompt):
    return _openai_compatible("https://openrouter.ai/api/v1", os.environ["OPENROUTER_API_KEY"],
                              os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"),
                              system, prompt, {"X-Title": "Trending Blog Agent"})


def _custom(system, prompt):
    return _openai_compatible(os.environ["LLM_BASE_URL"], os.environ["LLM_API_KEY"],
                              os.environ["LLM_MODEL"], system, prompt)


def _anthropic(system, prompt):
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=TIMEOUT, headers={
        "x-api-key": os.environ["ANTHROPIC_API_KEY"],
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }, json={
        "model": os.getenv("ANTHROPIC_MODEL", "claude-haiku-5-5"),
        "max_tokens": 8000,
        "system": system,
        "messages": [{"role": "user", "content": prompt}],
    })
    if r.status_code != 200:
        raise LLMError(f"{r.status_code}: {r.text[:300]}")
    return "".join(b.get("text", "") for b in r.json()["content"])


PROVIDERS = {
    "gemini": ("GEMINI_API_KEY", _gemini),
    "groq": ("GROQ_API_KEY", _groq),
    "openrouter": ("OPENROUTER_API_KEY", _openrouter),
    "anthropic": ("ANTHROPIC_API_KEY", _anthropic),
    "custom": ("LLM_API_KEY", _custom),
}


def available() -> list[str]:
    if os.getenv("MOCK_LLM") == "1":
        return ["mock"]
    order = [p.strip() for p in os.getenv("LLM_ORDER", "gemini,groq,openrouter,anthropic,custom").split(",")]
    return [p for p in order if p in PROVIDERS and os.getenv(PROVIDERS[p][0])]


def complete(system: str, prompt: str) -> tuple[str, str]:
    """Return (text, provider_name). Tries every configured provider, 2 attempts each."""
    names = available()
    if not names:
        raise LLMError("No LLM API key configured. Add GEMINI_API_KEY or GROQ_API_KEY as a GitHub secret.")
    if names == ["mock"]:
        from .mock import mock_article
        return mock_article(prompt), "mock"
    errors = []
    for name in names:
        fn = PROVIDERS[name][1]
        log(f"🤖 {name} AI से लिखवा रहा है…")
        for attempt in range(2):
            try:
                text = fn(system, prompt)
                if text and len(text) > 500:
                    return text, name
                raise LLMError("empty response")
            except Exception as e:
                errors.append(f"{name}#{attempt + 1}: {e}")
                log(f"  LLM {name} failed: {str(e)[:200]}")
                if "429" in str(e) or "quota" in str(e).lower():
                    break  # out of quota -> next provider immediately
                time.sleep(5)
    raise LLMError(" | ".join(errors))
