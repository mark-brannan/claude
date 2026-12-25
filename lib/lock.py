"""An exclusive file lock, for the Python tools and hooks. Imported, never
run directly; stdlib only.

flock(2) on an open descriptor: the kernel drops it when the descriptor
closes or the process exits, so a killed writer never leaves a stale lock.
The one home for this helper (dotfiles#517); bin/agent-decision,
bin/heavy-job, bin/work-item, lib/critical_review.py and hooks/curia-roll.py
use it.
"""
import contextlib
import fcntl
import os
import time


def acquire(fd, wait=None, shared=False):
    """Take an exclusive lock on fd, or with shared one that other shared
    holders may hold too. wait=None blocks until it is free; otherwise retry
    once a second for up to `wait` seconds. True when held."""
    how = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
    if wait is None:
        fcntl.flock(fd, how)
        return True
    for left in range(max(0, int(wait)), -1, -1):
        try:
            fcntl.flock(fd, how | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if left:
                time.sleep(1)
    return False


def held(path):
    """True when an open of path other than this probe holds its lock: another
    process's, or another descriptor in this one. False for a missing path."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except FileNotFoundError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except BlockingIOError:
        return True
    finally:
        os.close(fd)


@contextlib.contextmanager
def locked(path, flags=os.O_RDWR | os.O_CREAT, mode=0o644):
    """Open path with flags, hold an exclusive lock, yield the descriptor,
    and close it (which releases the lock) on the way out."""
    fd = os.open(path, flags, mode)
    try:
        acquire(fd)
        yield fd
    finally:
        os.close(fd)
