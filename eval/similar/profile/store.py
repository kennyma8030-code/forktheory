"""Embedding vectors, bought once each and kept by the hash of their text.

The model, endpoint and cut are the site's own (embedding.py at the repo root).
What has been spent is read back from the ledger at the start of every run, so
the cap covers all rounds together and not each run by itself.
"""

import concurrent.futures
import contextlib
import json
import os
import threading
import time

import numpy as np
from dotenv import dotenv_values

import facts
import embedding

CAP = 0.40
ENV = "C:/Users/km/foodnyc/.env"
VEC, KEYS, LEDGER = (facts.WORK / n for n in ("vectors.f16", "vectors.keys", "ledger.jsonl"))
THREADS = 4             # waiting on the network, not computing


def spent():
    if not LEDGER.exists():
        return 0.0
    return sum(json.loads(x)["usd"] for x in LEDGER.read_text(encoding="utf-8").splitlines() if x.strip())


def _index():
    if not KEYS.exists():
        return {}
    return {k: i for i, k in enumerate(KEYS.read_text().split())}


def _read(rows):
    """The rows asked for and no others. Not a memmap: on a machine this full,
    Windows refuses to map a file that size."""
    out, size = np.empty((len(rows), embedding.DIMS), np.float32), embedding.DIMS * 2
    with open(VEC, "rb") as f:
        for i in np.argsort(rows):
            f.seek(rows[i] * size)
            out[i] = np.frombuffer(f.read(size), np.float16)
    return out


def get(texts, note=""):
    """float32 unit vectors, one row per text; buys only those never seen."""
    hashes = [embedding.input_hash(t) for t in texts]
    have = _index()
    todo = {h: t for h, t in zip(hashes, texts) if h not in have}
    if todo:
        buy(todo, note)
        have = _index()
    v = _read([have[h] for h in hashes])
    return v / np.linalg.norm(v, axis=1, keepdims=True)


@contextlib.contextmanager
def _alone():
    """One process appends at a time. Two did once, each counted the rows before
    the other had written, and vectors ended up under other texts' hashes."""
    path = facts.WORK / "vectors.lock"
    for _ in range(600):
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL))
            break
        except (FileExistsError, PermissionError):
            time.sleep(0.1)
    else:
        raise RuntimeError(f"{path} has been held for a minute; delete it if no run is going")
    try:
        yield
    finally:
        os.remove(path)


def buy(todo, note):
    if not os.environ.get("OPENROUTER_API_KEY"):
        os.environ["OPENROUTER_API_KEY"] = dotenv_values(ENV)["OPENROUTER_API_KEY"]
    budget = embedding.Budget(CAP - spent())
    items, lock = list(todo.items()), threading.Lock()
    batches = [items[i:i + embedding.DOC_BATCH] for i in range(0, len(items), embedding.DOC_BATCH)]
    logged = [0.0, 0]

    def one(batch):
        got = embedding.embed_batch([t for _, t in batch], budget)
        good = [(h, v) for (h, _), (v, err) in zip(batch, got) if v is not None and np.isfinite(v).all()]
        with lock, _alone():
            # Vectors first, keys second: a crash between them leaves extra
            # bytes, which the next append trims, never a key with no vector.
            n = len(_index())
            with open(VEC, "r+b" if VEC.exists() else "w+b") as f:
                f.truncate(n * embedding.DIMS * 2)
                f.seek(0, 2)
                f.write(np.asarray([v for _, v in good], dtype=np.float16).tobytes())
            with open(KEYS, "a") as f:
                f.write("".join(h + "\n" for h, _ in good))
            usd, tokens = budget.spent - logged[0], budget.tokens - logged[1]
            logged[0], logged[1] = budget.spent, budget.tokens
            with open(LEDGER, "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "note": note, "texts": len(batch),
                                    "tokens": tokens, "usd": usd}) + "\n")

    try:
        with concurrent.futures.ThreadPoolExecutor(THREADS) as pool:
            for f in concurrent.futures.as_completed([pool.submit(one, b) for b in batches]):
                f.result()
    finally:
        # Charged but never reached a log line (a failed or timed-out request).
        if budget.spent > logged[0]:
            with open(LEDGER, "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "note": note + " (no vectors)",
                                    "texts": 0, "tokens": budget.tokens - logged[1], "usd": budget.spent - logged[0]}) + "\n")
    print(f"bought {len(items)} vectors for ${budget.spent:.4f}; ${spent():.4f} of ${CAP} spent", flush=True)
