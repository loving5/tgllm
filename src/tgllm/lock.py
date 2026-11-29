"""Single-instance guard.

Two bots polling the same Telegram token make Telegram split updates between
them: one process handles ``/system`` while the other answers the next message
from stale in-memory state, so the command looks broken. Hold an OS-level lock
for the lifetime of the bot so a second launch fails loudly instead.
"""

import os

if os.name == "nt":
    import msvcrt

    def _lock(fh):
        # LK_NBLCK is non-blocking: it raises OSError if someone else holds it.
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(fh):
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(fh):
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fh):
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


class AlreadyRunning(Exception):
    """Another tgllm process is holding the instance lock."""

    def __init__(self, path):
        self.path = path
        super().__init__("another tgllm instance is already running (lock file: "
                         + path + ")")


class InstanceLock:
    """Exclusive lock on a file, held until release() or process exit.

    The lock is advisory but OS-enforced: a second process (or a second handle
    in the same process) cannot take it. The file is created if missing; it is
    deliberately left on disk after release, deleting it would race.
    """

    def __init__(self, path):
        self.path = path
        self._fh = None

    def acquire(self):
        """Take the lock. Raises AlreadyRunning if another instance holds it."""
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            _lock(fh)
        except OSError:
            fh.close()
            raise AlreadyRunning(self.path) from None
        self._fh = fh
        return self

    def release(self):
        if self._fh is None:
            return
        try:
            _unlock(self._fh)
        except OSError:
            pass  # closing the handle releases the lock anyway
        self._fh.close()
        self._fh = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()