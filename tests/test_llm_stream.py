"""Verify SSE streaming parse + payload shape against a fake OpenAI-compatible endpoint."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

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
