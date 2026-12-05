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


def resolve_api_type(provider: str, url: str) -> str:
    """Determine wire protocol: 'ollama', 'openai_compat', 'gemini', or 'anthropic'."""
    p = (provider or "").strip().lower()
    u = (url or "").strip().lower()

    if p in LLM_PROVIDERS:
        api_type = str(LLM_PROVIDERS[p]["api_type"])
        # Allow URL-based override if user pasted a different provider's URL manually
        if "generativelanguage.googleapis.com" in u and "/openai/" not in u:
            return "gemini"
        if "api.anthropic.com" in u:
            return "anthropic"
        if api_type == "ollama" and ("/v1/chat/completions" in u or "/chat/completions" in u):
            return "openai_compat"
        return api_type

    if "generativelanguage.googleapis.com" in u and "/openai/" not in u:
        return "gemini"
    if "api.anthropic.com" in u:
        return "anthropic"
    if "/api/chat" in u or ":11434" in u:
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
            url = url.rstrip("/") + f"/models/{encoded_model}:generateContent"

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
        if "openrouter.ai" in url.lower():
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

    try:
        with urllib.request.urlopen(req, timeout=req_timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw)
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:260].strip()
        except Exception:
            pass
        if api_key and err_body:
            err_body = err_body.replace(api_key, "[REDACTED]")
        detail = f"HTTP {exc.code}: {err_body}" if err_body else f"HTTP {exc.code} {exc.reason}"
        raise LLMRequestError(f"LLM request failed ({get_provider_label(provider)}): {detail}") from exc
    except Exception as exc:
        err_msg = str(exc)
        if api_key:
            err_msg = err_msg.replace(api_key, "[REDACTED]")
        raise LLMRequestError(f"Could not reach {get_provider_label(provider)} at {url}: {err_msg}") from exc

    if api_type == "ollama":
        return str((data.get("message") or {}).get("content", "") or data.get("response", "")).strip()

    if api_type == "gemini":
        candidates = data.get("candidates") or []
        if candidates and isinstance(candidates[0], dict):
            parts = (candidates[0].get("content") or {}).get("parts") or []
            texts = [str(p.get("text", "")) for p in parts if isinstance(p, dict) and p.get("text")]
            return "".join(texts).strip()
        return ""

    if api_type == "anthropic":
        blocks = data.get("content") or []
        texts = [
            str(b.get("text", ""))
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "text" and b.get("text")
        ]
        return "".join(texts).strip()

    # OpenAI-compatible
    choices = data.get("choices") or []
    if choices and isinstance(choices[0], dict):
        return str((choices[0].get("message") or {}).get("content", "")).strip()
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
    """Return True if the URL points to localhost / 127.0.0.1."""
    u = (url or "").strip().lower()
    return u.startswith(("http://localhost", "http://127.0.0.1", "https://localhost", "https://127.0.0.1"))


def _probe_single_local_llm(spec: Dict[str, str], timeout: float = 0.65) -> Optional[Dict[str, Any]]:
    """Probe a single local LLM server and return its metadata + loaded model names if reachable."""
    try:
        req = urllib.request.Request(
            spec["probe_url"],
            headers={"Accept": "application/json"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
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
