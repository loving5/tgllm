from tgllm.state import ChatState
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


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions only")
def test_state_file_is_owner_only(tmp_path):
    path = str(tmp_path / "state.json")
    ChatState(path).save()
    assert (os.stat(path).st_mode & 0o777) == 0o600
