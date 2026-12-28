"""A comment's vector in 320 bytes instead of 2,048, and how to compare with it.

Search looks at every comment of a city for every query, so what it reads has
to be small. A stored vector (embedding.py: 1,024 numbers, unit length) is kept
as two codes:

  signs   one bit for each of the first 512 numbers, 64 bytes. Two vectors
          that point the same way agree on most signs, and counting
          disagreements is one xor and one popcount per eight bytes, so the
          whole city is compared in two milliseconds. Good enough to find the
          few thousand worth a look: the model puts what matters most first,
          and all 1,024 signs found nothing more that was worth showing.
  fine    256 bytes that say where the vector lies along the 576 directions
          that matter most to a query's score, the first ones in 8 bits, the
          next in 4 and the last in 2. Good enough to put those few thousand
          in order.

The directions are not the plain principal axes of the comments: they are the
ones along which queries and comments vary TOGETHER, found from both
(eval/searchpack/fit_codec.py). An axis on which comments differ but no query
ever asks is worth no bytes.

The numbers live in data/search_codec.npz. Codes are only comparable within one
VERSION, the hash of that file and of the sizes below: a new fit is a new set
of codes, built again from the vectors, never a mix.
"""

import hashlib
import io
import os
import threading

import numpy as np

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "search_codec.npz")
DIMS = 1024
# How many directions get 8, 4 and 2 bits.
WIDE, HALF, QUARTER = 64, 256, 256
KEPT = WIDE + HALF + QUARTER
SIGN_BYTES = 64
FINE_BYTES = WIDE + HALF // 2 + QUARTER // 4
CODE_BYTES = SIGN_BYTES + FINE_BYTES
# Comments that knock a place are coded under the codec's name with this after it:
# Ask reads them and the search box does not (serving_search._against).
AGAINST = ".against"


class Codec:
    def __init__(self, blob):
        self.version = hashlib.sha256(blob + b"%d+%d" % (SIGN_BYTES, FINE_BYTES)).hexdigest()[:12]
        with np.load(io.BytesIO(blob)) as z:
            self.doc = z["doc"].astype(np.float32)          # DIMS x KEPT, for comments
            self.query = z["query"].astype(np.float32)      # DIMS x KEPT, for queries
            self.low = z["low"].astype(np.float32)          # KEPT: the lowest level
            self.step = z["step"].astype(np.float32)        # KEPT: between two levels
        # KEPT x KEPT: z @ length @ z is the squared length of the vector that
        # lies at z along the kept directions.
        self.length = np.linalg.inv(self.doc.T.astype(np.float64) @ self.doc).astype(np.float32)

    def encode(self, vectors):
        """uint8 (n, CODE_BYTES) for float (n, DIMS): signs, then fine."""
        v = np.asarray(vectors, np.float32)
        level = np.floor((v @ self.doc - self.low) / self.step)
        top = np.repeat([255, 15, 3], [WIDE, HALF, QUARTER])
        level = np.clip(level, 0, top).astype(np.uint8)
        a, b = level[:, WIDE:WIDE + HALF], level[:, WIDE + HALF:]
        return np.hstack([np.packbits(v[:, :SIGN_BYTES * 8] > 0, axis=1), level[:, :WIDE], a[:, ::2] << 4 | a[:, 1::2],
                          b[:, ::4] << 6 | b[:, 1::4] << 4 | b[:, 2::4] << 2 | b[:, 3::4]])

    def decode(self, fine):
        """float32 (n, KEPT): where the comments of these codes lie along the
        kept directions. Averages of it are as good as averages of vectors."""
        half, quarter = fine[:, WIDE:WIDE + HALF // 2], fine[:, WIDE + HALF // 2:]
        level = np.empty((len(fine), KEPT), np.float32)
        level[:, :WIDE] = fine[:, :WIDE]
        a, b = level[:, WIDE:WIDE + HALF], level[:, WIDE + HALF:]
        a[:, ::2], a[:, 1::2] = half >> 4, half & 15
        for i, shift in enumerate((6, 4, 2, 0)):
            b[:, i::4] = quarter >> shift & 3
        return (level + 0.5) * self.step + self.low

    def ask(self, q):
        """A query vector made ready to compare."""
        return Ask(self, np.asarray(q, np.float32))


class Ask:
    def __init__(self, codec, q):
        self.signs = np.packbits(q[:SIGN_BYTES * 8] > 0).view(np.uint64)
        self.along = along = q @ codec.query
        w = along * codec.step
        # A level stands for the middle of its step.
        self.base = float(along @ (codec.low + codec.step / 2))
        self.wide = w[:WIDE]
        a, b = w[WIDE:WIDE + HALF], w[WIDE + HALF:]
        self.a_hi, self.a_lo = a[::2], a[1::2]
        self.b = [b[i::4] for i in range(4)]

    def similarity(self, fine):
        """The cosine with each of n comments, to about 0.002: fine uint8
        (n, FINE_BYTES). Adding the signs to it as well found 0.2 points more
        of the true nearest 500 and took twice as long."""
        f = np.float32
        half, quarter = fine[:, WIDE:WIDE + HALF // 2], fine[:, WIDE + HALF // 2:]
        s = fine[:, :WIDE].astype(f) @ self.wide
        s += (half >> 4).astype(f) @ self.a_hi
        s += (half & 15).astype(f) @ self.a_lo
        for i, shift in enumerate((6, 4, 2, 0)):
            s += (quarter >> shift & 3).astype(f) @ self.b[i]
        return s + self.base


_codec = None
_lock = threading.Lock()


def codec():
    """The codec this version of the code ships. Raises OSError without its file."""
    global _codec
    with _lock:
        if _codec is None:
            with open(PATH, "rb") as f:
                _codec = Codec(f.read())
        return _codec
