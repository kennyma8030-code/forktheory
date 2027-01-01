// What a collection holds, how a search finds it, and what a link to one
// opens. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import type { Collection, CollectionPlace } from "../src/api/types.ts";
import { answered, asSent, draft, finds, idFrom, isBlank, onCard } from "../src/lib/collections.ts";
import { applyPatch, formatRoute, HOME_ROUTE, parseRoute, type Route } from "../src/state/route.ts";

const place = (entity_key: string, name = entity_key, note = ""): CollectionPlace =>
  ({ entity_key, name, cuisine: null, neighborhood: null, location: null, pct: null, on_board: true, note });
const of = (...places: CollectionPlace[]): Collection => ({ ...draft("x".repeat(22), "FoodNYC", ""), name: "Crawl", places });
const names = (c: Collection, typed: string) => onCard(c, typed).map((p) => p.place.name);

test("an id is 22 characters a link can carry, and keeps every bit it was given", () => {
  const zero = idFrom(new Uint8Array(16));
  assert.equal(zero, "A".repeat(22));
  const all = new Set<string>([zero]);
  for (let bit = 0; bit < 128; bit++) {
    const bytes = new Uint8Array(16);
    bytes[bit >> 3] = 1 << (bit & 7);
    const id = idFrom(bytes);
    assert.match(id, /^[A-Za-z0-9_-]{22}$/);
    all.add(id);
  }
  assert.equal(all.size, 129);
});

test("only one that says nothing is blank", () => {
  const c = draft("a", "FoodNYC", "");
  assert.ok(isBlank({ ...c, name: "  " }));
  assert.ok(!isBlank({ ...c, name: "Crawl" }));
  assert.ok(!isBlank({ ...c, about: "Slices" }));
  assert.ok(!isBlank(of(place("a"))));
});

test("a search finds it by name, by what it is for and by what is in it", () => {
  const c = { ...of(place("a", "Joe's Pizza"), place("b", "Café Mogador")), about: "For rainy days" };
  for (const typed of ["crawl", "rainy", "joes", "cafe mog", "  ", "!"]) assert.ok(finds(c, typed), typed);
  assert.ok(!finds(c, "tacos"));
});

test("its card lists what was found first, and its own order otherwise", () => {
  const c = of(place("a", "Ann"), place("b", "Bo"), place("c", "Cleo"));
  assert.deepEqual(names(c, ""), ["Ann", "Bo", "Cleo"]);
  assert.deepEqual(names(c, "cle"), ["Cleo", "Ann", "Bo"]);
  assert.deepEqual(names(c, "crawl"), ["Ann", "Bo", "Cleo"]);
});

test("only what the owner decides is sent, and an answer does not undo what was typed since", () => {
  const c = of(place("a", "Ann", "first"));
  assert.deepEqual(asSent(c), { name: "Crawl", about: "", places: [{ entity_key: "a", note: "first" }] });
  const said = { ...of({ ...place("a", "Ann", "first"), location: { lat: 1, lng: 2 } }), name: "Crawl" };
  const now = { ...of(place("a", "Ann", "second"), place("b")), name: "Crawl two" };
  const got = answered(now, said);
  assert.equal(got.name, "Crawl two");
  assert.deepEqual(got.places.map((p) => [p.entity_key, p.note, p.location]), [["a", "second", { lat: 1, lng: 2 }], ["b", "", null]]);
});

const nyc: Route = { ...HOME_ROUTE, screen: "city" };
const id = "AbC-_".padEnd(22, "9");

test("a collection is its own link, and the page of them another", () => {
  const one: Route = { ...nyc, city: "chicagofood", page: "collections", collection: id };
  assert.equal(formatRoute(one), `?subreddit=chicagofood&collection=${id}`);
  for (const r of [one, { ...one, place: "kasama" }, { ...nyc, page: "collections" }] as Route[]) assert.deepEqual(parseRoute(formatRoute(r)), r);
});

test("opening one and going back, and what else leaves it", () => {
  const all = applyPatch({ ...nyc, q: "ramen" }, { page: "collections" });
  assert.deepEqual([all.page, all.q, all.collection], ["collections", "", ""]);
  const one = applyPatch(all, { city: "chicagofood", collection: id });
  assert.deepEqual([one.city, one.page, one.collection], ["chicagofood", "collections", id]);
  assert.equal(applyPatch(one, { place: "kasama" }).collection, id);
  assert.deepEqual([applyPatch(one, { page: "collections" }).page, applyPatch(one, { page: "collections" }).collection], ["collections", ""]);
  for (const patch of [{ q: "ramen" }, { ask: "where?" }, { mine: "been" }, { sort: "loved" }, { page: "", q: "", ask: "", mine: "" }, { city: "FoodNYC" }, { screen: "profile" }] as Partial<Route>[]) {
    const r = applyPatch(one, patch);
    assert.equal(r.collection, "", JSON.stringify(patch));
    assert.notEqual(r.page, "collections", JSON.stringify(patch));
  }
});

test("analytics is a page with a link of its own, left by going anywhere else", () => {
  const nyc: Route = { ...HOME_ROUTE, screen: "city" };
  const r = applyPatch({ ...nyc, q: "ramen" }, { page: "analytics" });
  assert.deepEqual([r.page, r.q], ["analytics", ""]);
  assert.deepEqual(parseRoute(formatRoute(r)), r);
  for (const patch of [{ page: "" }, { mine: "want" }, { q: "ramen" }, { page: "collections" }] as Partial<Route>[]) assert.notEqual(applyPatch(r, patch).page, "analytics", JSON.stringify(patch));
});
