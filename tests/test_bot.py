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

    async def edit_text(self, text):
        self.edit_count += 1
        m = FakeMessage(text)
        m.edit_count = self.edit_count
        return m

    async def delete(self):
        self.deleted = True


class FakeReplyTo:
    def __init__(self):
        self.sent = []

    async def reply_text(self, text):
        m = FakeMessage(text)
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


class _FakeChat:
    async def send_action(self, *args, **kwargs):
        pass


class _FakeReplyMessage:
    def __init__(self):
        self.chat = _FakeChat()
        self.replies = []

    async def reply_text(self, text):
        m = FakeMessage(text)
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
