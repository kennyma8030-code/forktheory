"""The harness on a two-seed city made up here; no snapshot or database needed."""

import json

import pandas as pd
import pytest

import judge
import lab


@pytest.fixture
def city(tmp_path, monkeypatch):
    monkeypatch.setattr(lab, "SNAP", tmp_path / "snap")
    monkeypatch.setattr(lab, "RUNS", tmp_path / "runs")
    d = tmp_path / "snap" / "X"
    d.mkdir(parents=True)
    keys = ["a", "b", "c", "d", "small", "shut"]
    pd.DataFrame({"key": keys, "people": [60, 12, 20, 30, 4, 50], "closed": [False] * 5 + [True], "cuisine": None,
                  "neighborhood": None, "areas": None, "summary": None}).to_parquet(d / "places.parquet")
    pd.DataFrame({"key": ["a", "a"], "descriptors": ['["Deli"]', None], "dishes": ["[]", '["rye"]'],
                  "is_negated": [False, False]}).to_parquet(d / "mentions.parquet")
    return tmp_path


def rows(seed, *matches):
    return [{"seed": seed, "rank": i, "match": m, "score": 1.0, "reasons": [], "evidence": []} for i, m in enumerate(matches, 1)]


def test_who_may_be_asked_about_and_suggested(city):
    assert set(lab.seeds("X").key) == {"a", "b", "c", "d", "small"}
    assert set(lab.candidates("X").key) == {"a", "b", "c", "d"}


@pytest.mark.parametrize("bad", [rows("a", "small"), rows("a", "shut"), rows("shut", "a"), rows("a", "a"), rows("a", "b", "b")])
def test_a_run_that_breaks_the_rules_is_refused(city, bad):
    with pytest.raises(ValueError):
        lab.save_run("m", "v1", "X", bad)


def test_sheet_is_blind_and_scores_count_silence(city):
    lab.save_run("m", "v1", "X", rows("a", "b", "c") + rows("small", "a"))
    lab.save_run("m", "v2", "X", rows("a", "d", "b"))
    labels, out, seedset = city / "labels.jsonl", city / "sheet.jsonl", {"X": ["a", "small"]}
    assert judge.sheet([("m", "v1"), ("m", "v2")], seedset, labels, out) == 4
    text = out.read_text(encoding="utf-8")
    assert "v1" not in text and "rank" not in text and "deli (1)" in text
    with pytest.raises(ValueError):
        judge.score(("m", "v1"), seedset, judge.read_labels(labels))
    said = {("a", "b"): "3", ("a", "c"): "0", ("a", "d"): "dup", ("small", "a"): "2"}
    labels.write_text("\n".join(json.dumps({"sub": "X", "seed": s, "match": m, "label": v}) for (s, m), v in said.items()), encoding="utf-8")
    assert judge.sheet([("m", "v1"), ("m", "v2")], seedset, labels, out) == 0
    got = judge.score(("m", "v1"), seedset, judge.read_labels(labels))
    assert got["all"] == {"seeds": 2, "good@5": 0.2, "precision": 0.667, "answered": 0.0, "wrong": 0.333, "dup": 0.0}
    assert judge.score(("m", "v2"), seedset, judge.read_labels(labels))["thin"]["good@5"] == 0
