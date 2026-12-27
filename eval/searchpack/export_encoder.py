"""Turn a trained student (student.py) into app/data/search_encoder.bin.

    python eval/searchpack/export_encoder.py wide.pt

One byte a weight with a scale per row for the matrices, half precision for
the rest. Needs torch; the site only needs numpy to read it.
"""

import os
import sys

import numpy as np
import torch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from app import arrays, queryvec  # noqa: E402


def main(path):
    made = torch.load(path, weights_only=False, map_location="cpu")
    state, out = made["sd"], {}
    for name, t in state.items():
        name, a = {"w.weight": "w", "g.weight": "g"}.get(name, name), t.float().numpy()
        if a.ndim == 2 and min(a.shape) > 1 and name != "pos":
            scale = np.abs(a).max(1) / 127 + 1e-12
            out[name], out[name + "_scale"] = np.round(a / scale[:, None]).astype(np.int8), scale.astype(np.float32)
        else:
            out[name] = a.astype(np.float16)
    vocab = sorted((w, i + 2) for i, w in enumerate(made["vocab"]))     # 0 is nothing, 1 an unknown word
    out["vocab"], out["vocab_at"] = arrays.strings([w for w, _ in vocab])
    out["vocab_row"] = np.array([i for _, i in vocab], np.int32)
    out["shape"] = np.array([sum(n.endswith("qkv.weight") for n in state), made["cfg"].get("h", 4)], np.int32)
    with open(queryvec.PATH, "wb") as f:
        f.write(arrays.pack(out))
    print(f"{queryvec.PATH}: {os.path.getsize(queryvec.PATH):,} bytes")


if __name__ == "__main__":
    main(sys.argv[1])
