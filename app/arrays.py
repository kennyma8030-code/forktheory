"""Named numpy arrays in one file, opened without reading them.

Search keeps a city as a few dozen arrays. In one file, each aligned, they are
memory-mapped: opening costs nothing, both web processes share one copy in
memory, and a part nobody asks for is never read from the disk.

    8 bytes    the length of the header
    header     JSON: {name: [dtype, shape, offset]}, offsets from the end of it
    arrays     each at a multiple of 64
"""

import json
import mmap
import os

# One thread for each matrix product. The pieces here are small, and a
# container that may use four processors but sees twenty has the idle threads
# spend its whole share on waiting for one another: a search took 98 ms with
# them and takes 8 without. Read by numpy when it is first imported.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import numpy as np  # noqa: E402

ALIGN = 64


def pack(arrays):
    """The file's bytes for {name: array}."""
    head, at, parts = {}, 0, []
    for name, a in arrays.items():
        a = np.ascontiguousarray(a)
        if a.dtype.byteorder == ">":
            a = a.astype(a.dtype.newbyteorder("<"))
        head[name] = [a.dtype.str, list(a.shape), at]
        pad = -a.nbytes % ALIGN
        parts += [a.tobytes(), b"\0" * pad]
        at += a.nbytes + pad
    header = json.dumps(head).encode()
    header += b" " * (-(8 + len(header)) % ALIGN)
    return b"".join([len(header).to_bytes(8, "little"), header, *parts])


def unpack(buffer):
    """{name: array} over `buffer` (bytes, or a memory map): views, not copies."""
    start = 8 + int.from_bytes(buffer[:8], "little")
    out = {}
    for name, (dtype, shape, at) in json.loads(bytes(buffer[8:start])).items():
        n = int(np.prod(shape, dtype=np.int64))
        out[name] = np.frombuffer(buffer, np.dtype(dtype), n, start + at).reshape(shape)
    return out


def open_file(path):
    """{name: array} mapped from a file. The map lives as long as an array does."""
    with open(path, "rb") as f:
        return unpack(mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ))


def strings(texts):
    """[text] as (uint8 bytes, int64 offsets), one more offset than texts."""
    raw = [t.encode("utf-8") for t in texts]
    at = np.zeros(len(raw) + 1, np.int64)
    if raw:
        np.cumsum([len(r) for r in raw], out=at[1:])
    return np.frombuffer(b"".join(raw), np.uint8), at


def find(blob, at, text):
    """The index of `text` among strings() that were in order, or -1."""
    want, a, b = text.encode("utf-8"), 0, len(at) - 1
    while a < b:
        m = (a + b) // 2
        if blob[at[m]:at[m + 1]].tobytes() < want:
            a = m + 1
        else:
            b = m
    return a if a < len(at) - 1 and blob[at[a]:at[a + 1]].tobytes() == want else -1


def groups(owner, n):
    """Where each of n owners' items start once the items are in order of
    owner: int32 (n + 1). `owner` is each item's, in any order."""
    return np.concatenate([[0], np.cumsum(np.bincount(owner, minlength=n))]).astype(np.int32)


def spans(starts, which):
    """The indices of every item of the owners `which`, given groups()."""
    a, n = starts[which].astype(np.int64), (starts[np.asarray(which) + 1] - starts[which]).astype(np.int64)
    if not len(a) or not n.sum():
        return np.empty(0, np.int64)
    return np.repeat(a - np.concatenate([[0], np.cumsum(n)[:-1]]), n) + np.arange(n.sum())
