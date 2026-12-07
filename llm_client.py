"""Universal zero-dependency LLM HTTP client for Vector.

Supports local servers (Ollama, LM Studio, llama.cpp, vLLM, LocalAI) and cloud APIs
(OpenAI, Google Gemini, Anthropic Claude, Groq, OpenRouter, DeepSeek, or any
OpenAI-compatible endpoint) using only Python's standard library.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional


class LLMRequestError(RuntimeError):
    """Raised when an LLM endpoint cannot be reached or returns an error."""


# Provider presets shown in Settings and used for URL/model/env-var defaults.
LLM_PROVIDERS: Dict[str, Dict[str, Any]] = {
    "ollama": {
        "label": "Ollama (Local)",
        "api_type": "ollama",
        "default_url": "http://localhost:11434/api/chat",
        "default_model": "llama3.2",
        "needs_key": False,
        "env_var": "",
    },
    "lmstudio": {
        "label": "LM Studio / Local",
        "api_type": "openai_compat",
        "default_url": "http://localhost:1234/v1/chat/completions",
        "default_model": "local-model",
        "needs_key": False,
        "env_var": "",
    },
    "openai": {
        "label": "OpenAI",
        "api_type": "openai_compat",
        "default_url": "https://api.openai.com/v1/chat/completions",
        "default_model": "gpt-4o-mini",
        "needs_key": True,
        "env_var": "OPENAI_API_KEY",
    },
    "gemini": {
        "label": "Google Gemini",
        "api_type": "gemini",
        "default_url": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        "default_model": "gemini-2.5-flash",
        "needs_key": True,
        "env_var": "GEMINI_API_KEY",
    },
    "anthropic": {
        "label": "Anthropic Claude",
        "api_type": "anthropic",
        "default_url": "https://api.anthropic.com/v1/messages",
        "default_model": "claude-3-5-haiku-latest",
        "needs_key": True,
        "env_var": "ANTHROPIC_API_KEY",
    },
    "groq": {
        "label": "Groq",
        "api_type": "openai_compat",
        "default_url": "https://api.groq.com/openai/v1/chat/completions",
        "default_model": "llama-3.3-70b-versatile",
        "needs_key": True,
        "env_var": "GROQ_API_KEY",
    },
    "openrouter": {
        "label": "OpenRouter",
        "api_type": "openai_compat",
        "default_url": "https://openrouter.ai/api/v1/chat/completions",
        "default_model": "openai/gpt-4o-mini",
        "needs_key": True,
        "env_var": "OPENROUTER_API_KEY",
    },
    "deepseek": {
        "label": "DeepSeek",
        "api_type": "openai_compat",
        "default_url": "https://api.deepseek.com/chat/completions",
        "default_model": "deepseek-chat",
        "needs_key": True,
        "env_var": "DEEPSEEK_API_KEY",
    },
    "openai_compat": {
        "label": "Custom OpenAI API",
        "api_type": "openai_compat",
        "default_url": "http://localhost:8000/v1/chat/completions",
        "default_model": "default",
        "needs_key": False,
        "env_var": "OPENAI_API_KEY",
    },
}


def get_provider_label(provider: str) -> str:
    key = (provider or "ollama").strip().lower()
    info = LLM_PROVIDERS.get(key)
    if info:
        return str(info["label"])
    return key or "LLM"


_REAL_URLOPEN = urllib.request.urlopen
_MAX_LLM_RESPONSE_BYTES = 4 * 1024 * 1024
_MAX_LLM_ERROR_BYTES = 4096
_MAX_PROBE_RESPONSE_BYTES = 1 * 1024 * 1024


def _sanitize_url_for_log(url: str) -> str:
    """Strip query parameters (e.g. ?key=...) and embedded userinfo credentials from URLs."""
    try:
        p = urllib.parse.urlparse(url)
        host = p.hostname or ""
        port = f":{p.port}" if p.port else ""
        return f"{p.scheme}://{host}{port}{p.path}"
    except Exception:
        return "[REDACTED_URL]"


def _redact_secret(text: str, api_key: str) -> str:
    """Redact raw and URL-encoded forms of api_key plus ?key= query secrets from error text."""
    out = str(text or "")
    if api_key:
        out = out.replace(api_key, "[REDACTED]")
        enc = urllib.parse.quote(api_key, safe="")
        if enc and enc != api_key:
            out = out.replace(enc, "[REDACTED]")
    return out


class _NoCredentialLeakRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Strip Authorization / API key headers on cross-origin or HTTPS-downgrade redirects."""

    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old_p = urllib.parse.urlparse(req.full_url)
        next_url = urllib.parse.urljoin(req.full_url, newurl)
        new_p = urllib.parse.urlparse(next_url)
        if new_p.scheme.lower() not in ("http", "https"):
            raise urllib.error.URLError("Blocked redirect to non-HTTP scheme.")
        if old_p.scheme.lower() == "https" and new_p.scheme.lower() != "https":
            raise urllib.error.URLError("Blocked HTTPS-to-HTTP redirect on LLM request.")
        new_req = super().redirect_request(req, fp, code, msg, headers, next_url)
        if new_req is not None:
            same_origin = (
                old_p.scheme.lower() == new_p.scheme.lower()
                and (old_p.hostname or "").lower() == (new_p.hostname or "").lower()
                and old_p.port == new_p.port
            )
            if not same_origin:
                secret_hdrs = {"authorization", "x-goog-api-key", "x-api-key"}
                for hdr_dict in (new_req.headers, new_req.unredirected_hdrs):
                    for k in [key for key in list(hdr_dict.keys()) if key.lower() in secret_hdrs]:
                        hdr_dict.pop(k, None)
        return new_req


_LLM_OPENER = urllib.request.build_opener(
    urllib.request.HTTPHandler(),
    urllib.request.HTTPSHandler(),
    _NoCredentialLeakRedirectHandler(),
)


def _open_llm_url(req: urllib.request.Request, timeout: float):
    if urllib.request.urlopen is not _REAL_URLOPEN:
        return urllib.request.urlopen(req, timeout=timeout)
    return _LLM_OPENER.open(req, timeout=timeout)


def resolve_api_type(provider: str, url: str) -> str:
    """Determine wire protocol: 'ollama', 'openai_compat', 'gemini', or 'anthropic'."""
    p = (provider or "").strip().lower()
    u = (url or "").strip().lower()
    try:
        parsed = urllib.parse.urlparse(u)
        host = (parsed.hostname or "").lower()
        path = (parsed.path or "").lower()
        port = parsed.port
    except Exception:
        host, path, port = "", "", None

    is_gemini_host = host == "generativelanguage.googleapis.com" and "/openai/" not in path
    is_anthropic_host = host == "api.anthropic.com"

    if p in LLM_PROVIDERS:
        api_type = str(LLM_PROVIDERS[p]["api_type"])
        if is_gemini_host:
            return "gemini"
        if is_anthropic_host:
            return "anthropic"
        if api_type == "ollama" and ("/v1/chat/completions" in path or "/chat/completions" in path):
            return "openai_compat"
        return api_type

    if is_gemini_host:
        return "gemini"
    if is_anthropic_host:
        return "anthropic"
    if "/api/chat" in path or port == 11434:
        return "ollama"
    return "openai_compat"


def resolve_api_key(config: Any, provider: str) -> str:
    """Read API key from config, falling back to the provider's standard env var."""
    key = (getattr(config, "llm_api_key", "") or "").strip()
    if key:
        return key
    info = LLM_PROVIDERS.get((provider or "").strip().lower())
    if info and info.get("env_var"):
        return (os.environ.get(str(info["env_var"]), "") or "").strip()
    return ""


def call_llm_chat(
    config: Any,
    messages: List[Dict[str, str]],
    *,
    temperature: float = 0.2,
    json_mode: bool = False,
    timeout: Optional[float] = None,
    max_tokens: int = 4096,
) -> str:
    """Send a chat completion request to any supported local or cloud LLM provider.

    Returns the assistant's text response, or raises LLMRequestError on failure.
    """
    raw_url = (getattr(config, "llm_url", "") or "").strip()
    provider = (getattr(config, "llm_provider", "ollama") or "ollama").strip().lower()
    model = (getattr(config, "llm_model", "") or "").strip()

    if not raw_url:
        preset = LLM_PROVIDERS.get(provider)
        if preset:
            raw_url = str(preset["default_url"])
        else:
            raise LLMRequestError("LLM endpoint URL is not configured.")

    if not model:
        preset = LLM_PROVIDERS.get(provider)
        model = str(preset["default_model"]) if preset else "llama3.2"

    api_type = resolve_api_type(provider, raw_url)
    api_key = resolve_api_key(config, provider)
    req_timeout = float(timeout if timeout is not None else getattr(config, "llm_timeout", 180.0) or 180.0)

    headers: Dict[str, str] = {"Content-Type": "application/json"}
    url = raw_url
    parsed_url = urllib.parse.urlparse(url)
    if parsed_url.scheme.lower() not in ("http", "https") or not parsed_url.hostname:
        raise LLMRequestError("LLM endpoint URL must use http:// or https:// with a valid host.")

    if api_type == "ollama":
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature},
        }
        if json_mode:
            payload["format"] = "json"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

    elif api_type == "gemini":
        encoded_model = urllib.parse.quote(model, safe="")
        if "{model}" in url:
            url = url.replace("{model}", encoded_model)
        elif ":generateContent" not in url:
            base_u = url.rstrip("/")
            if base_u.endswith("/models"):
                url = f"{base_u}/{encoded_model}:generateContent"
            else:
                url = f"{base_u}/models/{encoded_model}:generateContent"

        if not api_key:
            raise LLMRequestError(
                "Google Gemini requires an API key. Add it in Settings -> API Key or set GEMINI_API_KEY."
            )
        headers["x-goog-api-key"] = api_key

        system_parts: List[Dict[str, str]] = []
        contents: List[Dict[str, Any]] = []
        for msg in messages:
            role = (msg.get("role") or "user").strip().lower()
            text = str(msg.get("content") or "")
            if not text:
                continue
            if role == "system":
                system_parts.append({"text": text})
            else:
                g_role = "model" if role == "assistant" else "user"
                contents.append({"role": g_role, "parts": [{"text": text}]})

        if not contents:
            contents = [{"role": "user", "parts": [{"text": "Hello"}]}]

        gen_cfg: Dict[str, Any] = {"temperature": temperature}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"

        payload = {"contents": contents, "generationConfig": gen_cfg}
        if system_parts:
            payload["systemInstruction"] = {"parts": system_parts}

    elif api_type == "anthropic":
        if not api_key:
            raise LLMRequestError(
                "Anthropic Claude requires an API key. Add it in Settings -> API Key or set ANTHROPIC_API_KEY."
            )
        headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"

        sys_chunks: List[str] = []
        chat_msgs: List[Dict[str, str]] = []
        for msg in messages:
            role = (msg.get("role") or "user").strip().lower()
            text = str(msg.get("content") or "")
            if not text:
                continue
            if role == "system":
                sys_chunks.append(text)
            else:
                a_role = "assistant" if role == "assistant" else "user"
                chat_msgs.append({"role": a_role, "content": text})

        if not chat_msgs:
            chat_msgs = [{"role": "user", "content": "Hello"}]

        payload = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": chat_msgs,
        }
        if sys_chunks:
            payload["system"] = "\n\n".join(sys_chunks)

    else:
        # OpenAI-compatible (OpenAI, LM Studio, Groq, OpenRouter, DeepSeek, vLLM, llama.cpp, etc.)
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        host_l = (parsed_url.hostname or "").lower()
        if host_l == "openrouter.ai" or host_l.endswith(".openrouter.ai"):
            headers["HTTP-Referer"] = "https://github.com/kaito4515/vector"
            headers["X-Title"] = "Vector"

        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )

    safe_url = _sanitize_url_for_log(url)
    try:
        with _open_llm_url(req, timeout=req_timeout) as resp:
            raw = resp.read(_MAX_LLM_RESPONSE_BYTES).decode("utf-8", errors="replace")
            data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read(_MAX_LLM_ERROR_BYTES).decode("utf-8", errors="replace")[:260].strip()
        except Exception:
            pass
        err_body = _redact_secret(err_body, api_key)
        reason = _redact_secret(str(getattr(exc, "reason", "")), api_key)
        detail = f"HTTP {exc.code}: {err_body}" if err_body else f"HTTP {exc.code} {reason}"
        raise LLMRequestError(f"LLM request failed ({get_provider_label(provider)}): {detail}") from None
    except Exception as exc:
        err_msg = _redact_secret(str(exc), api_key)
        raise LLMRequestError(f"Could not reach {get_provider_label(provider)} at {safe_url}: {err_msg}") from None

    if not isinstance(data, dict):
        raise LLMRequestError(f"Unexpected non-object JSON response from {get_provider_label(provider)}.")

    if api_type == "ollama":
        msg = data.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        return str(content or data.get("response") or "").strip()

    if api_type == "gemini":
        candidates = data.get("candidates") or []
        if candidates and isinstance(candidates[0], dict):
            content_obj = candidates[0].get("content")
            parts = content_obj.get("parts") if isinstance(content_obj, dict) else []
            texts = [str(p.get("text") or "") for p in (parts or []) if isinstance(p, dict) and p.get("text")]
            return "".join(texts).strip()
        return ""

    if api_type == "anthropic":
        blocks = data.get("content") or []
        texts = [
            str(b.get("text") or "")
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "text" and b.get("text")
        ]
        return "".join(texts).strip()

    # OpenAI-compatible
    choices = data.get("choices") or []
    if choices and isinstance(choices[0], dict):
        msg = choices[0].get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        return str(content or "").strip()
    return ""


# Common local LLM servers to probe in parallel for zero-config auto-detection.
LOCAL_LLM_PROBES: List[Dict[str, str]] = [
    {
        "tool": "Ollama",
        "provider": "ollama",
        "probe_url": "http://127.0.0.1:11434/api/tags",
        "chat_url": "http://localhost:11434/api/chat",
        "kind": "ollama",
    },
    {
        "tool": "LM Studio",
        "provider": "lmstudio",
        "probe_url": "http://127.0.0.1:1234/v1/models",
        "chat_url": "http://localhost:1234/v1/chat/completions",
        "kind": "openai",
    },
    {
        "tool": "llama.cpp / LocalAI",
        "provider": "openai_compat",
        "probe_url": "http://127.0.0.1:8080/v1/models",
        "chat_url": "http://localhost:8080/v1/chat/completions",
        "kind": "openai",
    },
    {
        "tool": "vLLM / FastChat",
        "provider": "openai_compat",
        "probe_url": "http://127.0.0.1:8000/v1/models",
        "chat_url": "http://localhost:8000/v1/chat/completions",
        "kind": "openai",
    },
    {
        "tool": "Jan",
        "provider": "openai_compat",
        "probe_url": "http://127.0.0.1:1337/v1/models",
        "chat_url": "http://localhost:1337/v1/chat/completions",
        "kind": "openai",
    },
    {
        "tool": "GPT4All",
        "provider": "openai_compat",
        "probe_url": "http://127.0.0.1:4891/v1/models",
        "chat_url": "http://localhost:4891/v1/chat/completions",
        "kind": "openai",
    },
    {
        "tool": "Text Generation WebUI",
        "provider": "openai_compat",
        "probe_url": "http://127.0.0.1:5000/v1/models",
        "chat_url": "http://localhost:5000/v1/chat/completions",
        "kind": "openai",
    },
    {
        "tool": "KoboldCpp",
        "provider": "openai_compat",
        "probe_url": "http://127.0.0.1:5001/v1/models",
        "chat_url": "http://localhost:5001/v1/chat/completions",
        "kind": "openai",
    },
]


def is_local_endpoint(url: str) -> bool:
    """Return True if the URL points to localhost / 127.0.0.1 / [::1]."""
    try:
        parsed = urllib.parse.urlparse((url or "").strip())
        if parsed.scheme.lower() not in ("http", "https"):
            return False
        return (parsed.hostname or "").lower() in ("localhost", "127.0.0.1", "::1")
    except Exception:
        return False


def _probe_single_local_llm(spec: Dict[str, str], timeout: float = 0.65) -> Optional[Dict[str, Any]]:
    """Probe a single local LLM server and return its metadata + loaded model names if reachable."""
    try:
        req = urllib.request.Request(
            spec["probe_url"],
            headers={"Accept": "application/json"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            try:
                raw_b = resp.read(_MAX_PROBE_RESPONSE_BYTES)
            except TypeError:
                raw_b = resp.read()[:_MAX_PROBE_RESPONSE_BYTES]
            raw = raw_b.decode("utf-8", errors="replace")
            data = json.loads(raw)
    except Exception:
        return None

    models: List[str] = []
    if spec["kind"] == "ollama":
        if isinstance(data, dict) and isinstance(data.get("models"), list):
            for item in data["models"]:
                if isinstance(item, dict) and item.get("name"):
                    models.append(str(item["name"]).strip())
    else:
        if isinstance(data, dict) and isinstance(data.get("data"), list):
            for item in data["data"]:
                if isinstance(item, dict) and item.get("id"):
                    models.append(str(item["id"]).strip())
        elif isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("id"):
                    models.append(str(item["id"]).strip())

    # Require either a recognized model list or valid Ollama/OpenAI payload structure
    if not models and not (isinstance(data, dict) and ("models" in data or "data" in data)):
        return None

    return {
        "tool": spec["tool"],
        "provider": spec["provider"],
        "url": spec["chat_url"],
        "models": models,
        "model": models[0] if models else "local-model",
    }


def detect_local_llms(timeout: float = 0.65) -> List[Dict[str, Any]]:
    """Scan all common local LLM servers in parallel and return detected tools & models.

    Preserves the priority order of LOCAL_LLM_PROBES (Ollama -> LM Studio -> llama.cpp -> ...).
    """
    results_by_idx: Dict[int, Dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=len(LOCAL_LLM_PROBES)) as pool:
        future_map = {
            pool.submit(_probe_single_local_llm, spec, timeout): idx
            for idx, spec in enumerate(LOCAL_LLM_PROBES)
        }
        for fut in as_completed(future_map):
            idx = future_map[fut]
            try:
                res = fut.result()
                if res:
                    results_by_idx[idx] = res
            except Exception:
                pass
    return [results_by_idx[i] for i in sorted(results_by_idx)]
