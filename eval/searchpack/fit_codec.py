"""Fit app/data/search_codec.npz: which directions the short codes keep.

    python eval/searchpack/fit_codec.py --comments a.npy b.npy --queries q.npy

comments: (n, 1024) comment vectors, any cities, every one read in blocks.
queries: (m, 1024) query vectors, thousands of different ones. Needs numpy.

The code should lose as little as possible of q.d over the queries people ask
and the comments there are. With C the second moment of the comments and Q that
of the queries, the best k directions for that are the leading singular vectors
of C^1/2 Q^1/2, mapped back: q.d is nearly (q @ query) . (d @ doc).
"""

import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from app import searchcodec as S  # noqa: E402


def moment(paths, step=20000):
    total, n = np.zeros((S.DIMS, S.DIMS)), 0
    for p in paths:
        v = np.load(p, mmap_mode="r")
        for a in range(0, len(v), step):
            x = v[a:a + step].astype(np.float32)
            total += x.T @ x
            n += len(x)
    return total / n, n


def root(c, power):
    e, v = np.linalg.eigh(c)
    return (v * np.clip(e, 1e-9, None) ** power) @ v.T


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--comments", nargs="+", required=True)
    ap.add_argument("--queries", nargs="+", required=True)
    ap.add_argument("--out", default=S.PATH)
    args = ap.parse_args()
    c, n = moment(args.comments)
    q, m = moment(args.queries)
    u, s, vt = np.linalg.svd(root(c, .5) @ root(q, .5))
    # Each direction scaled so that queries vary by one along it: then the same
    # error in any of them costs a score the same, and the ones comments vary
    # most along are the ones that get the most bits.
    doc = (root(c, -.5) @ u * s)[:, :S.KEPT].astype(np.float32)
    query = (root(q, -.5) @ vt.T)[:, :S.KEPT].astype(np.float32)
    seen = []
    for p in args.comments:
        v = np.load(p, mmap_mode="r")
        x = v[np.linspace(0, len(v) - 1, min(len(v), 30000)).astype(int)].astype(np.float32)
        seen.append(x @ doc)
    seen = np.vstack(seen)
    mean, sd = seen.mean(0), seen.std(0)
    levels = np.repeat([256, 16, 4], [S.WIDE, S.HALF, S.QUARTER])
    reach = np.repeat([4.0, 2.7, 1.7], [S.WIDE, S.HALF, S.QUARTER]) * sd   # levels span mean +- reach
    # Half precision: the codes come out the same but for one level in a few hundred.
    np.savez_compressed(args.out, doc=doc.astype(np.float16), query=query.astype(np.float16),
                        low=(mean - reach).astype(np.float32), step=(2 * reach / levels).astype(np.float32))
    print(f"{n:,} comments, {m:,} queries -> {args.out} ({os.path.getsize(args.out):,} bytes)")


if __name__ == "__main__":
    main()
