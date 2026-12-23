"""Vectors on disk: shards while a run is going, one array per table after.

A city's folder holds comments/ and threads/. In each:

    ids.json          the ids the run set out to embed, sorted bytewise and
                      fixed before the first request, so a shard number means
                      the same rows on every restart
    shards/00012.npz  ids, hashes and vectors of one slice of that list
    comments.npy      after consolidation: float16 (n, 1024), little-endian
    comments_ids.npy  bytes (S), the same row order, sorted
    comments_hash.npy input_hash as 64 hex bytes, the same row order
    manifest.json

Every file is written beside its name and renamed over it, so a file that
exists is whole, and a killed run loses only the shards it was on.
"""

import json
import os
import time

import numpy as np

SHARD = 2048            # 16 requests of 128, about $0.001; a kill costs the shards on the wire
DTYPE = np.dtype("<f2")  # pgvector's halfvec, byte for byte once read


def _replace(tmp, path):
    # Windows refuses to rename over a file a virus scanner or another
    # process has open for a moment; that passes.
    for wait in (0.1, 0.5, 2, 5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(wait)
    os.replace(tmp, path)


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)
    _replace(tmp, path)


def read_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_npy(path, arr):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        np.save(f, arr)
    _replace(tmp, path)


def to_half(vecs):
    """Float lists to float16 the way they would reach a halfvec column:
    through float32, which is what Postgres parses the text into first."""
    return np.asarray(vecs, dtype=np.float32).astype(DTYPE)


class Table:
    """One city's comments or threads folder."""

    def __init__(self, root, subreddit, name):
        self.subreddit, self.name = subreddit, name
        self.dir = os.path.join(root, subreddit, name)
        self.shards = os.path.join(self.dir, "shards")

    def path(self, suffix):
        return os.path.join(self.dir, suffix)

    # --- the plan ---
    def plan(self, ids=None):
        """The id list, saved on first call and only read after that."""
        saved = read_json(self.path("ids.json"))
        if saved is None:
            if ids is None:
                return None
            saved = sorted(set(ids), key=lambda s: s.encode())
            os.makedirs(self.shards, exist_ok=True)
            write_json(self.path("ids.json"), saved)
        return saved

    def slices(self, size=SHARD):
        ids = self.plan() or []
        return [(k, ids[i:i + size]) for k, i in enumerate(range(0, len(ids), size))]

    # --- shards ---
    def shard_path(self, k):
        return os.path.join(self.shards, f"{k:05d}.npz")

    def write_shard(self, k, ids, hashes, vecs, failed=()):
        """failed: (id, message) for rows with no vector, kept with the shard
        so nothing planned goes missing without a reason beside it."""
        vecs = np.asarray(vecs, dtype=DTYPE)
        if not len(ids) == len(hashes) == len(vecs):
            raise ValueError("ids, hashes and vectors differ in length")
        os.makedirs(self.shards, exist_ok=True)
        path = self.shard_path(k)
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            np.savez(f, ids=np.array(ids, dtype="S"), hashes=np.array(hashes, dtype="S64"),
                     vecs=vecs, failed=np.array(json.dumps(list(failed))))
        _replace(tmp, path)

    def pending(self, size=SHARD):
        return [(k, ids) for k, ids in self.slices(size) if not os.path.exists(self.shard_path(k))]

    # --- consolidation ---
    def consolidate(self, manifest, size=SHARD):
        """One array from all the shards, checked against the plan: every
        planned id is a row or a recorded failure, once."""
        slices = self.slices(size)
        if self.pending(size):
            raise RuntimeError(f"{self.dir}: {len(self.pending(size))} shard(s) still to do")
        ids, hashes, failed, counts = [], [], [], []
        dims = manifest["dims"]
        for k, want in slices:
            with np.load(self.shard_path(k)) as z:
                got = [i.decode() for i in z["ids"]]
                bad = json.loads(str(z["failed"]))
                if sorted(got + [b[0] for b in bad]) != sorted(want):
                    raise RuntimeError(f"{self.shard_path(k)} does not hold the ids planned for it")
                ids += got
                hashes += list(z["hashes"])
                failed += bad
                counts.append(len(got))
        order = np.argsort(np.array(ids, dtype="S"), kind="stable") if ids else np.array([], int)
        if len(ids) and (order != np.arange(len(ids))).any():
            raise RuntimeError(f"{self.dir}: shards are not in id order")
        tmp = self.path(f"{self.name}.npy.tmp")
        out = np.lib.format.open_memmap(tmp, mode="w+", dtype=DTYPE, shape=(len(ids), dims))
        at = 0
        for (k, _), n in zip(slices, counts):
            with np.load(self.shard_path(k)) as z:
                out[at:at + n] = z["vecs"]
            at += n
        out.flush()
        out._mmap.close()
        del out
        _replace(tmp, self.path(f"{self.name}.npy"))
        write_npy(self.path(f"{self.name}_ids.npy"), np.array(ids, dtype="S"))
        write_npy(self.path(f"{self.name}_hash.npy"), np.array(hashes, dtype="S64"))
        write_json(self.path("manifest.json"),
                   {**manifest, "count": len(ids), "planned": sum(len(w) for _, w in slices),
                    "failed": failed, "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        return len(ids), failed

    def done(self):
        return os.path.exists(self.path("manifest.json"))

    def drop_shards(self):
        """The shards repeat what the one array holds; free the disk."""
        if not self.done():
            raise RuntimeError("not consolidated")
        for f in os.listdir(self.shards):
            os.remove(os.path.join(self.shards, f))

    def load(self):
        """(ids, vectors): ids as a bytes array, vectors memory-mapped."""
        return (np.load(self.path(f"{self.name}_ids.npy")),
                np.load(self.path(f"{self.name}.npy"), mmap_mode="r"))

    def hashes(self):
        return np.load(self.path(f"{self.name}_hash.npy"))
