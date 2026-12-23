"""eval/similar/embed: the other cities' vectors, kept on disk.

The API is stubbed and nothing connects to production. Needs numpy, which
the app does not, so it is skipped in the app's own environment. The loader's
round trip also needs a throwaway Postgres with pgvector (tests/pgtest.py).
"""

import json
import os
import struct
import sys
import threading

import pytest

np = pytest.importorskip("numpy")

from fakes import ROOT  # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "eval", "similar", "embed"))

import common as C  # noqa: E402
import dilution  # noqa: E402
import embed  # noqa: E402
import embed_local as L  # noqa: E402
import embedding as E  # noqa: E402
import export_nyc  # noqa: E402
import load_to_production as P  # noqa: E402
import store  # noqa: E402

DIMS = E.DIMS


def ids(n):
    return [f"t1_{i:04x}" for i in range(n)]


def vec_of(text):
    """A unit vector only this text has, so a misplaced row cannot pass."""
    v = np.random.default_rng(int(E.input_hash(text)[:12], 16)).normal(size=DIMS)
    return (v / np.linalg.norm(v)).tolist()


def text_of(i):
    return E.format_comment("Title", f"body of {i}")


@pytest.fixture
def table(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "SHARD", 200)
    monkeypatch.setattr(store.Table.slices, "__defaults__", (200,))
    monkeypatch.setattr(store.Table.pending, "__defaults__", (200,))
    monkeypatch.setattr(store.Table.consolidate, "__defaults__", (200,))
    monkeypatch.setattr(L, "fetch", lambda kind, want: [
        (i, "Title", f"body of {i}", E.input_hash(text_of(i))) for i in want])
    return store.Table(str(tmp_path), "FoodSanDiego", "comments")


def budget(tmp_path, cap=1.0):
    return C.LedgerBudget(cap, str(tmp_path / "ledger.jsonl"))


def fake_api(calls, fail_after=None):
    lock = threading.Lock()

    def embed_batch(texts, b, attempts=None, timeout=None):
        with lock:
            calls.append(len(texts))
            if fail_after is not None and len(calls) > fail_after:
                raise E.ServiceError("out of credit")
        b.reserve(0.002)
        b.settle(0.002, 0.001, len(texts))
        return [(vec_of(t), None) for t in texts]
    return embed_batch


def check_aligned(table, want):
    got, vecs = table.load()
    assert [i.decode() for i in got] == sorted(want)
    hashes = table.hashes()
    for i, h, v in zip(got, hashes, vecs):
        text = text_of(i.decode())
        assert h.decode() == E.input_hash(text)
        assert (v == store.to_half(vec_of(text))).all()


def test_a_stopped_run_resumes_without_buying_a_finished_shard_again(table, tmp_path, monkeypatch):
    want = ids(950)
    table.plan(reversed(want))
    calls = []
    monkeypatch.setattr(E, "embed_batch", fake_api(calls, fail_after=5))
    with budget(tmp_path) as b, pytest.raises(E.ServiceError):
        L.run_table(table, embed.COMMENTS, b, 2)
    pending = table.pending()
    assert 1 <= len(pending) < 5 and not table.done()

    calls.clear()
    monkeypatch.setattr(E, "embed_batch", fake_api(calls))
    with budget(tmp_path) as b:
        assert b.before == pytest.approx(0.005)      # the first run's five calls
        L.run_table(table, embed.COMMENTS, b, 2)
    assert sum(calls) == sum(len(part) for _, part in pending)
    check_aligned(table, want)
    man = store.read_json(table.path("manifest.json"))
    assert (man["count"], man["planned"], man["failed"], man["model"]) == (950, 950, [], E.MODEL_KEY)

    calls.clear()
    with budget(tmp_path) as b:
        L.run_table(table, embed.COMMENTS, b, 2)
    assert calls == []


def test_the_plan_is_fixed_by_the_first_run(table):
    assert table.plan(["t1_b", "t1_a", "t1_b"]) == ["t1_a", "t1_b"]
    assert table.plan(["t1_c"]) == ["t1_a", "t1_b"]


def test_a_row_without_a_vector_is_recorded_and_leaves_the_rest_aligned(table, tmp_path, monkeypatch):
    want = ids(300)
    table.plan(want)
    bad, gone = want[7], want[250]
    real = fake_api([])
    monkeypatch.setattr(E, "embed_batch", lambda t, b, **k: [
        (None, "unusable vector: zero") if x == text_of(bad) else r for x, r in zip(t, real(t, b))])
    whole = L.fetch
    monkeypatch.setattr(L, "fetch", lambda k, w: [r for r in whole(k, w) if r[0] != gone])
    with budget(tmp_path) as b:
        L.run_table(table, embed.COMMENTS, b, 2)
    check_aligned(table, [i for i in want if i not in (bad, gone)])
    assert {f[0] for f in store.read_json(table.path("manifest.json"))["failed"]} == {bad, gone}


def test_consolidating_refuses_a_shard_that_holds_other_ids(table):
    table.plan(ids(3))
    table.write_shard(0, ["t1_0000", "t1_0001", "t1_9999"], ["0" * 64] * 3, np.ones((3, DIMS)))
    with pytest.raises(RuntimeError, match="planned"):
        table.consolidate({"dims": DIMS})
    with pytest.raises(ValueError):
        table.write_shard(0, ["t1_0000"], ["0" * 64], np.ones((2, DIMS)))


def test_the_ledger_counts_what_a_killed_run_left_on_the_wire(tmp_path):
    path = tmp_path / "ledger.jsonl"
    rows = [{"op": "reserve", "est": 0.2}, {"op": "settle", "est": 0.2, "cost": 0.1, "tokens": 5},
            {"op": "reserve", "est": 0.3}, {"op": "release", "est": 0.3}, {"op": "reserve", "est": 0.4}]
    path.write_text("\n".join(map(json.dumps, rows)) + '\n{"op": "res')
    with budget(tmp_path) as b:
        assert b.spent == pytest.approx(0.5) and b.tokens == 5
        with pytest.raises(E.BudgetExceeded):
            b.reserve(0.51)
        with pytest.raises(SystemExit):
            budget(tmp_path)                         # one paid run at a time
        b.reserve(0.1)
        b.settle(0.1, 0.05)
    assert C.replay(str(path))[0] == pytest.approx(0.55)


def wire(rows):
    out = b"PGCOPY\n\xff\r\n\0" + struct.pack(">ii", 0, 0)
    for i, h, v in rows:
        out += struct.pack(">h", 3)
        for part in (i, h, struct.pack(">hh", DIMS, 0) + np.asarray(v).astype(">f2").tobytes()):
            out += struct.pack(">i", len(part)) + part
    return out + struct.pack(">h", -1)


def test_a_binary_copy_is_read_back_row_for_row():
    vecs = np.random.default_rng(1).normal(size=(3, DIMS)).astype("<f2")
    buf = wire([(b"t1_b", b"h" * 64, vecs[0]), (b"t1_abc", b"g" * 64, vecs[1]), (b"t1_c", b"f" * 64, vecs[2])])
    got, hashes, offs = export_nyc.parse_copy(memoryview(buf), DIMS)
    assert got == [b"t1_b", b"t1_abc", b"t1_c"] and hashes[1] == b"g" * 64
    for v, o in zip(vecs, offs):
        assert (np.frombuffer(buf, ">f2", DIMS, o) == v).all()
    with pytest.raises(ValueError):
        export_nyc.parse_copy(memoryview(buf + b"x"), DIMS)


def test_depth_counts_what_is_nearer_and_skips_a_threads_own_comments(monkeypatch):
    monkeypatch.setattr(dilution, "CHUNK", 3)
    q = np.array([[1.0, 0.0]], np.float32)
    vecs = np.array([[s, 0] for s in (0.1, 0.9, 0.5, 0.7, 0.3)], np.float16)
    top, above = dilution.city_top(vecs, q, 2, np.array([[0.4, 0.8]], np.float32))
    assert top[0] == pytest.approx([0.9, 0.7], abs=1e-3) and above.tolist() == [[3, 1]]
    top, _ = dilution.city_top(vecs, q, 2, skip=[np.array([1])])
    assert top[0] == pytest.approx([0.7, 0.5], abs=1e-3)


def test_the_loader_round_trips_through_postgres(tmp_path):
    import pgtest
    if not pgtest.URL:
        pytest.skip(pgtest.SKIP_REASON)
    pgtest.guard(pgtest.URL)
    conn = pgtest.connect()
    try:
        if not pgtest.has_pgvector(conn):
            pytest.skip("no pgvector")
        t = store.Table(str(tmp_path), "FoodSanDiego", "comments")
        want = ids(25)
        t.plan(want)
        vecs = store.to_half([vec_of(text_of(i)) for i in want])
        t.write_shard(0, want, [E.input_hash(text_of(i)) for i in want], vecs)
        t.consolidate({"dims": DIMS, "model": E.MODEL_KEY})
        table, key = P.SCOPES["comments"]
        with conn.cursor() as cur:
            cur.execute("create extension if not exists vector")
            cur.execute(f"drop table if exists {table}")
            for stmt in P.ddl(table, key, C.CITIES):
                cur.execute(stmt)
        conn.commit()
        assert P.load(conn, table, key, "FoodSanDiego", "comments", str(tmp_path)) == 25
        with conn.cursor() as cur:
            cur.execute(f"delete from {table} where {key} = %s", (want[3],))
        assert P.load(conn, table, key, "FoodSanDiego", "comments", str(tmp_path)) == 1
        with conn.cursor() as cur:
            cur.execute(P.index_sql(table, "FoodSanDiego"))
            cur.execute(f"""select {key}, embedding::text, input_hash from {table}
                            where subreddit = 'FoodSanDiego' and model = '{E.MODEL_KEY}' order by {key}""")
            rows = cur.fetchall()
            assert [r[0] for r in rows] == want
            for (i, txt, h), v in zip(rows, vecs):
                assert (np.array(json.loads(txt), np.float32).astype("<f2") == v).all()
                assert h == E.input_hash(text_of(i))
            cur.execute("set enable_seqscan = off")
            cur.execute(f"""explain select {key} from {table}
                            where subreddit = 'FoodSanDiego' and model = '{E.MODEL_KEY}'
                            order by embedding <=> '{E.to_pgvector(vecs[0])}' limit 5""")
            plan = "\n".join(r[0] for r in cur.fetchall())
            assert "hnsw" in plan and "chicagofood" not in plan
            cur.execute(f"drop table {table}")
        conn.commit()
    finally:
        conn.close()
