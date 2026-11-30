"""Verify SSE streaming parse + payload shape against a fake OpenAI-compatible endpoint."""

import json
import threading
from http.server import (BaseHTTPRequestHandler, HTTPServer,
                         ThreadingHTTPServer)

import pytest
import requests

from tgllm import llm

CHUNKS = [
    {"choices": [{"delta": {"reasoning_content": "Hmm... "}}]},
    {"choices": [{"delta": {"reasoning_content": "let me think"}}]},
    {"choices": [{"delta": {"content": "Hello"}}]},
    {"choices": [{"delta": {"content": " world"}}]},
    {"choices": [{"delta": {}}]},
]


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert payload["stream"] is True
        assert payload["reasoning_effort"] == "high"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for chunk in CHUNKS:
            self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *args):
        pass


def _serve(handler):
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_stream_chat_parses_deltas():
    server = _serve(_Handler)
    try:
        base_url = "http://127.0.0.1:%d" % server.server_address[1]
        payload = llm.build_payload("test-model", [{"role": "user", "content": "hi"}],
                                    think=True)
        result = list(llm.stream_chat(base_url, payload))
        assert result == [("think", "Hmm... "), ("think", "let me think"),
                          ("text", "Hello"), ("text", " world")]
    finally:
        server.shutdown()


class _Utf8Handler(BaseHTTPRequestHandler):
    """SSE with no charset header, like Ollama — must not become mojibake."""

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        body = {"choices": [{"delta": {"content": "héllo 😀 日本語 ✓"}}]}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b"data: " + json.dumps(body, ensure_ascii=False).encode("utf-8")
                         + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *args):
        pass


def test_stream_chat_decodes_utf8_correctly():
    """Regression: requests guessed ISO-8859-1 for text/event-stream, so emoji
    showed up as 'ð' and accents as 'Ã©'."""
    server = _serve(_Utf8Handler)
    try:
        base_url = "http://127.0.0.1:%d" % server.server_address[1]
        result = list(llm.stream_chat(base_url, {"model": "m", "messages": []}))
        assert result == [("text", "héllo 😀 日本語 ✓")], result
    finally:
        server.shutdown()


class _FragmentedHandler(BaseHTTPRequestHandler):
    """Writes a UTF-8 line in two halves, splitting an emoji mid-sequence."""

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        body = {"choices": [{"delta": {"content": "😀ok"}}]}
        line = b"data: " + json.dumps(body, ensure_ascii=False).encode("utf-8") + b"\n\n"
        split = line.index(b"\xf0\x9f\x98\x80") + 2  # middle of the emoji bytes
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(line[:split])
        self.wfile.flush()
        self.wfile.write(line[split:])
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *args):
        pass


def test_stream_chat_handles_multibyte_split_across_writes():
    server = _serve(_FragmentedHandler)
    try:
        base_url = "http://127.0.0.1:%d" % server.server_address[1]
        result = list(llm.stream_chat(base_url, {"model": "m", "messages": []}))
        assert result == [("text", "😀ok")], result
    finally:
        server.shutdown()


class _EmptyChoicesHandler(BaseHTTPRequestHandler):
    """vLLM/LM Studio send a final usage chunk with empty choices."""

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        events = [
            {"choices": [{"delta": {"content": "hi"}}]},
            {"choices": [], "usage": {"total_tokens": 12}},
        ]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in events:
            self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *args):
        pass


def test_stream_chat_ignores_usage_only_chunks():
    """Regression: empty choices used to raise IndexError at end of stream."""
    server = _serve(_EmptyChoicesHandler)
    try:
        base_url = "http://127.0.0.1:%d" % server.server_address[1]
        result = list(llm.stream_chat(base_url, {"model": "m", "messages": []}))
        assert result == [("text", "hi")], result
    finally:
        server.shutdown()


def test_build_payload_think_off():
    payload = llm.build_payload("m", [], think=False, temperature=0.5)
    assert payload["reasoning_effort"] == "none"
    assert payload["temperature"] == 0.5


class _ReasoningAliasHandler(BaseHTTPRequestHandler):
    """Some OpenAI-compatible servers call the thinking field `reasoning`."""

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        body = {"choices": [{"delta": {"reasoning": "pondering"}}]}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b"data: " + json.dumps(body).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *args):
        pass


def test_stream_chat_accepts_reasoning_alias():
    server = _serve(_ReasoningAliasHandler)
    try:
        base_url = "http://127.0.0.1:%d" % server.server_address[1]
        result = list(llm.stream_chat(base_url, {"model": "m", "messages": []}))
        assert result == [("think", "pondering")]
    finally:
        server.shutdown()


def test_list_models_unreachable():
    assert llm.list_models("http://127.0.0.1:1", timeout=1) is None


# ---------- non-streaming JSON fallback ----------

class _JsonHandler(BaseHTTPRequestHandler):
    body = {"choices": [{"message": {"content": "json hello"}}]}

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        data = json.dumps(self.body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def test_stream_chat_parses_non_streaming_json():
    server = _serve(_JsonHandler)
    try:
        base_url = "http://127.0.0.1:%d" % server.server_address[1]
        result = list(llm.stream_chat(base_url, {"model": "m", "messages": []}))
        assert result == [("text", "json hello")], result
    finally:
        server.shutdown()


class _JsonReasoningHandler(_JsonHandler):
    body = {"choices": [{"message": {"reasoning_content": "hmm",
                                     "content": "answer"}}]}


def test_stream_chat_json_reasoning_and_text():
    server = _serve(_JsonReasoningHandler)
    try:
        base_url = "http://127.0.0.1:%d" % server.server_address[1]
        result = list(llm.stream_chat(base_url, {"model": "m", "messages": []}))
        assert result == [("think", "hmm"), ("text", "answer")], result
    finally:
        server.shutdown()


class _JsonErrorHandler(_JsonHandler):
    body = {"error": {"message": "bad model"}}
    status = 200


def test_stream_chat_json_error_raises():
    server = _serve(_JsonErrorHandler)
    try:
        base_url = "http://127.0.0.1:%d" % server.server_address[1]
        with pytest.raises(requests.HTTPError):
            list(llm.stream_chat(base_url, {"model": "m", "messages": []}))
    finally:
        server.shutdown()


# ---------- payload tuning ----------

def test_build_payload_accepts_tuning_without_overriding_core_fields():
    payload = llm.build_payload(
        "m", [{"role": "user", "content": "hi"}], think=True,
        max_tokens=64, extra_body={"top_p": 0.9, "model": "ignored"})
    assert payload["model"] == "m"
    assert payload["max_tokens"] == 64
    assert payload["top_p"] == 0.9


# ---------- chat probe + auth ----------

class _ProbeHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        body = {"choices": [{"delta": {"content": "pong"}}]}
        self.wfile.write(b"data: " + json.dumps(body).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *args):
        pass


def test_check_chat_reports_success_and_latency():
    server = _serve(_ProbeHandler)
    try:
        base_url = "http://127.0.0.1:%d" % server.server_address[1]
        result = llm.check_chat(base_url, "m")
        assert result["ok"] is True
        assert result["sample"] == "pong"
        assert result["latency"] >= 0
    finally:
        server.shutdown()


class _ProbeErrorHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        body = json.dumps({"error": {"message": "model not found"}}).encode()
        self.send_response(400)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_check_chat_reports_model_failure():
    server = _serve(_ProbeErrorHandler)
    try:
        base_url = "http://127.0.0.1:%d" % server.server_address[1]
        result = llm.check_chat(base_url, "nope")
        assert result["ok"] is False
        assert "not accepted" in result["error"].lower()
    finally:
        server.shutdown()


class _ProbeReasoningRetryHandler(BaseHTTPRequestHandler):
    calls = 0

    def do_POST(self):
        type(self).calls += 1
        self.rfile.read(int(self.headers["Content-Length"]))
        if type(self).calls == 1:
            body = json.dumps({"error": {
                "message": "reasoning_effort is not supported"}}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = {"choices": [{"delta": {"content": "pong"}}]}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b"data: " + json.dumps(body).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *args):
        pass


def test_check_chat_retries_without_reasoning_field():
    _ProbeReasoningRetryHandler.calls = 0
    server = _serve(_ProbeReasoningRetryHandler)
    try:
        base_url = "http://127.0.0.1:%d" % server.server_address[1]
        result = llm.check_chat(base_url, "m")
        assert result["ok"] is True
        assert _ProbeReasoningRetryHandler.calls == 2
    finally:
        server.shutdown()


class _AuthHandler(BaseHTTPRequestHandler):
    seen = []

    def do_GET(self):
        _AuthHandler.seen.append(self.headers.get("Authorization"))
        body = json.dumps({"data": [{"id": "m"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_api_key_sends_bearer_header():
    _AuthHandler.seen = []
    server = _serve(_AuthHandler)
    try:
        base_url = "http://127.0.0.1:%d" % server.server_address[1]
        assert llm.list_models(base_url, api_key="secret-key") == ["m"]
        llm.list_models(base_url)
        assert _AuthHandler.seen[0] == "Bearer secret-key"
        assert _AuthHandler.seen[1] is None
    finally:
        server.shutdown()


# ---------- error descriptions ----------

def _http_error(status, text):
    response = requests.Response()
    response.status_code = status
    error = requests.HTTPError(str(status) + ": " + text)
    error.response = response
    return error


class _FakeResponse:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_cancel_token_closes_attached_response():
    token = llm.CancelToken()
    response = _FakeResponse()
    token.attach(response)
    token.cancel()
    assert token.cancelled() is True
    assert response.closed is True


def test_cancel_before_attach_closes_when_attached():
    token = llm.CancelToken()
    token.cancel()
    response = _FakeResponse()
    token.attach(response)
    assert response.closed is True


def test_cancel_after_detach_does_not_close():
    token = llm.CancelToken()
    response = _FakeResponse()
    token.attach(response)
    token.detach(response)
    token.cancel()
    assert response.closed is False


class _SlowHandler(BaseHTTPRequestHandler):
    released = threading.Event()

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        body = {"choices": [{"delta": {"content": "first"}}]}
        self.wfile.write(b"data: " + json.dumps(body).encode() + b"\n\n")
        self.wfile.flush()
        type(self).released.wait(5)
        try:
            body = {"choices": [{"delta": {"content": "second"}}]}
            self.wfile.write(b"data: " + json.dumps(body).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
        except Exception:
            pass

    def log_message(self, *args):
        pass


def test_stream_cancel_stops_mid_stream():
    _SlowHandler.released.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _SlowHandler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    token = llm.CancelToken()
    try:
        base_url = "http://127.0.0.1:%d" % server.server_address[1]
        gen = llm.stream_chat(base_url, {"model": "m", "messages": []},
                              cancel=token)
        assert next(gen) == ("text", "first")
        token.cancel()
        _SlowHandler.released.set()
        with pytest.raises(llm.StreamCancelled):
            next(gen)
    finally:
        _SlowHandler.released.set()
        server.shutdown()
        server.server_close()


def test_describe_error_maps_common_failures():
    url = "http://h:8787/v1"
    assert "not running" in llm.describe_error(
        requests.ConnectionError("connection refused"), url)
    assert "auth" in llm.describe_error(_http_error(401, "no"), url).lower()
    assert "/v1" in llm.describe_error(_http_error(404, "no"), url)
    model_error = llm.describe_error(_http_error(400, "bad model"), url, "nope")
    assert "not accepted" in model_error.lower()
    unknown = llm.describe_error(Exception("weird failure"), url)
    assert "Request failed" in unknown
    assert "weird failure" in unknown
