import json
import os

import pytest

from tgllm.config import (Config, ConfigError, DEFAULT_BASE_URL,
                          default_config_path, migrate_legacy_config,
                          normalize_base_url)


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


# ---------- backend URL normalization ----------

def test_normalize_base_url_strips_endpoint_suffixes():
    assert normalize_base_url("http://h:1/v1/models") == ("http://h:1/v1", True)
    assert normalize_base_url("http://h:1/v1/chat/completions") == (
        "http://h:1/v1", True)
    assert normalize_base_url("http://h:1/v1/") == ("http://h:1/v1", True)
    assert normalize_base_url("  http://h:1/v1  ") == ("http://h:1/v1", True)
    assert normalize_base_url("http://h:1//v1") == ("http://h:1/v1", True)
    assert normalize_base_url("http://h:1/v1") == ("http://h:1/v1", False)


def test_normalize_base_url_leaves_query_alone():
    assert normalize_base_url("http://h:1/v1?x=1") == ("http://h:1/v1?x=1", False)
    assert normalize_base_url("http://h:1/v1/models?x=1") == (
        "http://h:1/v1?x=1", True)
    assert normalize_base_url("") == ("", False)


def test_config_load_normalizes_base_url_and_flags_it(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "token": "t", "allowed_users": [1],
        "base_url": "http://h:8787/v1/models"}), encoding="utf-8")
    cfg = Config(str(path))
    cfg.load()
    assert cfg.base_url == "http://h:8787/v1"
    assert cfg.base_url_was_normalized is True


def test_config_load_clean_url_is_not_flagged(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "token": "t", "allowed_users": [1],
        "base_url": "http://h:8787/v1"}), encoding="utf-8")
    cfg = Config(str(path))
    cfg.load()
    assert cfg.base_url_was_normalized is False


# ---------- optional config fields ----------

def test_api_key_load_save_and_mask(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "token": "t", "allowed_users": [1], "api_key": "k" * 12}),
        encoding="utf-8")
    cfg = Config(str(path))
    cfg.load()
    assert cfg.api_key == "k" * 12
    masked = cfg.masked_api_key()
    assert cfg.api_key not in masked
    assert masked.startswith("kkkk")
    cfg.save()
    assert json.loads(path.read_text(encoding="utf-8"))["api_key"] == "k" * 12
    cfg.api_key = ""
    assert cfg.masked_api_key() == "(not set)"


def test_api_key_env_override(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"token": "t", "allowed_users": [1]}),
                    encoding="utf-8")
    monkeypatch.setenv("TGLLM_API_KEY", "env-key")
    cfg = Config(str(path))
    cfg.load()
    assert cfg.api_key == "env-key"


def test_request_tuning_defaults_and_roundtrip(tmp_path, monkeypatch):
    for key in ("TGLLM_REQUEST_TIMEOUT", "TGLLM_MAX_TOKENS"):
        monkeypatch.delenv(key, raising=False)
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"token": "t", "allowed_users": [1]}),
                    encoding="utf-8")
    cfg = Config(str(path))
    cfg.load()
    assert cfg.request_timeout == 900
    assert cfg.max_tokens is None
    assert cfg.extra_body == {}
    assert cfg.extra_headers == {}
    assert cfg.per_user_history is False
    assert cfg.stop_button is True

    cfg.request_timeout = 30
    cfg.max_tokens = 128
    cfg.extra_body = {"top_p": 0.9}
    cfg.extra_headers = {"X-Test": "1"}
    cfg.per_user_history = True
    cfg.stop_button = False
    cfg.save()

    cfg2 = Config(str(path))
    cfg2.load()
    assert cfg2.request_timeout == 30
    assert cfg2.max_tokens == 128
    assert cfg2.extra_body == {"top_p": 0.9}
    assert cfg2.extra_headers == {"X-Test": "1"}
    assert cfg2.per_user_history is True
    assert cfg2.stop_button is False


def test_request_tuning_env_overrides(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"token": "t", "allowed_users": [1]}),
                    encoding="utf-8")
    monkeypatch.setenv("TGLLM_REQUEST_TIMEOUT", "12.5")
    monkeypatch.setenv("TGLLM_MAX_TOKENS", "64")
    cfg = Config(str(path))
    cfg.load()
    assert cfg.request_timeout == 12.5
    assert cfg.max_tokens == 64


def test_invalid_optional_fields_raise_config_error(tmp_path):
    bad_values = [
        {"request_timeout": "soon"},
        {"request_timeout": 0},
        {"max_tokens": "lots"},
        {"max_tokens": True},
        {"extra_body": []},
        {"extra_headers": "x"},
        {"per_user_history": "yes"},
        {"stop_button": "yes"},
        {"api_key": 5},
    ]
    for bad in bad_values:
        path = tmp_path / "config.json"
        data = {"token": "t", "allowed_users": [1]}
        data.update(bad)
        path.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(ConfigError):
            Config(str(path)).load()


def test_bad_timeout_env_raises(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("TGLLM_REQUEST_TIMEOUT", "soon")
    with pytest.raises(ConfigError):
        Config(str(path)).load()