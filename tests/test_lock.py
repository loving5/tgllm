"""Single-instance lock: a second bot must refuse to start."""

import pytest

from tgllm.lock import AlreadyRunning, InstanceLock


def test_second_acquire_is_refused(tmp_path):
    path = str(tmp_path / "tgllm.lock")
    first = InstanceLock(path).acquire()
    try:
        with pytest.raises(AlreadyRunning) as err:
            InstanceLock(path).acquire()
        assert path in str(err.value)
        assert "already running" in str(err.value)
    finally:
        first.release()


def test_release_allows_acquire_again(tmp_path):
    path = str(tmp_path / "tgllm.lock")
    InstanceLock(path).acquire().release()
    InstanceLock(path).acquire().release()


def test_context_manager_releases(tmp_path):
    path = str(tmp_path / "tgllm.lock")
    with InstanceLock(path):
        pass
    lock = InstanceLock(path).acquire()
    lock.release()


def test_acquire_creates_missing_directory(tmp_path):
    path = str(tmp_path / "sub" / "dir" / "tgllm.lock")
    InstanceLock(path).acquire().release()
    assert (tmp_path / "sub" / "dir" / "tgllm.lock").exists()