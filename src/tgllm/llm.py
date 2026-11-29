"""Client for any OpenAI-compatible chat endpoint (Ollama, llama.cpp, LM Studio, ...)."""

import json

import requests


def list_models(base_url, timeout=5):
    """Return installed model IDs, or None if the backend is unreachable."""
    try:
        r = requests.get(base_url + "/models", timeout=timeout)
        r.raise_for_status()
        return [m["id"] for m in r.json().get("data", [])]
    except Exception:
        return None


def build_payload(model, messages, think=True, temperature=None):
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "reasoning_effort": "high" if think else "none",
    }
    if temperature is not None:
        payload["temperature"] = temperature
    return payload


def _stream(base_url, payload):
    with requests.post(base_url + "/chat/completions",
                       json=payload, stream=True, timeout=900) as r:
        if r.status_code != 200:
            raise requests.HTTPError(str(r.status_code) + ": " + r.text[:300])
        # Decode as UTF-8 ourselves: SSE response headers usually carry no
        # charset, and requests then guesses ISO-8859-1, mangling non-ASCII
        # text (emoji become "ð", accents become "Ã©", ...).
        for raw in r.iter_lines():
            if not raw:
                continue
            line = raw.decode("utf-8", errors="replace")
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                choices = json.loads(data).get("choices") or []
            except ValueError:
                continue  # malformed event, skip it rather than dying mid-stream
            if not choices:
                continue  # usage-only / keep-alive chunks have no choices
            delta = choices[0].get("delta") or {}
            # Backends disagree on the key: DeepSeek/vLLM use reasoning_content,
            # some others use reasoning. Accept both.
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if reasoning:
                yield "think", reasoning
            elif delta.get("content"):
                yield "text", delta["content"]


def stream_chat(base_url, payload):
    """Blocking generator of (kind, text) deltas; run it in a worker thread.

    kind is "think" for reasoning tokens and "text" for answer tokens.
    """
    try:
        yield from _stream(base_url, payload)
    except requests.HTTPError as e:
        # Older backends may not know reasoning_effort — retry without it
        if "reasoning" in str(e).lower() or "think" in str(e).lower():
            print("Model rejected reasoning setting, retrying without it")
            payload = {k: v for k, v in payload.items() if k != "reasoning_effort"}
            yield from _stream(base_url, payload)
        else:
            raise
