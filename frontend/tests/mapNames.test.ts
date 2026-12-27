// Where the map's names stood is kept for the next visit (lib/mapNames.ts).
import assert from "node:assert/strict";
import { test } from "node:test";
import { keepNames, namesOf, viewOf } from "../src/lib/mapNames.ts";

function shelf(first?: string) {
  let held: string | null = first ?? null;
  return { getItem: () => held, setItem: (_: string, v: string) => void (held = v) };
}
const room = (left: number) => ({ left, top: 1.4, right: left + 50, bottom: 20 });

test("a view opened before has its names where they were, and another has none", () => {
  const s = shelf();
  const view = viewOf(-73.98, 40.7, 11.5, 1440, 900);
  assert.equal(namesOf(view, s), null);
  keepNames(view, [room(10)], s);
  assert.deepEqual(namesOf(view, s), [{ left: 10, top: 1, right: 60, bottom: 20 }]);
  assert.equal(namesOf(viewOf(-73.98, 40.7, 11.5, 390, 900), s), null);
});

test("a view without names is known to have none", () => {
  const s = shelf();
  keepNames("a", [], s);
  assert.deepEqual(namesOf("a", s), []);
});

test("the views opened longest ago make room, and one opened again is written once", () => {
  const s = shelf();
  for (let i = 0; i < 9; i++) keepNames(`v${i}`, [room(i)], s);
  keepNames("v5", [room(99)], s);
  assert.equal(namesOf("v0", s), null);
  assert.equal(namesOf("v5", s)?.[0].left, 99);
  assert.equal(JSON.parse(s.getItem()!).length, 8);
});

test("what cannot be read or written is a first visit, not an error", () => {
  for (const bad of ["{", "7", '[["a"]]', '[["a",[[1,2]]]]', '[["a",[[1,2,3,null]]]]']) assert.equal(namesOf("a", shelf(bad)), null);
  assert.equal(namesOf("a", null), null);
  keepNames("a", [room(1)], { getItem: () => null, setItem: () => { throw new Error("full"); } });
});
