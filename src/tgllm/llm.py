"""Client for any OpenAI-compatible chat endpoint (Ollama, llama.cpp, LM Studio, ...)."""

import json
import re
import threading
import time

import requests

_last_models_status = None


class StreamCancelled(Exception):
    """The user stopped the reply; not a backend failure."""


class CancelToken:
    """Ask a streaming request to stop and close its response to unblock it.

    A flag alone cannot interrupt a blocking ``iter_lines()`` read, so cancel()
    also closes the attached requests response. Closing from another thread is
    the only reliable way to stop the worker without a new transport.
    """

    def __init__(self):
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._response = None

    def cancelled(self):
        return self._event.is_set()

    def cancel(self):
        self._event.set()
        with self._lock:
            response = self._response
        if response is not None:
            try:
                response.close()
            except Exception:
                pass

    def attach(self, response):
        with self._lock:
            self._response = response
        if self._event.is_set():
            try:
                response.close()
            except Exception:
                pass

    def detach(self, response):
        with self._lock:
            if self._response is response:
                self._response = None


def _headers(api_key=None, extra=None):
    headers = {}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    if extra:
        headers.update(extra)
    return headers or None


def models_status(base_url, timeout=5, api_key=None):
    """Return (model_ids_or_None, http_status_or_None) and remember the status.

    Remembering the status lets the CLI tell "the server said 401" apart from
    "nothing is listening" without a second request.
    """
    global _last_models_status
    _last_models_status = None
    try:
        r = requests.get(base_url + "/models", timeout=timeout,
                         headers=_headers(api_key))
    except requests.RequestException:
        return None, None
    _last_models_status = r.status_code
    if r.status_code != 200:
        return None, r.status_code
    try:
        return [m["id"] for m in r.json().get("data", [])], r.status_code
    except Exception:
        return None, r.status_code


def last_models_status():
    """HTTP status of the most recent models_status/list_models call."""
    return _last_models_status


def list_models(base_url, timeout=5, api_key=None):
    """Return installed model IDs, or None if the backend is unreachable."""
    return models_status(base_url, timeout=timeout, api_key=api_key)[0]


def build_payload(model, messages, think=True, temperature=None,
                  max_tokens=None, extra_body=None):
    # Start from extra_body so the explicit fields below always win.
    payload = dict(extra_body or {})
    payload.update({
        "model": model,
        "messages": messages,
        "stream": True,
        "reasoning_effort": "high" if think else "none",
    })
    if temperature is not None:
        payload["temperature"] = temperature
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    return payload


def _http_error(r, text=None):
    err = requests.HTTPError(str(r.status_code) + ": "
                             + (text if text is not None else r.text[:300]))
    err.response = r
    return err


def _json_completion(body):
    """Turn a non-streaming completion body into (kind, text) deltas."""
    if isinstance(body, dict) and body.get("error"):
        return None
    choices = (body.get("choices") if isinstance(body, dict) else None) or []
    if not choices or not isinstance(choices[0], dict):
        return []
    message = choices[0].get("message") or {}
    deltas = []
    reasoning = message.get("reasoning_content") or message.get("reasoning")
    if reasoning:
        deltas.append(("think", reasoning))
    if message.get("content"):
        deltas.append(("text", message["content"]))
    return deltas


def _stream(base_url, payload, api_key=None, timeout=900, headers=None,
            cancel=None):
    response = None
    try:
        with requests.post(base_url + "/chat/completions",
                           json=payload, stream=True, timeout=timeout,
                           headers=_headers(api_key, headers)) as r:
            response = r
            if cancel is not None:
                cancel.attach(r)
                if cancel.cancelled():
                    raise StreamCancelled()

            if r.status_code != 200:
                raise _http_error(r)

            ctype = (r.headers.get("Content-Type") or "").lower()
            if ctype.startswith("application/json"):
                # Some servers ignore "stream": true and send one normal
                # completion. Parse it instead of returning an empty reply.
                try:
                    body = r.json()
                except ValueError:
                    raise _http_error(r, "invalid JSON response: " + r.text[:300])
                deltas = _json_completion(body)
                if deltas is None:
                    message = body.get("error") or {}
                    if isinstance(message, dict):
                        message = message.get("message") or message
                    raise _http_error(r, "error: " + str(message)[:300])
                for delta in deltas:
                    if cancel is not None and cancel.cancelled():
                        raise StreamCancelled()
                    yield delta
                return

            # Decode as UTF-8 ourselves: SSE response headers usually carry no
            # charset, and requests then guesses ISO-8859-1, mangling non-ASCII
            # text (emoji and accents get mangled in that case).
            for raw in r.iter_lines():
                if cancel is not None and cancel.cancelled():
                    raise StreamCancelled()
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
                # Backends disagree on the key: DeepSeek/vLLM use
                # reasoning_content, some others use reasoning. Accept both.
                reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                if reasoning:
                    yield "think", reasoning
                elif delta.get("content"):
                    yield "text", delta["content"]
            if cancel is not None and cancel.cancelled():
                raise StreamCancelled()
    except requests.RequestException:
        if cancel is not None and cancel.cancelled():
            raise StreamCancelled() from None
        raise
    except (ValueError, AttributeError, OSError):
        if cancel is not None and cancel.cancelled():
            raise StreamCancelled() from None
        raise
    finally:
        if cancel is not None and response is not None:
            cancel.detach(response)


def stream_chat(base_url, payload, api_key=None, timeout=900, headers=None,
                cancel=None):
    """Blocking generator of (kind, text) deltas; run it in a worker thread.

    kind is "think" for reasoning tokens and "text" for answer tokens.
    """
    try:
        yield from _stream(base_url, payload, api_key=api_key,
                           timeout=timeout, headers=headers, cancel=cancel)
    except requests.HTTPError as e:
        if cancel is not None and cancel.cancelled():
            raise StreamCancelled() from None
        # Older backends may not know reasoning_effort — retry without it
        if "reasoning" in str(e).lower() or "think" in str(e).lower():
            print("Model rejected reasoning setting, retrying without it")
            payload = {k: v for k, v in payload.items() if k != "reasoning_effort"}
            yield from _stream(base_url, payload, api_key=api_key,
                               timeout=timeout, headers=headers, cancel=cancel)
        else:
            raise


def check_chat(base_url, model, api_key=None, timeout=20):
    """Probe a real chat completion, returning a small result dict.

    /models can answer while chat is broken (bad model name, auth, an
    unsupported reasoning field). This sends one short request and stops as
    soon as the first token arrives.
    """
    if not model:
        return {"ok": False, "error": "No model configured."}
    payload = build_payload(model, [{"role": "user", "content": "ping"}],
                            think=False)
    started = time.monotonic()

    def probe(current_payload):
        with requests.post(base_url + "/chat/completions",
                           json=current_payload, stream=True, timeout=timeout,
                           headers=_headers(api_key)) as r:
            if r.status_code != 200:
                raise _http_error(r)
            ctype = (r.headers.get("Content-Type") or "").lower()
            sample = ""
            if ctype.startswith("application/json"):
                body = r.json()
                deltas = _json_completion(body)
                if deltas is None:
                    message = body.get("error") if isinstance(body, dict) else body
                    raise _http_error(r, "error: " + str(message)[:300])
                sample = "".join(text for _, text in (deltas or []))[:80]
            else:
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
                        continue
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    sample = (delta.get("content")
                              or delta.get("reasoning_content")
                              or delta.get("reasoning") or "")
                    if sample:
                        break
            return sample

    try:
        try:
            sample = probe(payload)
        except requests.HTTPError as e:
            # Older backends reject the reasoning field entirely; the real
            # chat path retries without it, so the probe must too.
            if "reasoning" in str(e).lower() or "think" in str(e).lower():
                payload = {k: v for k, v in payload.items()
                           if k != "reasoning_effort"}
                sample = probe(payload)
            else:
                raise
        return {"ok": True, "latency": time.monotonic() - started,
                "sample": sample[:80]}
    except Exception as e:
        return {"ok": False, "error": describe_error(e, base_url, model)}


def _status_of(exc):
    response = getattr(exc, "response", None)
    if response is not None:
        try:
            return response.status_code
        except Exception:
            pass
    match = re.match(r"\s*(\d{3})\b", str(exc))
    return int(match.group(1)) if match else None


def describe_error(exc, base_url, model=None):
    """Short, actionable hint for a failed backend request, plus the raw text."""
    raw = str(exc)
    low = raw.lower()
    status = _status_of(exc)

    if status is None and (
            isinstance(exc, (requests.ConnectionError, requests.Timeout))
            or "connection refused" in low
            or "failed to establish" in low
            or "timed out" in low
            or "name resolution" in low):
        hint = ("Backend is not running at " + base_url
                + ". Start it, then send /retry.")
    elif status in (401, 403):
        hint = ("Backend rejected the request (auth). Check api_key or the "
                "server's auth settings.")
    elif status == 404:
        hint = ("Endpoint not found. base_url should end in /v1 and must not "
                "include /models.")
    elif status in (400, 422) and ("model" in low or (model and model.lower() in low)):
        hint = ("Model '" + (model or "?") + "' was not accepted. Send /model "
                "to list the backend's models.")
    else:
        hint = "Request failed."

    if raw and raw not in hint:
        hint += " " + raw[:300]
    return hint
