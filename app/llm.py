"""LLM providers with automatic fallback.

Set any of these as GitHub Secrets; the agent tries them in this order and moves
to the next one if a provider fails or runs out of free quota:

  GROQ_API_KEY        (console.groq.com - free tier)          model: GROQ_MODEL (optional)
  GEMINI_API_KEY      (Google AI Studio - free tier)          model: GEMINI_MODEL (optional)
  MISTRAL_API_KEY     (console.mistral.ai - free mode)        model: MISTRAL_MODEL (optional)
  CEREBRAS_API_KEY    (cloud.cerebras.ai - trial credit)      model: CEREBRAS_MODEL (optional)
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

TIMEOUT = 120


class LLMError(Exception):
    pass


_working = {}  # provider -> model that worked last time (skips dead models next run)

# Preferred models, newest first. If all are gone, the agent asks the provider which models exist.
CANDIDATES = {
    "gemini": ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-flash-latest"],
    # Only gpt-oss-120b writes full-length articles on Groq's free tier: qwen allows 1,000 output tokens/minute
    # and gpt-oss-20b stops at ~450 words, so trying them only burned the minute's quota.
    "groq": ["openai/gpt-oss-120b"],
    "mistral": ["mistral-medium-latest", "mistral-small-latest"],
    "cerebras": ["gpt-oss-120b", "qwen-3.8-27b"],
    "xai": ["grok-4-1-fast-non-reasoning", "grok-4-1-fast"],
    "openrouter": ["openai/gpt-oss-120b:free", "openai/gpt-oss-20b:free"],
    "anthropic": ["claude-haiku-5-5", "claude-sonnet-5-5"],
}
ENV_MODEL = {"xai": "XAI_MODEL", "gemini": "GEMINI_MODEL", "groq": "GROQ_MODEL", "openrouter": "OPENROUTER_MODEL",
             "anthropic": "ANTHROPIC_MODEL", "custom": "LLM_MODEL", "mistral": "MISTRAL_MODEL",
             "cerebras": "CEREBRAS_MODEL"}
# free-tier tokens-per-minute per model (request must fit inside it)
TPM = {"groq": 8000}
DEFAULT_ORDER = "groq,gemini,mistral,openrouter,cerebras,custom,anthropic,xai"


class ModelGone(LLMError):
    """The model name does not exist (any more) — try the next model."""


class RateLimited(LLMError):
    """429 / quota. wait = seconds to wait; daily = quota for the day is gone."""
    def __init__(self, msg, wait=60.0, daily=False):
        super().__init__(msg)
        self.wait, self.daily = wait, daily


class TooLarge(LLMError):
    """413 / request bigger than the per-minute token limit."""


def _retry_after(r, body):
    m = re.search(r"(?:try again in|retry in)\s*(?:(\d+)m)?\s*([\d.]+)\s*s", body, re.I)
    if m:
        return int(m.group(1) or 0) * 60 + float(m.group(2))
    m = re.search(r'"retryDelay":\s*"(\d+)', body)
    if m:
        return float(m.group(1))
    try:
        return float(r.headers.get("retry-after", 60))
    except (TypeError, ValueError):
        return 60.0


def _short(body):
    m = re.search(r'"message"\s*:\s*"([^"]{10,})', body)
    return (m.group(1) if m else body)[:220]


def _check(r):
    if r.status_code == 200:
        return
    full = r.text or ""
    body = full[:300]
    low = full.lower()
    if r.status_code == 413 or "request too large" in low or "reduce your message size" in low:
        raise TooLarge(f"{r.status_code}: {_short(full)}")
    if r.status_code == 429 or "resource_exhausted" in low or "rate limit" in low:
        daily = any(w in full for w in ("PerDay", "per day", "TPD", "RPD", "tokens per day", "requests per day",
                                        "free_tier_requests", "billing details"))
        wait = _retry_after(r, full)
        raise RateLimited(f"{r.status_code}: {_short(full)}", wait=wait, daily=daily or wait > 600)
    if r.status_code == 404 or (r.status_code == 400 and any(w in body.lower() for w in (
            "not found", "decommissioned", "does not exist", "not supported", "no longer", "invalid model", "model_not_found"))):
        raise ModelGone(f"{r.status_code}: {body}")
    raise LLMError(f"{r.status_code}: {body}")


def _strip_think(text):
    return re.sub(r"<think>.*?</think>\s*", "", text or "", flags=re.S).strip()


def _openai_compatible(base_url, key, model, system, prompt, extra_headers=None, max_tokens=8000, extra=None):
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    headers.update(extra_headers or {})
    payload = {
        "model": model,
        "temperature": 0.4,
        "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
    }
    url = f"{base_url.rstrip('/')}/chat/completions"
    r = requests.post(url, headers=headers, timeout=TIMEOUT, json={**payload, **(extra or {})})
    if extra and r.status_code == 400 and any(k in r.text for k in extra):   # provider doesn't know the extra option
        r = requests.post(url, headers=headers, timeout=TIMEOUT, json=payload)
    _check(r)
    return _strip_think(r.json()["choices"][0]["message"].get("content") or "")


def _est_tokens(*texts):
    return int(sum(len(t) for t in texts) / 3.2) + 50


def _budget(provider, system, prompt, cap=8000):
    """max_tokens that keeps the whole request inside the free per-minute limit."""
    if provider not in TPM:
        return cap
    return max(1500, min(cap, TPM[provider] - _est_tokens(system, prompt) - 300))


def _reasoning(model):
    if "gpt-oss" in model:
        return {"reasoning_effort": "low"}
    if "qwen" in model:
        return {"reasoning_effort": "none"}
    return None


def _list_openai_models(base_url, key):
    r = requests.get(f"{base_url.rstrip('/')}/models", headers={"Authorization": f"Bearer {key}"}, timeout=30)
    r.raise_for_status()
    return [m["id"] for m in r.json().get("data", [])]


def _gemini_call(model, system, prompt):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    r = requests.post(url, headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]}, timeout=TIMEOUT, json={
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.4, "maxOutputTokens": 16000},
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
    # Groq's free tier counts prompt + max_tokens against 8,000 tokens per minute. A long research prompt left
    # too little room for the article, so trim the research until at least ~4,500 tokens are free for writing.
    for _ in range(3):
        if _budget("groq", system, prompt) >= 4500 or len(prompt) < 4000:
            break
        prompt = _shrink(prompt)
    go = lambda mt: _openai_compatible("https://api.groq.com/openai/v1", os.environ["GROQ_API_KEY"], model, system,
                                       prompt, max_tokens=mt, extra=_reasoning(model))
    return go(_budget("groq", system, prompt, cap=7000))


def _mistral_call(model, system, prompt):
    return _openai_compatible("https://api.mistral.ai/v1", os.environ["MISTRAL_API_KEY"], model, system, prompt)


def _cerebras_call(model, system, prompt):
    return _openai_compatible("https://api.cerebras.ai/v1", os.environ["CEREBRAS_API_KEY"], model, system, prompt,
                              extra=_reasoning(model))


def _groq_discover():
    ids = _list_openai_models("https://api.groq.com/openai/v1", os.environ["GROQ_API_KEY"])
    bad = ("whisper", "tts", "guard", "embed", "vision", "orpheus", "prompt-guard", "compound", "safeguard")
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
                              {"X-Title": "Trending Blog Agent"}, extra=_reasoning(model))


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


_cool = {}  # "provider/model" -> unix time until which it is rate-limited
_NO_WAIT = {"on": False}  # the dashboard's quick check must not sit and wait


def cooling(provider, model):
    return _cool.get(f"{provider}/{model}", 0) > time.time()


def _with_models(provider, call, discover=None):
    """Try models in order. 'Model not found' -> next. Rate limit -> wait a little or use the next model
    (each model has its own free quota). Daily quota gone -> skip that model for some hours."""
    def attempt(m, system, prompt):
        for _ in range(3):
            try:
                return call(m, system, prompt)
            except TooLarge:
                if len(prompt) < 4000:
                    raise
                prompt = _shrink(prompt)
                log(f"  {provider}/{m}: रिक्वेस्ट बड़ी थी, रिसर्च छोटी करके दोबारा…")
        return call(m, system, prompt)

    def run(system, prompt):
        tried, waits = [], {}
        order = [os.getenv(ENV_MODEL[provider]), _working.get(provider)] + CANDIDATES.get(provider, [])
        for phase in ("known", "discover"):
            if phase == "discover":
                if not discover or waits:   # models exist, they are only rate-limited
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
                if cooling(provider, m):
                    waits[m] = _cool[f"{provider}/{m}"] - time.time()
                    continue
                try:
                    text = attempt(m, system, prompt)
                    _working[provider] = m
                    log(f"  ✓ {provider} मॉडल: {m}")
                    return text
                except ModelGone:
                    log(f"  {provider}: मॉडल '{m}' बंद है, अगला आज़मा रहा है…")
                except RateLimited as e:
                    if e.daily:
                        _cool[f"{provider}/{m}"] = time.time() + 3 * 3600
                        waits[m] = 3 * 3600
                        log(f"  ⏳ {provider}/{m}: आज की फ्री लिमिट खत्म — 3 घंटे के लिए छोड़ा, अगला मॉडल…")
                        continue
                    if "per minute" in str(e).lower() or "TPM" in str(e):
                        # Groq's hint is when *some* tokens free up, not enough for a whole article: wait the minute out
                        e.wait = max(e.wait, 62)
                    if e.wait <= 70 and not _NO_WAIT["on"]:
                        log(f"  ⏳ {provider}/{m}: प्रति-मिनट लिमिट, {e.wait:.0f} सेकंड रुककर दोबारा…")
                        time.sleep(e.wait + 1)
                        try:
                            text = attempt(m, system, prompt)
                            _working[provider] = m
                            log(f"  ✓ {provider} मॉडल: {m}")
                            return text
                        except RateLimited as e2:
                            e = e2
                    _cool[f"{provider}/{m}"] = time.time() + min(e.wait, 3600) + 1
                    waits[m] = min(e.wait, 3600)
                    log(f"  ⏳ {provider}/{m}: लिमिट ({e.wait:.0f}s) — अगला मॉडल आज़मा रहा है…")
                except LLMError as e:   # after RateLimited, which is a kind of LLMError
                    if not str(e)[:3] in ("500", "502", "503", "504"):
                        raise
                    log(f"  {provider}/{m}: सर्वर अभी व्यस्त ({str(e)[:3]}), अगला मॉडल आज़मा रहा है…")
                    _cool[f"{provider}/{m}"] = time.time() + 300
        # every model is only briefly limited -> wait for the first one and retry once
        short = {} if _NO_WAIT["on"] else {m: w for m, w in waits.items() if w <= 75}
        if short:
            m = min(short, key=short.get)
            log(f"  ⏳ {provider}: सब मॉडल लिमिट पर — {short[m]:.0f} सेकंड रुककर {m} से दोबारा…")
            time.sleep(short[m] + 2)
            _cool.pop(f"{provider}/{m}", None)
            try:
                text = attempt(m, system, prompt)
                _working[provider] = m
                log(f"  ✓ {provider} मॉडल: {m}")
                return text
            except RateLimited as e:
                _cool[f"{provider}/{m}"] = time.time() + (3 * 3600 if e.daily else min(e.wait, 3600))
        if waits:
            raise RateLimited(f"{provider}: सभी मॉडल की फ्री लिमिट अभी भरी है ({', '.join(list(waits)[:4])})",
                              wait=min(waits.values()), daily=True)
        raise LLMError(f"{provider}: कोई चालू मॉडल नहीं मिला (आज़माए: {', '.join(tried[:6])})")
    return run


def _shrink(prompt):
    """Cut the research part of the prompt (the long '=== Full article' blocks) roughly in half."""
    def cut(m):
        body = m.group(2)
        return m.group(1) + body[: max(400, len(body) // 2)] + "\n"
    return re.sub(r"(=== Full article:[^\n]*===\n)(.*?)(?=\n===|\nWrite the article)", cut, prompt, flags=re.S)


PROVIDERS = {
    "xai": ("XAI_API_KEY", _with_models("xai", _xai_call, _xai_discover)),
    "gemini": ("GEMINI_API_KEY", _with_models("gemini", _gemini_call, _gemini_discover)),
    "groq": ("GROQ_API_KEY", _with_models("groq", _groq_call)),
    "mistral": ("MISTRAL_API_KEY", _with_models("mistral", _mistral_call)),
    "cerebras": ("CEREBRAS_API_KEY", _with_models("cerebras", _cerebras_call)),
    "openrouter": ("OPENROUTER_API_KEY", _with_models("openrouter", _openrouter_call, _openrouter_discover)),
    "anthropic": ("ANTHROPIC_API_KEY", _with_models("anthropic", _anthropic_call)),
    "custom": ("LLM_API_KEY", lambda system, prompt: _custom_call(os.environ["LLM_MODEL"], system, prompt)),
}


def _clean_env():
    """Keys pasted into Render often carry a space or newline — that breaks the HTTP header. Strip them."""
    for var in ("XAI_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY",
                "MISTRAL_API_KEY", "CEREBRAS_API_KEY", "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "XAI_MODEL",
                "GEMINI_MODEL", "GROQ_MODEL", "MISTRAL_MODEL", "CEREBRAS_MODEL"):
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
    saved = (os.getenv("LLM_ORDER") or "").replace(" ", "")
    if saved in ("", "xai,gemini,groq,openrouter,anthropic,custom", "gemini,groq,openrouter,anthropic,custom"):
        saved = DEFAULT_ORDER
    order = saved.split(",")
    # providers missing from a saved order go after it, in the default (free first, paid last) order
    order += [p for p in DEFAULT_ORDER.split(",") if p not in order]
    return [p for p in order if p in PROVIDERS and os.getenv(PROVIDERS[p][0])]


def check_all():
    """Tiny test call to every configured provider — for the dashboard's 'AI चेक' button."""
    out = {}
    _NO_WAIT["on"] = True
    try:
        return _check_all(out)
    finally:
        _NO_WAIT["on"] = False


def _check_all(out):
    for name in available():
        if name == "mock":
            return {"mock": {"ok": True, "model": "mock"}}
        try:
            text = PROVIDERS[name][1]("Reply with one word.", "Say OK")
            out[name] = {"ok": bool(text.strip()), "model": _working.get(name, os.getenv(ENV_MODEL.get(name, ""), "")),
                         "reply": text.strip()[:40]}
        except Exception as e:
            out[name] = {"ok": False, "error": redact(str(e))[:300]}
    return out


_SECRET = re.compile(r"(Bearer\s+|key=|api[_-]?key[\"':=\s]+)[A-Za-z0-9_\-\.]{12,}|\b(?:xai|gsk|sk|AIza)[-_A-Za-z0-9]{16,}")


def redact(text: str) -> str:
    """Hide API keys that some error messages echo back."""
    return _SECRET.sub(lambda m: (m.group(1) or "") + "***", text or "")


def complete(system: str, prompt: str, min_len: int = 500) -> tuple[str, str]:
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
                if text and len(text) > min_len:
                    return text, name
                raise LLMError("empty response")
            except Exception as e:
                errors.append(f"{name}: {redact(str(e))[:160]}")
                log(f"  LLM {name} failed: {redact(str(e))[:200]}")
                if isinstance(e, RateLimited) or "429" in str(e) or "quota" in str(e).lower() or "कोई चालू मॉडल" in str(e):
                    break  # out of quota -> next provider immediately
                time.sleep(5)
    raise LLMError(" | ".join(errors))
