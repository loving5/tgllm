"""Atomic JSON writes, shared by the config and state files."""

import json
import os
import tempfile


def write_json_atomic(path, data, *, ensure_ascii=True, mode=0o600):
    """Write `data` to `path` without ever leaving a half-written file.

    The data goes to a temp file in the same directory, is flushed to disk,
    made owner-only on POSIX, and then atomically swapped into place. If
    anything fails, the original file is left untouched.
    """
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tgllm-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=ensure_ascii)
            f.flush()
            os.fsync(f.fileno())
        if os.name == "posix":
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise