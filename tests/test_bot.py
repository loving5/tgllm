"""Tests for bot message-delivery helpers (no Telegram network involved)."""

import asyncio
from types import SimpleNamespace

import pytest
from importlib.metadata import PackageNotFoundError, version

from tgllm import bot
import tgllm


class FakeMessage:
    def __init__(self, text=""):
        self.text = text
        self.edit_count = 0
        self.deleted = False
        self.reply_markup = None
        self.markup_cleared = False
        self.edit_markups = []

    async def edit_text(self, text, reply_markup=None):
        self.edit_count += 1
        self.text = text
        self.edit_markups.append(reply_markup)
        if reply_markup is not None:
            self.reply_markup = reply_markup
        return self

    async def edit_reply_markup(self, reply_markup=None):
        self.reply_markup = reply_markup
        self.markup_cleared = True
        return self

    async def delete(self):
        self.deleted = True


class FakeReplyTo:
    def __init__(self):
        self.sent = []

    async def reply_text(self, text, reply_markup=None):
        m = FakeMessage(text)
        m.reply_markup = reply_markup
        self.sent.append(m)
        return m


def run(coro):
    return asyncio.run(coro)


def test_refresh_edits_only_when_text_changes():
    reply = FakeReplyTo()
    sent = [FakeMessage("…")]
    run(bot._refresh_messages(sent, reply, "hello"))
    first = sent[0]
    assert first.text == "hello"
    assert first.edit_count == 1

    # unchanged text must not trigger another edit
    run(bot._refresh_messages(sent, reply, "hello"))
    assert sent[0] is first
    assert first.edit_count == 1


def test_refresh_chunks_long_text():
    reply = FakeReplyTo()
    sent = [FakeMessage("…")]
    long_text = "x" * (bot.MSG_LIMIT * 2 + 10)
    run(bot._refresh_messages(sent, reply, long_text))
    # 3 messages total (1 edited placeholder + 2 new), each within the limit
    assert len(sent) == 3
    assert all(len(m.text) <= bot.MSG_LIMIT for m in sent)
    assert "".join(m.text for m in sent) == long_text


def test_refresh_empty_text_shows_placeholder():
    reply = FakeReplyTo()
    sent = [FakeMessage("")]
    run(bot._refresh_messages(sent, reply, ""))
    assert sent[0].text == "…"


def test_refresh_deletes_superfluous_messages():
    """Regression: an error replacing long streamed output used to leave stale chunks."""
    reply = FakeReplyTo()
    sent = [FakeMessage("…")]
    run(bot._refresh_messages(sent, reply, "x" * (bot.MSG_LIMIT * 2 + 10)))
    assert len(sent) == 3
    extra = sent[2]
    run(bot._refresh_messages(sent, reply, "Request failed: boom"))
    assert len(sent) == 1
    assert extra.deleted is True
    assert sent[0].text == "Request failed: boom"


def test_refresh_chunks_by_utf16_units():
    """Telegram counts UTF-16 units, so emoji take two: 3000 emoji = 6000."""
    reply = FakeReplyTo()
    sent = [FakeMessage("…")]
    text = "😀" * 3000
    run(bot._refresh_messages(sent, reply, text))
    assert len(sent) > 1
    assert all(len(m.text.encode("utf-16-le")) // 2 <= bot.MSG_LIMIT for m in sent)
    assert "".join(m.text for m in sent) == text


def test_refresh_resends_markup_on_first_message_only():
    """Regression: an edit without reply_markup deletes the Stop button."""
    reply = FakeReplyTo()
    markup = bot._stop_keyboard("abc")
    sent = [FakeMessage("…")]
    run(bot._refresh_messages(
        sent, reply, "x" * (bot.MSG_LIMIT * 2 + 10), markup))
    assert len(sent) == 3
    assert sent[0].edit_markups == [markup]
    assert sent[0].reply_markup is markup
    # Newly created chunks never carry the button.
    assert sent[1].reply_markup is None
    assert sent[2].reply_markup is None

    run(bot._refresh_messages(sent, reply, "short", markup))
    assert sent[0].edit_markups == [markup, markup]
    assert sent[0].reply_markup is markup


class _FakeChat:
    async def send_action(self, *args, **kwargs):
        pass


class _FakeReplyMessage:
    def __init__(self):
        self.chat = _FakeChat()
        self.replies = []

    async def reply_text(self, text, reply_markup=None):
        m = FakeMessage(text)
        m.reply_markup = reply_markup
        self.replies.append(m)
        return m


def test_empty_answer_is_not_persisted(monkeypatch, tmp_path):
    """Some backends reject an empty assistant turn on the next request."""
    from tgllm.state import ChatState

    state = ChatState(str(tmp_path / "state.json"))
    state.history = [{"role": "user", "content": "hi"}]
    monkeypatch.setattr(bot, "STATE", state)
    monkeypatch.setattr(bot, "CFG", SimpleNamespace(base_url="http://x"))
    monkeypatch.setattr(bot.llm, "build_payload", lambda *a, **k: {})
    monkeypatch.setattr(bot.llm, "stream_chat", lambda *a, **k: iter(()))
    run(bot._generate_and_reply(_FakeReplyMessage()))
    assert state.history == [{"role": "user", "content": "hi"}]


# ---------- command handlers (/start, /help) ----------

class _RecordingMessage:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text):
        self.replies.append(text)


def _fake_update(user_id=1):
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id),
        message=_RecordingMessage(),
    )


@pytest.fixture
def allowed(monkeypatch):
    monkeypatch.setattr(bot, "CFG", SimpleNamespace(allowed_users=[1], base_url="http://x"))


def test_start_sends_intro_and_help(allowed):
    update = _fake_update()
    run(bot.start_cmd(update, None))
    assert len(update.message.replies) == 1
    reply = update.message.replies[0]
    assert "send me a message" in reply.lower()
    # /start must not repeat the intro sentence from HELP_TEXT
    assert reply.lower().count("send me a message") == 1
    assert "/reset" in reply


def test_help_lists_commands(allowed):
    update = _fake_update()
    run(bot.help_cmd(update, None))
    reply = update.message.replies[0]
    for command in ("/system", "/model", "/think", "/users", "/settings"):
        assert command in reply


def test_start_is_silent_for_strangers(allowed):
    update = _fake_update(user_id=999)
    run(bot.start_cmd(update, None))
    assert update.message.replies == []


def test_package_version_matches_metadata():
    try:
        installed = version("tgllm")
    except PackageNotFoundError:
        pytest.skip("tgllm is not installed in this environment")
    assert installed == tgllm.__version__


# ---------- owner-only user management ----------

class _Cfg:
    def __init__(self, users):
        self.allowed_users = list(users)
        self.base_url = "http://x"
        self.saved = 0

    def save(self):
        self.saved += 1


def _users_update(user_id, text):
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id),
        message=SimpleNamespace(text=text, replies=[], reply_text=None),
    )


async def _reply_text(text):
    _reply_text.last = text


def _run_users(monkeypatch, users, actor, text):
    cfg = _Cfg(users)
    monkeypatch.setattr(bot, "CFG", cfg)
    update = _users_update(actor, text)
    update.message.reply_text = _reply_text
    run(bot.users_cmd(update, None))
    return cfg, _reply_text.last


def test_non_owner_cannot_change_user_list(monkeypatch):
    cfg, reply = _run_users(monkeypatch, [1, 2], 2, "/users add 3")
    assert cfg.allowed_users == [1, 2]
    assert cfg.saved == 0
    assert "owner" in reply.lower()


def test_owner_can_add_users(monkeypatch):
    cfg, reply = _run_users(monkeypatch, [1, 2], 1, "/users add 3")
    assert 3 in cfg.allowed_users
    assert cfg.saved == 1


def test_owner_cannot_remove_self(monkeypatch):
    cfg, reply = _run_users(monkeypatch, [1, 2], 1, "/users remove 1")
    assert cfg.allowed_users == [1, 2]
    assert "can't remove yourself" in reply.lower()


# ---------- single-instance guard ----------

class _LockedCfg:
    """Just enough Config for bot.run() to hit the lock before anything else."""

    token = "faketoken"
    model = "model-a"
    base_url = "http://x"
    allowed_users = [1]
    history_limit = 20

    def __init__(self, tmp_path):
        self._tmp = tmp_path

    def lock_path(self):
        return str(self._tmp / "tgllm.lock")

    def state_path(self):
        return str(self._tmp / "state.json")


def test_run_refuses_second_instance(tmp_path):
    """Regression: two bots split Telegram updates, so /system looked dead."""
    from tgllm.lock import AlreadyRunning, InstanceLock

    cfg = _LockedCfg(tmp_path)
    held = InstanceLock(cfg.lock_path()).acquire()
    try:
        with pytest.raises(AlreadyRunning):
            bot.run(cfg)
    finally:
        held.release()

    # the refusal happened before any state was loaded or created
    assert not (tmp_path / "state.json").exists()


def test_run_releases_lock_when_polling_fails(monkeypatch, tmp_path):
    from tgllm.lock import InstanceLock

    class FakeApp:
        def add_handler(self, *args):
            pass

        def run_polling(self):
            raise RuntimeError("boom")

    class FakeBuilder:
        def token(self, *args):
            return self

        def post_init(self, *args):
            return self

        def concurrent_updates(self, *args):
            return self

        def build(self):
            return FakeApp()

    monkeypatch.setattr(bot, "ApplicationBuilder", lambda: FakeBuilder())
    monkeypatch.setattr(bot, "_check_backend", lambda: "fine")

    cfg = _LockedCfg(tmp_path)
    with pytest.raises(RuntimeError):
        bot.run(cfg)

    # a later start must not be blocked by a stale lock
    InstanceLock(cfg.lock_path()).acquire().release()


# ---------- command handlers ----------

class _CmdMessage:
    def __init__(self, text):
        self.text = text
        self.replies = []

    async def reply_text(self, text):
        self.replies.append(text)


def _cmd_update(text, user_id=1):
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id),
        message=_CmdMessage(text),
    )


@pytest.fixture
def bot_state(monkeypatch, tmp_path):
    from tgllm.state import ChatState

    state = ChatState(str(tmp_path / "state.json"))
    monkeypatch.setattr(bot, "STATE", state)
    monkeypatch.setattr(bot, "CFG", SimpleNamespace(allowed_users=[1],
                                                    base_url="http://x"))
    return state


def test_arg_text_handles_newline_after_command():
    """Regression: /system<newline>prompt used to drop the first words."""
    assert bot._arg_text(_cmd_update("/system You are a pirate")) == "You are a pirate"
    assert bot._arg_text(_cmd_update("/system\nYou are a pirate")) == "You are a pirate"
    assert bot._arg_text(_cmd_update("/system@MyBot\nYou are a pirate")) == "You are a pirate"
    assert bot._arg_text(_cmd_update("/system")) == ""


def test_system_set_show_clear(bot_state):
    run(bot.system_cmd(_cmd_update("/system You are a pirate"), None))
    assert bot_state.system_prompt == "You are a pirate"

    show = _cmd_update("/system")
    run(bot.system_cmd(show, None))
    assert "You are a pirate" in show.message.replies[0]

    run(bot.system_cmd(_cmd_update("/system clear"), None))
    assert bot_state.system_prompt == ""


def test_preset_save_apply_delete(bot_state):
    run(bot.preset_cmd(_cmd_update("/preset save coder You write code."), None))
    assert bot_state.presets["coder"] == "You write code."

    run(bot.preset_cmd(_cmd_update("/preset coder"), None))
    assert bot_state.system_prompt == "You write code."

    run(bot.preset_cmd(_cmd_update("/preset del coder"), None))
    assert "coder" not in bot_state.presets


def test_temp_validation(bot_state):
    run(bot.temp_cmd(_cmd_update("/temp 0.7"), None))
    assert bot_state.temperature == 0.7

    run(bot.temp_cmd(_cmd_update("/temp 3"), None))
    assert bot_state.temperature == 0.7  # rejected, unchanged

    run(bot.temp_cmd(_cmd_update("/temp default"), None))
    assert bot_state.temperature is None


def test_model_switch_rejects_unknown(bot_state, monkeypatch):
    monkeypatch.setattr(bot.llm, "list_models", lambda *a, **k: ["model-a"])

    run(bot.model_cmd(_cmd_update("/model model-a"), None))
    assert bot_state.model == "model-a"

    upd = _cmd_update("/model nope")
    run(bot.model_cmd(upd, None))
    assert bot_state.model == "model-a"
    assert "model-a" in upd.message.replies[0]


def test_model_switch_with_empty_backend_list(bot_state, monkeypatch):
    """No installed models must not leave a dangling 'Installed:' message."""
    monkeypatch.setattr(bot.llm, "list_models", lambda *a, **k: [])
    upd = _cmd_update("/model nope")
    run(bot.model_cmd(upd, None))
    assert "Installed:" not in upd.message.replies[0]
    assert "no installed models" in upd.message.replies[0]


def test_reset_and_undo(bot_state):
    bot_state.history = [{"role": "user", "content": "a"},
                         {"role": "assistant", "content": "b"},
                         {"role": "user", "content": "c"},
                         {"role": "assistant", "content": "d"}]
    run(bot.undo_cmd(_cmd_update("/undo"), None))
    assert bot_state.history == [{"role": "user", "content": "a"},
                                 {"role": "assistant", "content": "b"}]

    run(bot.reset_cmd(_cmd_update("/reset"), None))
    assert bot_state.history == []


def test_retry_regenerates_last_turn(bot_state, monkeypatch):
    bot_state.history = [{"role": "user", "content": "hi"},
                         {"role": "assistant", "content": "old"}]
    calls = []

    async def fake_generate(message):
        calls.append(message)

    monkeypatch.setattr(bot, "_generate_and_reply", fake_generate)

    async def go():
        monkeypatch.setattr(bot, "_lock", asyncio.Lock())
        await bot.retry_cmd(_cmd_update("/retry"), None)

    run(go())
    assert bot_state.history == [{"role": "user", "content": "hi"}]
    assert len(calls) == 1


def test_retry_with_nothing_to_retry(bot_state, monkeypatch):
    upd = _cmd_update("/retry")

    async def go():
        monkeypatch.setattr(bot, "_lock", asyncio.Lock())
        await bot.retry_cmd(upd, None)

    run(go())
    assert "Nothing to retry" in upd.message.replies[0]


def test_model_switch_accepts_number(bot_state, monkeypatch):
    monkeypatch.setattr(bot.llm, "list_models", lambda *a, **k: ["model-a", "model-b"])
    run(bot.model_cmd(_cmd_update("/model 2"), None))
    assert bot_state.model == "model-b"

    upd = _cmd_update("/model 9")
    run(bot.model_cmd(upd, None))
    assert bot_state.model == "model-b"
    assert "1 to 2" in upd.message.replies[0]


def test_model_default_resets_to_config(bot_state, monkeypatch):
    monkeypatch.setattr(bot, "CFG", SimpleNamespace(allowed_users=[1],
                                                    base_url="http://x",
                                                    model="model-a"))
    bot_state.model = "model-b"
    run(bot.model_cmd(_cmd_update("/model default"), None))
    assert bot_state.model == "model-a"


def test_model_list_numbers_installed(bot_state, monkeypatch):
    monkeypatch.setattr(bot.llm, "list_models", lambda *a, **k: ["model-a", "model-b"])
    upd = _cmd_update("/model")
    run(bot.model_cmd(upd, None))
    assert "1) model-a" in upd.message.replies[0]


def test_per_user_history_commands_only_touch_own_list(bot_state, monkeypatch):
    monkeypatch.setattr(bot, "CFG", SimpleNamespace(allowed_users=[1, 2],
                                                    base_url="http://x"))
    bot_state.per_user_history = True
    bot_state.active_history(1).extend([
        {"role": "user", "content": "one-u"},
        {"role": "assistant", "content": "one-a"}])
    bot_state.active_history(2).extend([
        {"role": "user", "content": "two-u"},
        {"role": "assistant", "content": "two-a"}])

    run(bot.reset_cmd(_cmd_update("/reset", user_id=1), None))
    assert bot_state.active_history(1) == []
    assert len(bot_state.active_history(2)) == 2

    run(bot.undo_cmd(_cmd_update("/undo", user_id=2), None))
    assert bot_state.active_history(2) == []


def test_generate_uses_per_user_history(monkeypatch, tmp_path):
    from tgllm.state import ChatState

    state = ChatState(str(tmp_path / "state.json"), per_user_history=True)
    state.active_history(7).append({"role": "user", "content": "seven"})
    state.active_history(8).append({"role": "user", "content": "eight"})
    monkeypatch.setattr(bot, "STATE", state)
    monkeypatch.setattr(bot, "CFG", SimpleNamespace(base_url="http://x"))
    captured = {}

    def fake_payload(model, messages, **kwargs):
        captured["messages"] = messages
        return {}

    monkeypatch.setattr(bot.llm, "build_payload", fake_payload)
    monkeypatch.setattr(bot.llm, "stream_chat", lambda *a, **k: iter([("text", "ok")]))

    message = _FakeReplyMessage()
    message.from_user = SimpleNamespace(id=7)
    run(bot._generate_and_reply(message))
    assert captured["messages"] == [{"role": "user", "content": "seven"}]


def test_generate_passes_request_settings(monkeypatch, tmp_path):
    from tgllm.state import ChatState

    state = ChatState(str(tmp_path / "state.json"))
    state.history = [{"role": "user", "content": "hi"}]
    monkeypatch.setattr(bot, "STATE", state)
    monkeypatch.setattr(bot, "CFG", SimpleNamespace(
        base_url="http://x", api_key="k", request_timeout=42,
        extra_headers={"X-Test": "1"}, max_tokens=10,
        extra_body={"top_p": 0.5}, stop_button=False))
    seen = {}

    def fake_payload(model, messages, **kwargs):
        seen["payload_kwargs"] = kwargs
        return {}

    def fake_stream(base_url, payload, **kwargs):
        seen["stream_kwargs"] = kwargs
        return iter([("text", "ok")])

    monkeypatch.setattr(bot.llm, "build_payload", fake_payload)
    monkeypatch.setattr(bot.llm, "stream_chat", fake_stream)
    run(bot._generate_and_reply(_FakeReplyMessage()))

    assert seen["payload_kwargs"]["max_tokens"] == 10
    assert seen["payload_kwargs"]["extra_body"] == {"top_p": 0.5}
    assert seen["stream_kwargs"] == {"api_key": "k", "timeout": 42,
                                     "headers": {"X-Test": "1"}}


def test_generate_error_is_actionable(bot_state, monkeypatch):
    import requests

    bot_state.history = [{"role": "user", "content": "hi"}]

    def failing(*a, **k):
        raise requests.ConnectionError("connection refused")

    monkeypatch.setattr(bot.llm, "stream_chat", failing)
    message = _FakeReplyMessage()
    run(bot._generate_and_reply(message))
    shown = message.replies[0].text
    assert "not running" in shown
    assert "http://x" in shown


class _FakeCancelToken:
    def __init__(self):
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


class _FakeQuery:
    def __init__(self, data):
        self.data = data
        self.answers = []

    async def answer(self, text=None, **kwargs):
        self.answers.append((text, kwargs))


def _callback_update(user_id, data):
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id),
        callback_query=_FakeQuery(data),
    )


def test_serialized_handler_waits_for_generation_lock(monkeypatch):
    async def handler(update, ctx):
        return "ran"

    monkeypatch.setattr(bot, "_lock", asyncio.Lock())
    wrapped = bot._serialized(handler)

    async def go():
        await bot._lock.acquire()
        task = asyncio.create_task(wrapped(None, None))
        await asyncio.sleep(0.01)
        assert not task.done()
        bot._lock.release()
        assert await task == "ran"

    run(go())


def test_stop_callback_requester_only(monkeypatch):
    token = _FakeCancelToken()
    monkeypatch.setattr(bot, "CFG", SimpleNamespace(allowed_users=[1, 2],
                                                    base_url="http://x"))
    monkeypatch.setattr(bot, "_runs", {"abc": {"token": token, "user_id": 1}})

    other = _callback_update(2, "stop:abc")
    run(bot.stop_callback(other, None))
    assert token.cancelled is False
    assert "Only the person" in other.callback_query.answers[0][0]

    owner = _callback_update(1, "stop:abc")
    run(bot.stop_callback(owner, None))
    assert token.cancelled is True
    assert owner.callback_query.answers[0][0] == "Stopping…"


def test_stop_callback_ignores_stale_id(monkeypatch):
    monkeypatch.setattr(bot, "CFG", SimpleNamespace(allowed_users=[1],
                                                    base_url="http://x"))
    monkeypatch.setattr(bot, "_runs", {})
    upd = _callback_update(1, "stop:gone")
    run(bot.stop_callback(upd, None))
    assert upd.callback_query.answers[0][0] == "Already finished"


def test_stop_keyboard_callback_data():
    keyboard = bot._stop_keyboard("abc123")
    button = keyboard.inline_keyboard[0][0]
    assert button.callback_data == "stop:abc123"
    assert "Stop" in button.text


def test_generate_streaming_keeps_stop_button(monkeypatch, tmp_path):
    """Regression: Telegram drops a keyboard when an edit omits reply_markup."""
    from tgllm.state import ChatState

    state = ChatState(str(tmp_path / "state.json"))
    state.history = [{"role": "user", "content": "hi"}]
    monkeypatch.setattr(bot, "STATE", state)
    monkeypatch.setattr(bot, "CFG", SimpleNamespace(base_url="http://x"))
    monkeypatch.setattr(bot, "_runs", {})
    monkeypatch.setattr(bot.llm, "stream_chat",
                        lambda *a, **k: iter([("text", "he"), ("text", "llo")]))
    message = _FakeReplyMessage()
    run(bot._generate_and_reply(message))

    assert message.replies[0].text == "hello"
    assert message.replies[0].edit_markups
    for markup in message.replies[0].edit_markups:
        assert markup is not None
        assert markup.inline_keyboard[0][0].callback_data.startswith("stop:")
    assert message.replies[0].markup_cleared is True


def test_clear_stop_button_ignores_not_modified(capsys):
    class AlreadyClear(FakeMessage):
        async def edit_reply_markup(self, reply_markup=None):
            raise Exception("Message is not modified: specified new message "
                            "content and reply markup are exactly the same")

    run(bot._clear_stop_button([AlreadyClear("done")]))
    assert capsys.readouterr().out == ""


def test_clear_stop_button_reports_other_errors(capsys):
    class Broken(FakeMessage):
        async def edit_reply_markup(self, reply_markup=None):
            raise Exception("boom")

    run(bot._clear_stop_button([Broken("done")]))
    assert "Could not clear stop button: boom" in capsys.readouterr().out


def test_generate_stop_saves_partial_and_clears_button(monkeypatch, tmp_path):
    from tgllm.state import ChatState

    state = ChatState(str(tmp_path / "state.json"))
    state.history = [{"role": "user", "content": "hi"}]
    monkeypatch.setattr(bot, "STATE", state)
    monkeypatch.setattr(bot, "CFG", SimpleNamespace(base_url="http://x"))
    monkeypatch.setattr(bot, "_runs", {})

    def fake_stream(*args, **kwargs):
        yield "text", "partial"
        raise bot.llm.StreamCancelled()

    monkeypatch.setattr(bot.llm, "stream_chat", fake_stream)
    message = _FakeReplyMessage()
    run(bot._generate_and_reply(message))

    assert state.history[-1] == {"role": "assistant", "content": "partial"}
    assert "Stopped" in message.replies[0].text
    assert "partial" in message.replies[0].text
    assert message.replies[0].markup_cleared is True
    assert bot._runs == {}


def test_generate_stop_before_token_saves_nothing(monkeypatch, tmp_path):
    from tgllm.state import ChatState

    state = ChatState(str(tmp_path / "state.json"))
    state.history = [{"role": "user", "content": "hi"}]
    monkeypatch.setattr(bot, "STATE", state)
    monkeypatch.setattr(bot, "CFG", SimpleNamespace(base_url="http://x"))
    monkeypatch.setattr(bot, "_runs", {})

    def fake_stream(*args, **kwargs):
        raise bot.llm.StreamCancelled()
        yield  # pragma: no cover

    monkeypatch.setattr(bot.llm, "stream_chat", fake_stream)
    message = _FakeReplyMessage()
    run(bot._generate_and_reply(message))

    assert state.history == [{"role": "user", "content": "hi"}]
    assert "Stopped" in message.replies[0].text
    assert message.replies[0].markup_cleared is True
    assert bot._runs == {}


def test_generate_normal_completion_clears_stop_button(monkeypatch, tmp_path):
    from tgllm.state import ChatState

    state = ChatState(str(tmp_path / "state.json"))
    state.history = [{"role": "user", "content": "hi"}]
    monkeypatch.setattr(bot, "STATE", state)
    monkeypatch.setattr(bot, "CFG", SimpleNamespace(base_url="http://x"))
    monkeypatch.setattr(bot, "_runs", {})
    monkeypatch.setattr(bot.llm, "stream_chat",
                        lambda *a, **k: iter([("text", "hello")]))
    message = _FakeReplyMessage()
    run(bot._generate_and_reply(message))
    assert message.replies[0].text == "hello"
    assert message.replies[0].markup_cleared is True
    assert bot._runs == {}


def test_generate_registers_real_cancel_token(monkeypatch, tmp_path):
    from tgllm.state import ChatState

    state = ChatState(str(tmp_path / "state.json"))
    state.history = [{"role": "user", "content": "hi"}]
    monkeypatch.setattr(bot, "STATE", state)
    monkeypatch.setattr(bot, "CFG", SimpleNamespace(base_url="http://x"))
    monkeypatch.setattr(bot, "_runs", {})
    captured = {}

    def fake_stream(*args, **kwargs):
        captured["cancel"] = kwargs.get("cancel")
        return iter([])

    monkeypatch.setattr(bot.llm, "stream_chat", fake_stream)
    run(bot._generate_and_reply(_FakeReplyMessage()))
    assert isinstance(captured["cancel"], bot.llm.CancelToken)
    assert bot._runs == {}


def test_generate_stop_disabled_has_no_keyboard(monkeypatch, tmp_path):
    from tgllm.state import ChatState

    state = ChatState(str(tmp_path / "state.json"))
    state.history = [{"role": "user", "content": "hi"}]
    monkeypatch.setattr(bot, "STATE", state)
    monkeypatch.setattr(bot, "CFG", SimpleNamespace(base_url="http://x",
                                                    stop_button=False))
    monkeypatch.setattr(bot, "_runs", {})
    monkeypatch.setattr(bot.llm, "stream_chat",
                        lambda *a, **k: iter([("text", "hello")]))
    message = _FakeReplyMessage()
    run(bot._generate_and_reply(message))
    assert message.replies[0].reply_markup is None
    assert message.replies[0].markup_cleared is False
    assert bot._runs == {}


def test_generate_sends_system_prompt_and_current_turn(bot_state, monkeypatch):
    bot_state.system_prompt = "You are terse."
    bot_state.history = [{"role": "user", "content": "hi"}]
    captured = {}

    def fake_payload(model, messages, **kwargs):
        captured["messages"] = messages
        return {}

    monkeypatch.setattr(bot.llm, "build_payload", fake_payload)
    monkeypatch.setattr(bot.llm, "stream_chat",
                        lambda *a, **k: iter([("text", "hello")]))
    run(bot._generate_and_reply(_FakeReplyMessage()))

    assert captured["messages"] == [
        {"role": "system", "content": "You are terse."},
        {"role": "user", "content": "hi"},
    ]
