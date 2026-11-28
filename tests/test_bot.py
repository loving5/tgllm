"""Tests for bot message-delivery helpers (no Telegram network involved)."""

import asyncio

from tgllm import bot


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