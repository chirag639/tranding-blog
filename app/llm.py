"""LLM providers with automatic fallback.

Set any of these as GitHub Secrets; the agent tries them in this order and moves
to the next one if a provider fails or runs out of free quota:

  GEMINI_API_KEY      (Google AI Studio - free tier)          model: GEMINI_MODEL (optional)
  GROQ_API_KEY        (console.groq.com - free tier)          model: GROQ_MODEL (optional)
  OPENROUTER_API_KEY  (openrouter.ai - has free models)       model: OPENROUTER_MODEL
  ANTHROPIC_API_KEY   (Claude API - paid, best quality)       model: ANTHROPIC_MODEL
  LLM_BASE_URL + LLM_API_KEY + LLM_MODEL  (any OpenAI-compatible API)

LLM_ORDER (optional) e.g. "anthropic,gemini,groq" changes the order.
MOCK_LLM=1 uses a fake writer for offline testing.
"""
import os
import re
import time

import requests

from .common import log

TIMEOUT = 180


class LLMError(Exception):
    pass


_working = {}  # provider -> model that worked last time (skips dead models next run)

# Preferred models, newest first. If all are gone, the agent asks the provider which models exist.
CANDIDATES = {
    "gemini": ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-flash-latest"],
    "groq": ["openai/gpt-oss-120b", "openai/gpt-oss-20b"],
    "xai": ["grok-4-1-fast-non-reasoning", "grok-4-1-fast"],
    "openrouter": ["openai/gpt-oss-120b:free", "openai/gpt-oss-20b:free"],
    "anthropic": ["claude-haiku-5-5", "claude-sonnet-5-5"],
}
ENV_MODEL = {"xai": "XAI_MODEL", "gemini": "GEMINI_MODEL", "groq": "GROQ_MODEL", "openrouter": "OPENROUTER_MODEL",
             "anthropic": "ANTHROPIC_MODEL", "custom": "LLM_MODEL"}


class ModelGone(LLMError):
    """The model name does not exist (any more) — try the next model."""


def _check(r):
    if r.status_code == 200:
        return
    body = r.text[:300]
    if r.status_code == 404 or (r.status_code == 400 and any(w in body.lower() for w in (
            "not found", "decommissioned", "does not exist", "not supported", "no longer", "invalid model", "model_not_found"))):
        raise ModelGone(f"{r.status_code}: {body}")
    raise LLMError(f"{r.status_code}: {body}")


def _openai_compatible(base_url, key, model, system, prompt, extra_headers=None):
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    headers.update(extra_headers or {})
    r = requests.post(f"{base_url.rstrip('/')}/chat/completions", headers=headers, timeout=TIMEOUT, json={
        "model": model,
        "temperature": 0.7,
        "max_tokens": 16000,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
    })
    _check(r)
    return r.json()["choices"][0]["message"].get("content") or ""


def _list_openai_models(base_url, key):
    r = requests.get(f"{base_url.rstrip('/')}/models", headers={"Authorization": f"Bearer {key}"}, timeout=30)
    r.raise_for_status()
    return [m["id"] for m in r.json().get("data", [])]


def _gemini_call(model, system, prompt):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    r = requests.post(url, headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]}, timeout=TIMEOUT, json={
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.7, "maxOutputTokens": 16000},
    })
    _check(r)
    cand = (r.json().get("candidates") or [{}])[0]
    parts = (cand.get("content") or {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def _gemini_discover():
    r = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                     headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]}, params={"pageSize": 200}, timeout=30)
    r.raise_for_status()
    names = [m["name"].split("/")[-1] for m in r.json().get("models", [])
             if "generateContent" in m.get("supportedGenerationMethods", [])]
    good = [n for n in names if "flash" in n and not any(x in n for x in ("image", "tts", "audio", "live", "embed", "preview", "exp"))]
    return sorted(good, key=lambda n: ("lite" in n, [-int(x) for x in re.findall(r"\d+", n)][:2]))


def _groq_call(model, system, prompt):
    return _openai_compatible("https://api.groq.com/openai/v1", os.environ["GROQ_API_KEY"], model, system, prompt)


def _groq_discover():
    ids = _list_openai_models("https://api.groq.com/openai/v1", os.environ["GROQ_API_KEY"])
    bad = ("whisper", "tts", "guard", "embed", "vision", "orpheus", "prompt-guard", "compound")
    return sorted([i for i in ids if not any(b in i for b in bad)], key=lambda i: ("120b" not in i, "gpt-oss" not in i, i))


def _xai_call(model, system, prompt):
    return _openai_compatible("https://api.x.ai/v1", os.environ["XAI_API_KEY"], model, system, prompt)


def _xai_discover():
    ids = _list_openai_models("https://api.x.ai/v1", os.environ["XAI_API_KEY"])
    bad = ("image", "imagine", "vision", "video", "voice", "tts", "stt", "embed", "audio")
    ids = [i for i in ids if i.startswith("grok") and not any(b in i for b in bad)]
    # cheap + fast first, then newest version
    return sorted(ids, key=lambda i: ("fast" not in i, "non-reasoning" not in i,
                                      [-int(x) for x in re.findall(r"\d+", i)][:3]))


def _openrouter_call(model, system, prompt):
    return _openai_compatible("https://openrouter.ai/api/v1", os.environ["OPENROUTER_API_KEY"], model, system, prompt,
                              {"X-Title": "Trending Blog Agent"})


def _openrouter_discover():
    ids = _list_openai_models("https://openrouter.ai/api/v1", os.environ["OPENROUTER_API_KEY"])
    return [i for i in ids if i.endswith(":free")][:8]


def _custom_call(model, system, prompt):
    return _openai_compatible(os.environ["LLM_BASE_URL"], os.environ["LLM_API_KEY"], model, system, prompt)


def _anthropic_call(model, system, prompt):
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=TIMEOUT, headers={
        "x-api-key": os.environ["ANTHROPIC_API_KEY"],
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }, json={"model": model, "max_tokens": 8000, "system": system, "messages": [{"role": "user", "content": prompt}]})
    _check(r)
    return "".join(b.get("text", "") for b in r.json()["content"])


def _with_models(provider, call, discover=None):
    """Try the configured / last-working / preferred models; on 'model not found' move on, then auto-discover."""
    def run(system, prompt):
        tried = []
        order = [os.getenv(ENV_MODEL[provider]), _working.get(provider)] + CANDIDATES.get(provider, [])
        for phase in ("known", "discover"):
            if phase == "discover":
                if not discover:
                    break
                try:
                    order = discover()
                    log(f"  {provider}: उपलब्ध मॉडल खोजे — {', '.join(order[:4])}")
                except Exception as e:
                    log(f"  {provider}: मॉडल लिस्ट नहीं मिली ({str(e)[:80]})")
                    break
            for m in order:
                if not m or m in tried:
                    continue
                tried.append(m)
                try:
                    text = call(m, system, prompt)
                    _working[provider] = m
                    log(f"  ✓ {provider} मॉडल: {m}")
                    return text
                except ModelGone:
                    log(f"  {provider}: मॉडल '{m}' बंद है, अगला आज़मा रहा है…")
        raise LLMError(f"{provider}: कोई चालू मॉडल नहीं मिला (आज़माए: {', '.join(tried[:6])})")
    return run


PROVIDERS = {
    "xai": ("XAI_API_KEY", _with_models("xai", _xai_call, _xai_discover)),
    "gemini": ("GEMINI_API_KEY", _with_models("gemini", _gemini_call, _gemini_discover)),
    "groq": ("GROQ_API_KEY", _with_models("groq", _groq_call, _groq_discover)),
    "openrouter": ("OPENROUTER_API_KEY", _with_models("openrouter", _openrouter_call, _openrouter_discover)),
    "anthropic": ("ANTHROPIC_API_KEY", _with_models("anthropic", _anthropic_call)),
    "custom": ("LLM_API_KEY", lambda system, prompt: _custom_call(os.environ["LLM_MODEL"], system, prompt)),
}


def _clean_env():
    """Keys pasted into Render often carry a space or newline — that breaks the HTTP header. Strip them."""
    for var in ("XAI_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY",
                "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "XAI_MODEL", "GEMINI_MODEL", "GROQ_MODEL"):
        v = os.environ.get(var)
        if v is not None:
            v = v.strip().strip('"').strip("'").strip()
            if v.lower().startswith("bearer "):
                v = v[7:].strip()
            if "=" in v and v.split("=", 1)[0].strip().upper() == var:   # pasted "XAI_API_KEY=xai-..."
                v = v.split("=", 1)[1].strip()
            os.environ[var] = v


def available() -> list[str]:
    _clean_env()
    if os.getenv("MOCK_LLM") == "1":
        return ["mock"]
    order = [p.strip() for p in os.getenv("LLM_ORDER", "xai,gemini,groq,openrouter,anthropic,custom").split(",")]
    # a provider whose key was added later but is missing from a saved order goes first
    missing = [p for p in PROVIDERS if p not in order]
    return [p for p in missing + order if p in PROVIDERS and os.getenv(PROVIDERS[p][0])]


def check_all():
    """Tiny test call to every configured provider — for the dashboard's 'AI चेक' button."""
    out = {}
    for name in available():
        if name == "mock":
            return {"mock": {"ok": True, "model": "mock"}}
        try:
            text = PROVIDERS[name][1]("Reply with one word.", "Say OK")
            out[name] = {"ok": bool(text.strip()), "model": _working.get(name, os.getenv(ENV_MODEL.get(name, ""), "")),
                         "reply": text.strip()[:40]}
        except Exception as e:
            out[name] = {"ok": False, "error": str(e)[:300]}
    return out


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
                if "429" in str(e) or "quota" in str(e).lower() or "कोई चालू मॉडल" in str(e):
                    break  # out of quota -> next provider immediately
                time.sleep(5)
    raise LLMError(" | ".join(errors))
