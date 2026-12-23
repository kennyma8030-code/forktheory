"""What every script in this folder shares: where things live, a read-only
connection to production, and the spend ledger.

These scripts keep vectors on this machine's disk and never in production.
The formula is not here: the text, the model, the routing and the hash all
come from embedding.py and embed.py, so a vector made here means exactly what
r/FoodNYC's stored ones mean.
"""

import json
import os
import sys
import threading
import time

# Other work shares this machine. Set before numpy is imported anywhere.
for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "4")

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import db  # noqa: E402
import embedding as E  # noqa: E402

ENV_FILE = os.environ.get("NYCEATS_ENV", "C:/Users/km/foodnyc/.env")
ROOT = os.environ.get("NYCEATS_VECTORS", "C:/Users/km/foodnyc-data/similar/vectors")
LEDGER = os.path.join(ROOT, "ledger.jsonl")
CAP_USD = 1.00

HOME = "FoodNYC"
# Smallest first, so a mistake is found on the city that costs least.
CITIES = ("FoodSanDiego", "FoodToronto", "denverfood", "austinfood",
          "FoodLosAngeles", "chicagofood")


def load_env():
    """Read the keys into this process only; nothing here prints them."""
    db._load_dotenv(ENV_FILE)


def connect():
    """Production, read-only twice over: the server refuses writes from the
    first statement, and psycopg2 opens every transaction read-only."""
    import psycopg2
    load_env()
    conn = psycopg2.connect(os.environ["DATABASE_URL"],
                            options="-c default_transaction_read_only=on",
                            keepalives=1, keepalives_idle=30,
                            keepalives_interval=10, keepalives_count=3)
    conn.set_session(readonly=True)
    with conn.cursor() as cur:
        cur.execute("show transaction_read_only")
        if cur.fetchone()[0] != "on":
            raise SystemExit("connection is not read-only")
    conn.rollback()
    return conn


def replay(path):
    """What the ledger says has been spent: (usd, tokens).

    A reservation with no settlement belongs to a request that was on the
    wire when its process died. It may have been billed, so it counts.
    """
    usd = open_est = 0.0
    tokens = 0
    if not os.path.exists(path):
        return usd, tokens
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue        # the half-written last line of a killed run
            if r["op"] == "reserve":
                open_est += r["est"]
            else:
                open_est -= r["est"]
                usd += r.get("cost", 0.0)
                tokens += r.get("tokens") or 0
    return usd + max(open_est, 0.0) * (open_est > 1e-12), tokens


class LedgerBudget(E.Budget):
    """embedding.Budget whose spend outlives the process.

    Every reservation is on disk before its request is sent and every charge
    right after, so a killed run cannot forget money, and the cap holds
    across all attempts rather than for each. One process at a time (the
    lock file): two would each count only their own spending.
    """

    def __init__(self, cap_usd=CAP_USD, path=LEDGER):
        super().__init__(cap_usd)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._lockfile = path + ".lock"
        try:
            fd = os.open(self._lockfile, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise SystemExit(f"{self._lockfile} exists: another paid run is going, or one was "
                             f"killed (then delete it)") from None
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        self.spent, self.tokens = replay(path)
        self.before = self.spent
        # A killed run can leave a half line; start on a fresh one.
        torn = False
        if os.path.exists(path) and os.path.getsize(path):
            with open(path, "rb") as f:
                f.seek(-1, os.SEEK_END)
                torn = f.read(1) != b"\n"
        self._f = open(path, "a", encoding="utf-8")
        if torn:
            self._f.write("\n")
        self._flock = threading.Lock()

    def _write(self, **row):
        with self._flock:
            self._f.write(json.dumps({**row, "t": round(time.time(), 1)}) + "\n")
            self._f.flush()

    def reserve(self, est):
        super().reserve(est)
        self._write(op="reserve", est=est)

    def settle(self, est, cost, tokens=None, *, possibly_billed=False, priced=True):
        super().settle(est, cost, tokens, possibly_billed=possibly_billed, priced=priced)
        self._write(op="settle", est=est, cost=cost, tokens=tokens,
                    possibly_billed=possibly_billed, priced=priced)

    def release(self, est):
        super().release(est)
        self._write(op="release", est=est)

    def close(self):
        self._f.close()
        try:
            os.remove(self._lockfile)
        except FileNotFoundError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
