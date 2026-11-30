"""CLI tests: interactive menu, setup wizard flow, user-ID detection."""

import io
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from tgllm import cli


class FakeStdin(io.StringIO):
    def isatty(self):
        return True


def feed(monkeypatch, inputs):
    """Fake an interactive terminal typing the given lines."""
    it = iter(inputs)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(it))
    monkeypatch.setattr(sys, "stdin", FakeStdin())


def valid_token(*a, **k):
    return "testbot"


def detected_user(*a, **k):
    return (123, "testuser", "ok")


def conflicted(*a, **k):
    return None, None, "conflict"


def two_models(*a, **k):
    return ["model-a", "model-b"]


def test_setup_wizard_via_menu(monkeypatch, tmp_path):
    cfg_path = tmp_path / "config.json"
    monkeypatch.setenv("TGLLM_CONFIG", str(cfg_path))
    monkeypatch.setattr(cli, "validate_token", valid_token)
    monkeypatch.setattr(cli, "wait_for_user_message", detected_user)
    monkeypatch.setattr(cli.llm, "list_models", two_models)
    # menu=2, token, is-this-you="", add-another="", url="", model=2, quit
    feed(monkeypatch, ["2", "faketoken123", "", "", "", "2", "q"])
    assert cli.main([]) == 0
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert cfg["token"] == "faketoken123"
    assert cfg["allowed_users"] == [123]
    assert cfg["base_url"] == "http://localhost:11434/v1"
    assert cfg["model"] == "model-b"


def test_menu_survives_exceptions(monkeypatch, tmp_path):
    monkeypatch.setenv("TGLLM_CONFIG", str(tmp_path / "config.json"))

    def boom(args):
        raise ValueError("boom")

    monkeypatch.setattr(cli, "cmd_doctor", boom)
    feed(monkeypatch, ["3", ""])  # doctor -> crash -> pause -> exit 1
    assert cli.main([]) == 1


def test_setup_conflict_aborts_without_saving(monkeypatch, tmp_path):
    cfg_path = tmp_path / "config.json"
    monkeypatch.setenv("TGLLM_CONFIG", str(cfg_path))
    monkeypatch.setattr(cli, "validate_token", valid_token)
    monkeypatch.setattr(cli, "wait_for_user_message", conflicted)
    feed(monkeypatch, ["2", "faketoken123", "q"])
    assert cli.main([]) == 0
    assert not cfg_path.exists()


def test_doctor_malformed_config_is_friendly(monkeypatch, tmp_path, capsys):
    """Regression: malformed JSON used to dump a raw traceback."""
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text("{ not json", encoding="utf-8")
    monkeypatch.setenv("TGLLM_CONFIG", str(cfg_path))
    rc = cli.main(["doctor"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "Cannot read config file" in out
    assert "Traceback" not in out


def test_doctor_hints_when_env_set_without_config(monkeypatch, tmp_path, capsys):
    """TGLLM_* without a config file must not look like it would work."""
    cfg_path = tmp_path / "config.json"
    monkeypatch.setenv("TGLLM_CONFIG", str(cfg_path))
    monkeypatch.setenv("TGLLM_TOKEN", "faketoken")
    rc = cli.main(["doctor"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "No config file" in out
    assert "TGLLM_* environment variables are ignored" in out


def test_doctor_no_env_hint_without_vars(monkeypatch, tmp_path, capsys):
    cfg_path = tmp_path / "config.json"
    monkeypatch.setenv("TGLLM_CONFIG", str(cfg_path))
    for key in ("TGLLM_TOKEN", "TGLLM_ALLOWED_USERS", "TGLLM_BASE_URL", "TGLLM_MODEL"):
        monkeypatch.delenv(key, raising=False)
    rc = cli.main(["doctor"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "TGLLM_* environment" not in out


def test_doctor_exits_nonzero_when_checks_fail(monkeypatch, tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "token": "whatever", "allowed_users": [1], "model": "m"}), encoding="utf-8")
    monkeypatch.setenv("TGLLM_CONFIG", str(cfg_path))
    monkeypatch.setattr(cli, "validate_token", lambda *a, **k: "invalid")
    monkeypatch.setattr(cli.llm, "list_models", lambda *a, **k: None)
    assert cli.main(["doctor"]) == 1


def test_setup_reuses_existing_config(monkeypatch, tmp_path):
    """Re-running setup should prefill and keep existing values by default."""
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "token": "fake-token-abcdef",
        "allowed_users": [5],
        "base_url": "http://localhost:11434/v1",
        "model": "model-a",
    }), encoding="utf-8")
    monkeypatch.setenv("TGLLM_CONFIG", str(cfg_path))
    monkeypatch.setattr(cli, "validate_token", valid_token)
    monkeypatch.setattr(cli.llm, "list_models", two_models)
    # keep token (default), keep users (default), no extra user,
    # backend default, model default
    feed(monkeypatch, ["", "", "n", "", ""])
    assert cli.main(["setup"]) == 0
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert cfg["token"] == "fake-token-abcdef"
    assert cfg["allowed_users"] == [5]
    assert cfg["model"] == "model-a"


class _TGHandler(BaseHTTPRequestHandler):
    """Fake Telegram getUpdates: one bot-authored update, one real user message."""

    def do_GET(self):
        updates = [
            {"update_id": 5, "message": {
                "from": {"id": 7, "is_bot": True}, "text": "bot message"}},
            {"update_id": 6, "message": {
                "from": {"id": 42, "username": "alice", "is_bot": False}, "text": "hi"}},
        ]
        body = json.dumps({"ok": True, "result": updates}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_wait_for_user_message_parses_updates(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _TGHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(cli, "TELEGRAM_API",
                            "http://127.0.0.1:%d" % server.server_address[1])
        uid, label, status = cli.wait_for_user_message("faketoken", timeout=5)
        assert (uid, label, status) == (42, "@alice", "ok")
    finally:
        server.shutdown()


def test_wait_for_user_message_timeout(monkeypatch):
    class EmptyHandler(_TGHandler):
        def do_GET(self):
            body = json.dumps({"ok": True, "result": []}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), EmptyHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(cli, "TELEGRAM_API",
                            "http://127.0.0.1:%d" % server.server_address[1])
        # short timeout; the handler keeps answering with empty results
        # until the deadline passes
        uid, label, status = cli.wait_for_user_message("faketoken", timeout=1)
        assert status == "timeout"
        assert uid is None
    finally:
        server.shutdown()


class _StatusHandler(BaseHTTPRequestHandler):
    """getMe returning different status codes based on the token in the path."""

    def do_GET(self):
        if self.path.startswith("/botgood/getMe"):
            status, body = 200, {"ok": True, "result": {"username": "my_bot"}}
        elif self.path.startswith("/botbad/getMe"):
            status, body = 401, {"ok": False, "description": "Unauthorized"}
        else:
            status, body = 500, {"ok": False}
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


def test_validate_token_status_mapping(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _StatusHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(cli, "TELEGRAM_API",
                            "http://127.0.0.1:%d" % server.server_address[1])
        assert cli.validate_token("good") == "my_bot"
        assert cli.validate_token("bad") == "invalid"
        # 5xx is not proof the token is bad — must not say "invalid"
        assert cli.validate_token("err") is None
    finally:
        server.shutdown()


class _AckHandler(BaseHTTPRequestHandler):
    """First getUpdates returns a user message; later calls return nothing."""

    calls = []

    def do_GET(self):
        _AckHandler.calls.append(self.path)
        if len(_AckHandler.calls) == 1:
            updates = [{"update_id": 6, "message": {
                "from": {"id": 42, "username": "alice", "is_bot": False},
                "text": "hi"}}]
        else:
            updates = []
        body = json.dumps({"ok": True, "result": updates}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_wait_for_user_message_acknowledges_update(monkeypatch):
    """Regression: the detected message stayed pending, so the bot replayed it."""
    _AckHandler.calls = []
    server = HTTPServer(("127.0.0.1", 0), _AckHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(cli, "TELEGRAM_API",
                            "http://127.0.0.1:%d" % server.server_address[1])
        uid, label, status = cli.wait_for_user_message("faketoken", timeout=5)
        assert (uid, label, status) == (42, "@alice", "ok")
        assert len(_AckHandler.calls) == 2
        assert "offset=7" in _AckHandler.calls[1]
        assert "timeout=0" in _AckHandler.calls[1]
    finally:
        server.shutdown()


def test_config_flag_works_after_subcommand(monkeypatch, tmp_path, capsys):
    cfg_path = tmp_path / "config.json"
    monkeypatch.delenv("TGLLM_CONFIG", raising=False)
    assert cli.main(["doctor", "--config", str(cfg_path)]) == 1
    assert str(cfg_path) in capsys.readouterr().out
    # the original position must keep working too
    assert cli.main(["--config", str(cfg_path), "doctor"]) == 1
    assert str(cfg_path) in capsys.readouterr().out


def test_setup_rejects_bad_owner_id(monkeypatch, tmp_path):
    cfg_path = tmp_path / "config.json"
    monkeypatch.setenv("TGLLM_CONFIG", str(cfg_path))
    assert cli.main(["setup", "--token", "faketoken", "--owner-id", "abc"]) == 1
    assert not cfg_path.exists()


def test_setup_can_add_user_while_keeping_existing(monkeypatch, tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "token": "t",
        "allowed_users": [5],
        "base_url": "http://localhost:11434/v1",
        "model": "model-a",
    }), encoding="utf-8")
    monkeypatch.setenv("TGLLM_CONFIG", str(cfg_path))
    monkeypatch.setattr(cli, "validate_token", valid_token)
    monkeypatch.setattr(cli, "wait_for_user_message",
                        lambda *a, **k: (7, "@bob", "ok"))
    monkeypatch.setattr(cli.llm, "list_models", two_models)
    # keep token, keep users, add another -> detected 7, stop, backend, model
    feed(monkeypatch, ["", "", "y", "n", "", ""])
    assert cli.main(["setup"]) == 0
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert cfg["allowed_users"] == [5, 7]


# ---------- single-instance guard ----------

def _write_config(cfg_path):
    cfg_path.write_text(json.dumps({
        "token": "faketoken",
        "allowed_users": [1],
        "base_url": "http://localhost:11434/v1",
        "model": "model-a",
    }), encoding="utf-8")


def test_run_refuses_second_instance(monkeypatch, tmp_path, capsys):
    """Regression: a duplicate bot split /system and chat between instances."""
    from tgllm.lock import InstanceLock

    cfg_path = tmp_path / "config.json"
    _write_config(cfg_path)
    monkeypatch.setenv("TGLLM_CONFIG", str(cfg_path))
    monkeypatch.setattr(cli, "validate_token", valid_token)

    held = InstanceLock(str(tmp_path / "tgllm.lock")).acquire()
    try:
        rc = cli.main(["run"])
    finally:
        held.release()

    out = capsys.readouterr().out
    assert rc == 1
    assert "already running" in out
    assert "Traceback" not in out


def test_run_reports_telegram_conflict(monkeypatch, tmp_path, capsys):
    """Same token polled elsewhere (another machine) has no local lock to help."""
    cfg_path = tmp_path / "config.json"
    _write_config(cfg_path)
    monkeypatch.setenv("TGLLM_CONFIG", str(cfg_path))
    monkeypatch.setattr(cli, "validate_token", valid_token)

    def busy(cfg):
        raise cli.Conflict("terminated by other getUpdates request")

    monkeypatch.setattr(cli.bot, "run", busy)
    rc = cli.main(["run"])

    out = capsys.readouterr().out
    assert rc == 1
    assert "already polling" in out
    assert "Traceback" not in out


# ---------- phase 1/2 guardrails ----------

def test_setup_normalizes_pasted_endpoint_url(monkeypatch, tmp_path, capsys):
    cfg_path = tmp_path / "config.json"
    monkeypatch.setenv("TGLLM_CONFIG", str(cfg_path))
    monkeypatch.setattr(cli.llm, "list_models", two_models)
    rc = cli.main(["setup", "--token", "faketoken", "--owner-id", "1",
                   "--url", "http://h:8787/v1/models", "--model", "model-a"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "backend URL adjusted" in out.lower() or "/models is not part" in out
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert cfg["base_url"] == "http://h:8787/v1"


def test_setup_asks_for_api_key_on_401(monkeypatch, tmp_path):
    cfg_path = tmp_path / "config.json"
    monkeypatch.setenv("TGLLM_CONFIG", str(cfg_path))
    calls = []

    def flaky(*args, **kwargs):
        calls.append(kwargs.get("api_key"))
        return None if len(calls) == 1 else ["model-a"]

    monkeypatch.setattr(cli.llm, "list_models", flaky)
    monkeypatch.setattr(cli.llm, "last_models_status", lambda: 401)
    feed(monkeypatch, ["y", "secret-api-key"])
    rc = cli.main(["setup", "--token", "faketoken", "--owner-id", "1",
                   "--url", "http://h:8787/v1", "--model", "model-a"])
    assert rc == 0
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert cfg["api_key"] == "secret-api-key"
    assert calls[0] is None
    assert calls[1] == "secret-api-key"


def test_doctor_reports_chat_probe_failure(monkeypatch, tmp_path, capsys):
    cfg_path = tmp_path / "config.json"
    _write_config(cfg_path)
    monkeypatch.setenv("TGLLM_CONFIG", str(cfg_path))
    monkeypatch.setattr(cli, "validate_token", valid_token)
    monkeypatch.setattr(cli.llm, "list_models", lambda *a, **k: ["model-a"])
    monkeypatch.setattr(cli.llm, "check_chat", lambda *a, **k: {
        "ok": False, "error": "model 'model-a' was not accepted"})
    rc = cli.main(["doctor"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "Chat failed" in out
    assert "not accepted" in out


def test_doctor_distinguishes_auth_from_unreachable(monkeypatch, tmp_path, capsys):
    cfg_path = tmp_path / "config.json"
    _write_config(cfg_path)
    monkeypatch.setenv("TGLLM_CONFIG", str(cfg_path))
    monkeypatch.setattr(cli, "validate_token", valid_token)
    monkeypatch.setattr(cli.llm, "list_models", lambda *a, **k: None)
    monkeypatch.setattr(cli.llm, "last_models_status", lambda: 401)
    rc = cli.main(["doctor"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "requires auth" in out
