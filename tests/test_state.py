from tgllm.state import ChatState
import json
import os

import pytest


def test_state_roundtrip(tmp_path):
    path = str(tmp_path / "state.json")
    s = ChatState(path)
    s.model = "test-model:latest"
    s.system_prompt = "You are terse."
    s.think = False
    s.temperature = 0.7
    s.presets["coder"] = "You write code."
    s.history = [{"role": "user", "content": "hi"},
                 {"role": "assistant", "content": "hello"}]
    s.save()

    s2 = ChatState(path)
    s2.load()
    assert s2.model == "test-model:latest"
    assert s2.system_prompt == "You are terse."
    assert s2.think is False
    assert s2.temperature == 0.7
    assert s2.presets == {"coder": "You write code."}
    assert len(s2.history) == 2

    msgs = s2.messages()
    assert msgs[0] == {"role": "system", "content": "You are terse."}
    assert len(msgs) == 3


def test_history_limit_enforced(tmp_path):
    path = str(tmp_path / "state.json")
    s = ChatState(path, history_limit=4)
    s.history = [{"role": "user", "content": str(i)} for i in range(10)]
    s.save()
    s2 = ChatState(path, history_limit=4)
    s2.load()
    assert len(s2.history) == 4
    assert s2.history[-1]["content"] == "9"


def test_load_missing_file(tmp_path):
    s = ChatState(str(tmp_path / "nope.json"))
    s.load()  # should not raise
    assert s.history == []


def test_window_never_starts_with_assistant(tmp_path):
    s = ChatState(str(tmp_path / "state.json"), history_limit=3)
    s.history = [
        {"role": "user", "content": "u0"},
        {"role": "assistant", "content": "a0"},
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1"},
    ]
    assert s.messages() == [
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1"},
    ]


def test_zero_history_limit_keeps_no_history_but_sends_current_turn(tmp_path):
    path = str(tmp_path / "state.json")
    s = ChatState(path, history_limit=0)
    s.history = [{"role": "user", "content": "hi"}]
    # context is off, but the turn being answered must still be sent
    assert s.messages() == [{"role": "user", "content": "hi"}]
    s.save()
    s2 = ChatState(path, history_limit=0)
    s2.load()
    assert s2.history == []
    assert s2.messages() == []


def test_load_ignores_wrong_value_types(tmp_path):
    """Hand-edited state must not push strings/bools into the request."""
    path = str(tmp_path / "state.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"model": 7, "system_prompt": 5, "think": "false",
                   "temperature": "hot", "history": ["nope", {"role": "user"}],
                   "presets": ["x"]}, f)
    s = ChatState(path)
    s.load()
    assert s.model == ""
    assert s.system_prompt == ""
    assert s.think is True
    assert s.temperature is None
    assert s.history == [{"role": "user"}]
    assert s.presets == {}

    # valid values are still restored
    s.think = False
    s.temperature = 0.5
    s.system_prompt = "be nice"
    s.save()
    s2 = ChatState(path)
    s2.load()
    assert (s2.think, s2.temperature, s2.system_prompt) == (False, 0.5, "be nice")


def test_per_user_histories_are_isolated(tmp_path):
    path = str(tmp_path / "state.json")
    s = ChatState(path, per_user_history=True)
    s.active_history(1).append({"role": "user", "content": "one"})
    s.active_history(2).append({"role": "user", "content": "two"})
    assert s.messages(1) == [{"role": "user", "content": "one"}]
    assert s.messages(2) == [{"role": "user", "content": "two"}]
    assert s.history == []

    s.save()
    s2 = ChatState(path)
    s2.load()
    assert s2.per_user_history is True
    assert s2.messages(1) == [{"role": "user", "content": "one"}]
    assert s2.messages(2) == [{"role": "user", "content": "two"}]


def test_per_user_history_limit_applies_per_user(tmp_path):
    path = str(tmp_path / "state.json")
    s = ChatState(path, history_limit=2, per_user_history=True)
    s.active_history(1).extend([
        {"role": "user", "content": "a"},
        {"role": "assistant", "content": "b"},
        {"role": "user", "content": "c"},
    ])
    s.save()
    s2 = ChatState(path, history_limit=2)
    s2.load()
    # the limit and "never start with an assistant turn" apply per user
    assert s2.messages(1) == [{"role": "user", "content": "c"}]


def test_default_state_file_has_no_per_user_keys(tmp_path):
    path = str(tmp_path / "state.json")
    s = ChatState(path)
    s.history = [{"role": "user", "content": "hi"}]
    s.save()
    data = json.loads(open(path, encoding="utf-8").read())
    assert "histories" not in data
    assert "per_user_history" not in data


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions only")
def test_state_file_is_owner_only(tmp_path):
    path = str(tmp_path / "state.json")
    ChatState(path).save()
    assert (os.stat(path).st_mode & 0o777) == 0o600
