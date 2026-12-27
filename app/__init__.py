"""FastAPI read API over the scoring views."""

import os

# One thread for each matrix product of a search (searchpack.py, queryvec.py).
# The pieces are small, and in a container that may use four processors but
# sees twenty the idle threads spend its whole share on waiting for one
# another: a search took 98 ms with them and takes 8 without. Here, because
# numpy reads it once, when the first module imports it.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
