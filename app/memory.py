"""Has the C library give memory back.

A worker answers on forty threads, and glibc gives threads heaps of their own,
up to eight for each processor of the machine, which on a shared host is
hundreds. Memory freed in one is not used by another, and is only returned
from its very end, so a worker that once had forty rankings in hand keeps
room for forty from then on. Two heaps are plenty for work that mostly waits
for the database.

The other two settings are the library's own starting values, said out loud:
left alone it raises them whenever something big is freed, after which big
blocks come from the heaps as well and stay there.
"""

import ctypes
import sys

# malloc.h
_TRIM_THRESHOLD, _MMAP_THRESHOLD, _ARENA_MAX = -1, -3, -8

HEAPS = 2
BIG = 128 * 1024


def give_back():
    """Hand what has been let go of back to the system: after a load that
    needed far more than it leaves behind (app/lists.py)."""
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def keep_small():
    """Called once, before any thread is started. Does nothing where the C
    library is not glibc. Returns whether it did."""
    if not sys.platform.startswith("linux"):
        return False
    mallopt = getattr(ctypes.CDLL(None), "mallopt", None)
    if mallopt is None:
        return False
    return all([mallopt(_ARENA_MAX, HEAPS), mallopt(_MMAP_THRESHOLD, BIG), mallopt(_TRIM_THRESHOLD, BIG)])
