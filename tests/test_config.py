import json
import os

import pytest

from tgllm.config import (Config, ConfigError, DEFAULT_BASE_URL,
                          default_config_path, migrate_legacy_config)


def test_default_config_path_is_not_doubled():
    """Regression: platformdirs appended appauthor=appname, giving
    %LOCALAPPDATA%\\tgllm\\tgllm\\config.json."""
    parent = os.path.basename(os.path.dirname(default_config_path()))
    assert parent.lower() == "tgllm"


def test_migrate_legacy_config(tmp_path):
    legacy_dir = tmp_path / "legacy" / "tgllm"
    legacy_dir.mkdir(parents=True)
    (legacy_dir / "config.json").write_text('{"token": "t"}', encoding="utf-8")
    (legacy_dir / "state.json").write_text('{"history": [1]}', encoding="utf-8")

    new_config = tmp_path / "new" / "tgllm" / "config.json"
    assert migrate_legacy_config(str(new_config),
                                 str(legacy_dir / "config.json")) is True
    assert json.loads(new_config.read_text(encoding="utf-8"))["token"] == "t"
    new_state = new_config.parent / "state.json"
    assert json.loads(new_state.read_text(encoding="utf-8"))["history"] == [1]

    # second run is a no-op
    assert migrate_legacy_config(str(new_config),
                                 str(legacy_dir / "config.json")) is False


def test_migrate_legacy_config_absent(tmp_path):
    assert migrate_legacy_config(str(tmp_path / "new.json"),
                                 str(tmp_path / "missing.json")) is False


def test_lock_path_lives_next_to_config(tmp_path):
    cfg = Config(str(tmp_path / "config.json"))
    assert cfg.lock_path() == str(tmp_path / "tgllm.lock")


def test_save_with_relative_path(tmp_path, monkeypatch):
    """Regression: makedirs('') crashed when --config was a relative filename."""
    monkeypatch.chdir(tmp_path)
    cfg = Config("config.json")
    cfg.token = "abc"
    cfg.allowed_users = [1]
    cfg.save()
    assert (tmp_path / "config.json").exists()
    assert cfg.state_path() == str(tmp_path / "state.json")


def test_malformed_json_raises_config_error(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{ not valid json", encoding="utf-8")
    with pytest.raises(ConfigError):
        Config(str(path)).load()


def test_invalid_field_types_raise_config_error(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"allowed_users": ["not-a-number"]}), encoding="utf-8")
    with pytest.raises(ConfigError):
        Config(str(path)).load()


def test_allowed_users_must_be_a_list(tmp_path):
    """Regression: a string was iterated into single digits, locking everyone out."""
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"allowed_users": "12345"}), encoding="utf-8")
    with pytest.raises(ConfigError):
        Config(str(path)).load()


def test_token_must_be_a_string(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"token": 123, "allowed_users": [1]}),
                    encoding="utf-8")
    with pytest.raises(ConfigError):
        Config(str(path)).load()


def test_missing_file_is_fine(tmp_path):
    cfg = Config(str(tmp_path / "nope.json"))
    assert cfg.load() is False
    assert cfg.base_url == DEFAULT_BASE_URL
    assert cfg.allowed_users == []


def test_legacy_owner_id_migrated(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"token": "t", "owner_id": 42}), encoding="utf-8")
    cfg = Config(str(path))
    cfg.load()
    assert cfg.allowed_users == [42]


def test_env_overrides(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"token": "file-token", "allowed_users": [1]}),
                    encoding="utf-8")
    monkeypatch.setenv("TGLLM_TOKEN", "env-token")
    monkeypatch.setenv("TGLLM_ALLOWED_USERS", "7, 8")
    monkeypatch.setenv("TGLLM_BASE_URL", "http://example:1234/v1/")
    cfg = Config(str(path))
    cfg.load()
    assert cfg.token == "env-token"
    assert cfg.allowed_users == [7, 8]
    assert cfg.base_url == "http://example:1234/v1"


def test_bad_allowed_users_env_raises(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("TGLLM_ALLOWED_USERS", "1,oops")
    with pytest.raises(ConfigError):
        Config(str(path)).load()


def test_masked_token_never_leaks_full_value():
    cfg = Config("unused.json")
    cfg.token = "fake-token-abcdef"
    masked = cfg.masked_token()
    assert masked != cfg.token
    assert cfg.token not in masked
    assert masked.startswith(cfg.token[:4])
    cfg.token = ""
    assert cfg.masked_token() == "(not set)"