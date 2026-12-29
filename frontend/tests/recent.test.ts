// What the search remembers of what was looked up. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { addRecent, loadRecent } from "../src/lib/recent.ts";

const memory = (): Storage => {
  const m = new Map<string, string>();
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) } as Storage;
};

test("the last looked up comes first, once, and only a few are kept, for each city apart", () => {
  const s = memory();
  for (const key of ["a", "b", "c", "d", "e", "f", "b"]) addRecent(s, "FoodNYC", { kind: "place", key });
  addRecent(s, "FoodNYC", { kind: "search", text: "Date night" });
  addRecent(s, "FoodNYC", { kind: "search", text: "date night" });
  assert.deepEqual(loadRecent(s, "FoodNYC").map((r) => (r.kind === "place" ? r.key : r.text)), ["date night", "b", "f", "e", "d"]);
  assert.deepEqual(loadRecent(s, "chicagofood"), []);
});

test("the same words looked for and asked are two things", () => {
  const s = memory();
  addRecent(s, "FoodNYC", { kind: "search", text: "late night pizza" });
  addRecent(s, "FoodNYC", { kind: "ask", text: "late night pizza" });
  assert.deepEqual(loadRecent(s, "FoodNYC").map((r) => r.kind), ["ask", "search"]);
});

test("no store, a full one, or something else under the name is nothing remembered", () => {
  assert.deepEqual(loadRecent(null, "x"), []);
  addRecent(null, "x", { kind: "place", key: "a" });
  const bad = { getItem: () => "{oops", setItem: () => { throw new Error("full"); } } as unknown as Storage;
  assert.deepEqual(loadRecent(bad, "x"), []);
  addRecent(bad, "x", { kind: "place", key: "a" });
  assert.deepEqual(loadRecent({ getItem: () => '[null, 3, {"kind":"place"}, {"kind":"search","text":"pho"}]' } as unknown as Storage, "x"), [{ kind: "search", text: "pho" }]);
});
