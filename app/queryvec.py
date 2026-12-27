"""What a typed query means, as a vector, nearly always without asking anybody.

Comments were embedded by a large model (embedding.py), and a query is only
comparable with them as that model would have put it. Asking it takes a call
to another company: half a second usually, four at worst, and sometimes no
answer. So a small network was taught, on some three hundred thousand things
people could type, to give the large one's answer (eval/searchpack/student.py).
It reads the words and their letters, and runs here in two or three milliseconds.

How good it is was measured where it matters, on the judged queries of
eval/search: its lists are as good as the large model's within what those
queries can tell apart (SPEC.md, "Search data").

It was taught American food talk in short sentences, and it knows when it is
out of its depth: a word that is not on its list ("laphet", most of another
language) or more than LONG words. The large model is asked then, for ASK_WAIT
seconds at most. Seven of a hundred of the judged queries are such, and nearly
every one in another language. If the answer is late or does not come, the
small network's does, and a late one is kept for the next time.

It knows words by a list and letters by hashes of three to five of them, so a
misspelt word still lands near the right one. The network itself is plain:
word and letter vectors, a few layers of attention, a weighted mean.

data/search_encoder.bin holds the weights, one byte each with a scale per row
(app/arrays.py's layout). They are spread out once into the folder of the
search data as plain numbers, which both web processes map and share.
"""

import hashlib
import logging
import math
import os
import re
import threading
import time
import unicodedata
import zlib
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import numpy as np

import embedding

from . import arrays

log = logging.getLogger("uvicorn.error")

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "search_encoder.bin")
KEPT = 512                        # vectors remembered, 4 kB each
# Written by hand and unlike its lessons, sentences of more words than this got
# lists that shared six places of ten with the large model's; short ones eight.
LONG = 12
ASK_WAIT = 1.0                    # half of the answers take less than half of it
ASK_AT_ONCE = 4                   # so that no more threads than this wait for a slow provider
ASK_AGAIN = 60.0                  # seconds without a call after FAILURES in a row
FAILURES = 3
# Calls a day for the whole service, whatever visitors type: some ten times
# what they need, and five cents a month if they were all used.
ASK_PER_DAY = int(os.environ.get("SEARCH_ASK_PER_DAY", "3000"))
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*|[$&+%]")


def words(text, most=24):
    """The words the network sees. The same function made its lessons."""
    text = unicodedata.normalize("NFKC", text.lower()).replace("’", "'")
    return _WORD.findall(text)[:most] or ["?"]


PIECES = 20                       # letter runs of a word the network looks at


def pieces(word, buckets, most=PIECES):
    """Hashes of the word's runs of three to five letters, its ends marked."""
    s = f"<{word}>"
    return [zlib.crc32(s[i:i + n].encode()) % buckets + 1 for n in (3, 4, 5) for i in range(len(s) - n + 1)][:most]


def _norm(x, scale, shift):
    x = x - x.mean(-1, keepdims=True)
    return x / np.sqrt((x * x).mean(-1, keepdims=True) + 1e-5) * scale + shift


class Encoder:
    def __init__(self, w):
        self.w = w
        self.layers, self.heads = (int(x) for x in w["shape"])
        self.buckets = len(w["g"]) - 1

    def knows(self, text):
        """Whether the text is like what the network was taught."""
        ws = words(text, LONG + 1)
        return len(ws) <= LONG and all(arrays.find(self.w["vocab"], self.w["vocab_at"], word) >= 0 for word in ws)

    def __call__(self, text):
        """The unit vector of a query, float32 (1024,)."""
        w, ws = self.w, words(text)
        x = np.zeros((len(ws), w["w"].shape[1]), np.float32)
        for i, word in enumerate(ws):
            known = arrays.find(w["vocab"], w["vocab_at"], word)
            row = int(w["vocab_row"][known]) if known >= 0 else 1         # 1: a word it was never taught
            x[i] = w["w"][row] * w["w_scale"][row]
            g = pieces(word, self.buckets)
            # A short word was filled up with row 0 when the network was
            # taught, so row 0 is part of what it learned.
            x[i] += ((w["g"][g] * w["g_scale"][g][:, None]).sum(0)
                     + (PIECES - len(g)) * w["g_scale"][0] * w["g"][0]) / math.sqrt(len(g))
        # Everything stays float32 (math.sqrt, not numpy's, whose result is a
        # float64 that spreads): in float64 this took five times as long.
        x = x @ w["up.weight"].T + w["up.bias"] + w["pos"][:len(ws)]
        for n in range(self.layers):
            x = self._layer(x, f"b.{n}.")
        x = _norm(x, w["n.weight"], w["n.bias"])
        a = (x @ w["att.weight"].T + w["att.bias"])[:, 0]
        a = np.exp(a - a.max())
        out = (a / a.sum()) @ x @ w["out.weight"].T + w["out.bias"]
        return (out / np.linalg.norm(out)).astype(np.float32)

    def _layer(self, x, at):
        w, (n, d), h = self.w, x.shape, self.heads
        qkv = _norm(x, w[at + "n1.weight"], w[at + "n1.bias"]) @ w[at + "qkv.weight"].T + w[at + "qkv.bias"]
        q, k, v = qkv.reshape(n, 3, h, d // h).transpose(1, 2, 0, 3)
        a = q @ k.transpose(0, 2, 1) / math.sqrt(d // h)
        a = np.exp(a - a.max(-1, keepdims=True))
        y = (a / a.sum(-1, keepdims=True) @ v).transpose(1, 0, 2).reshape(n, d)
        x = x + y @ w[at + "o.weight"].T + w[at + "o.bias"]
        y = _norm(x, w[at + "n2.weight"], w[at + "n2.bias"]) @ w[at + "f1.weight"].T + w[at + "f1.bias"]
        return x + np.maximum(y, 0) @ w[at + "f2.weight"].T + w[at + "f2.bias"]


# The two tables of word and letter vectors stay as bytes: a query reads a
# few dozen of their rows.
_TABLES = ("w", "g")


def spread(blob):
    """The file as the network uses it: every layer's weights as float32."""
    out = {}
    packed = arrays.unpack(blob)
    for name, a in packed.items():
        if name.endswith("_scale") and name[:-6] not in _TABLES:
            continue
        scale = packed.get(name + "_scale")
        out[name] = a if name in _TABLES or scale is None else a * scale.astype(np.float32)[:, None]
        if out[name].dtype == np.float16:
            out[name] = out[name].astype(np.float32)
    return arrays.pack(out)


_encoder = None
_vectors = OrderedDict()
_lock = threading.Lock()


def encoder():
    """The network, loaded on first use. Raises OSError without its file."""
    global _encoder
    with _lock:
        if _encoder is None:
            from . import searchpack
            with open(PATH, "rb") as f:     # by its hash, and not read whole where that is all it is for
                at = os.path.join(searchpack.DIR, f"encoder.{hashlib.file_digest(f, 'sha256').hexdigest()[:16]}")

            def blob():
                with open(PATH, "rb") as f:
                    return f.read()
            try:
                if not searchpack.sound(at):
                    os.makedirs(searchpack.DIR, exist_ok=True)
                    searchpack.write(at, spread(blob()))
                _encoder = Encoder(arrays.open_file(at))
            except OSError as e:
                # Nowhere to write: it works as well from this process's memory.
                log.warning("search encoder kept in memory: %s", e)
                _encoder = Encoder(arrays.unpack(spread(blob())))
        return _encoder


def _keep(text, v):
    with _lock:
        _vectors[text] = v
        while len(_vectors) > KEPT:
            _vectors.popitem(last=False)


def vector(text):
    """The query's vector, remembered."""
    with _lock:
        v = _vectors.get(text)
        if v is not None:
            _vectors.move_to_end(text)
            return v
    net = encoder()
    sure = net.knows(text)
    v = None if sure else _asked(text)
    if v is None:
        with _computing:
            v = net(text)
        if sure:                            # or the large model's answer may still come
            _keep(text, v)
    return v


_computing = threading.BoundedSemaphore(2)       # all processor: more at once only take turns
_asking = threading.BoundedSemaphore(ASK_AT_ONCE)
# Threads that stay, because each keeps its connection (embedding._session): a
# new one for every call took 600 ms where these take 300, and three times as
# many calls came too late.
_askers = ThreadPoolExecutor(ASK_AT_ONCE, thread_name_prefix="query-vector")
_quiet_until = 0.0
_failed = 0                       # calls in a row that brought nothing
_today = (None, 0)                # the day, and this process's calls on it
_told = None                      # the day it was last said that they were used up


def _allowed():
    """Counts one more call, unless the day's are used up. Counted in a file
    beside the search data, a byte each, so that every process of the service
    counts the same ones; by this process alone where it cannot be written."""
    global _today, _told
    from . import searchpack
    day = time.strftime("%Y%m%d", time.gmtime())
    with _lock:
        n = _today[1] if _today[0] == day else 0
        at = os.path.join(searchpack.DIR, f"asked.{day}")
        try:
            n = max(n, os.path.getsize(at))
        except OSError:
            pass
        if n >= ASK_PER_DAY:
            if _told != day:
                _told = day
                log.warning("search has asked the embedding model %d times today and asks no more", n)
            return False
        _today = (day, n + 1)
        try:
            with open(at, "ab") as f:
                f.write(b".")
        except OSError:
            pass
        return True


def _asked(text):
    """The large model's vector if it comes within ASK_WAIT, else None."""
    if time.monotonic() < _quiet_until or not any(os.environ.get(k) for k in embedding.KEY_VARS) \
            or not _asking.acquire(blocking=False):
        return None
    if not _allowed():
        _asking.release()
        return None
    came, done = [], threading.Event()

    def ask():
        global _quiet_until, _failed
        try:
            [(v, error)] = embedding.embed_batch([embedding.format_query(text)], embedding.Budget(),
                                                  attempts=2, timeout=5, sleep=lambda s: None)
            _failed = 0
            if error is None:
                v = np.asarray(v, np.float32)
                came.append(v / np.linalg.norm(v))
                _keep(text, came[0])
        except embedding.InputRejected as e:
            # This text's own fault, and no reason to ask for it again.
            _keep(text, encoder()(text))
            log.warning("the embedding model refused a search: %s", str(e)[:200])
        except Exception as e:              # an outage, no credit, a key turned off: all end the same
            _failed += 1
            log.warning("the embedding model did not answer a search (%d in a row): %s: %s", _failed,
                        type(e).__name__, str(e)[:200])
            if _failed >= FAILURES or getattr(e, "refused", False):
                _quiet_until = time.monotonic() + ASK_AGAIN
                log.warning("search asks the embedding model again in a minute")
        finally:
            _asking.release()
            done.set()
    _askers.submit(ask)
    done.wait(ASK_WAIT)
    return came[0] if came else None


def forget():
    global _quiet_until, _failed, _today, _told
    with _lock:
        _vectors.clear()
    _quiet_until, _failed, _today, _told = 0.0, 0, (None, 0), None
