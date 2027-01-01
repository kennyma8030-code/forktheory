// The list kept to the part of the map the reader has asked for: what area it
// covers past the panels, where the camera goes, and which camera moves
// count. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { mapFrame } from "../src/lib/layout.ts";
import { sharesFirstPage } from "../src/lib/paging.ts";
import {
  INPUT_MS, ZONE_SETTLE_MS, adopt, around, boxParam, cleanBox, isKnown, listCamera, moveWatch, reframe, visibleRect, zoneFor,
  type Clock, type Holding, type ListState, type MapLook,
} from "../src/lib/zone.ts";

const BOX = { west: -74.02, south: 40.7, east: -73.95, north: 40.76 };
const look = (zoom: number, box = BOX, reader = true): MapLook => ({ zoom, center: [-73.98, 40.73], box, reader });

test("an area is what the reader sees, at whatever zoom, and the camera that showed it", () => {
  assert.deepEqual(zoneFor("FoodNYC", look(12.4)), { city: "FoodNYC", box: BOX, center: [-73.98, 40.73], zoom: 12.4 });
  // The reader asks for it by name (App.tsx searchArea), so one as wide as the city is still one.
  assert.ok(zoneFor("FoodNYC", look(10)));
  // Another settled look is another box.
  const moved = zoneFor("FoodNYC", look(13, { west: -74, south: 40.71, east: -73.97, north: 40.73 }));
  assert.deepEqual(moved?.box, { west: -74, south: 40.71, east: -73.97, north: 40.73 });
});

test("no area with nothing of the map in sight, or none that can be asked for", () => {
  assert.equal(zoneFor("FoodNYC", { ...look(15), box: null }), null);
  assert.equal(zoneFor("FoodNYC", look(2, { west: 170, south: 40, east: -170, north: 41 })), null);
});

test("a box is rounded to about a metre and held to one copy of the world", () => {
  assert.deepEqual(cleanBox({ west: -74.0123456, south: 40.7000049, east: -73.9500051, north: 40.76 }),
    { west: -74.01235, south: 40.7, east: -73.95001, north: 40.76 });
  assert.deepEqual(cleanBox({ west: -190, south: -95, east: 190, north: 95 }), { west: -180, south: -90, east: 180, north: 90 });
  assert.equal(cleanBox({ west: 170, south: 40, east: -170, north: 41 }), null, "across the antimeridian is never sent");
  assert.equal(cleanBox({ west: Number.NaN, south: 40, east: -73, north: 41 }), null);
  assert.equal(boxParam(BOX), "-74.02,40.7,-73.95,40.76");
});

test("places are asked for a little past the view, so a short drag asks for nothing", () => {
  const area = around(BOX);
  assert.deepEqual(area, { west: -74.0375, south: 40.685, east: -73.9325, north: 40.775 });
  const moved = (by: number) => ({ ...BOX, west: BOX.west + by, east: BOX.east + by });
  assert.ok(isKnown(BOX, [area!]));
  assert.ok(isKnown(moved(0.01), [area!]));
  assert.ok(!isKnown(moved(0.02), [area!]), "past the edge of what was asked for");
  assert.ok(isKnown({ west: -74, south: 40.71, east: -73.97, north: 40.73 }, [area!]), "closer in");
  assert.ok(!isKnown(BOX, []));
  // Two areas side by side that hold a view only between them are not enough to know it by.
  assert.ok(!isKnown(BOX, [{ ...BOX, east: -73.98 }, { ...BOX, west: -73.98 }]));
});

test("the area is the part of the map its frame shows, on a desk and a phone", () => {
  const desk = mapFrame(1440, 900, false, false);
  assert.deepEqual(visibleRect(1440, 900, desk), { x0: desk.left, y0: desk.top, x1: 1440 - desk.right, y1: 900 - desk.bottom });
  // Folding the sheet down shows more of it.
  const up = visibleRect(390, 844, mapFrame(390, 844, false, false))!, folded = visibleRect(390, 844, mapFrame(390, 844, true, false))!;
  assert.deepEqual([up.x0, up.x1, up.y0], [0, 390, folded.y0]);
  assert.ok(folded.y1 > up.y1);
});

test("no area when the panels leave almost none of the map", () => {
  assert.equal(visibleRect(640, 900, { top: 0, right: 0, bottom: 0, left: 614 }), null);
  assert.equal(visibleRect(390, 100, { top: 0, right: 0, bottom: 80, left: 0 }), null);
});

test("folding the sheet or resizing reshapes a zone in force, and never starts or ends one", () => {
  const z = zoneFor("FoodNYC", look(12.4))!;
  const wider = { west: -74.05, south: 40.68, east: -73.9, north: 40.78 };
  assert.deepEqual(reframe(z, look(12.4, wider, false))?.box, wider);
  assert.equal(reframe(null, look(15, wider, false)), null);
  assert.equal(reframe(z, { ...look(12.4, wider, false), box: null }), z, "no visible area keeps the last one");
});

// ---- Where the camera goes ----

const state = (s: Partial<ListState> = {}): ListState => ({
  city: "FoodNYC", zone: null, areaRows: false, failed: false, frameId: "list|FoodNYC|a", held: null, ...s,
});

test("inside a zone the camera is the zone's, named once so the map never refits under the reader", () => {
  const z = zoneFor("FoodNYC", look(12.4))!;
  assert.deepEqual(listCamera(state({ zone: z, areaRows: true })), { kind: "zone", id: "zone|FoodNYC", center: [-73.98, 40.73], zoom: 12.4 });
  const panned = listCamera(state({ zone: { ...z, center: [-73.9, 40.7] } }));
  assert.equal(panned.kind === "zone" && panned.id, "zone|FoodNYC");
  assert.deepEqual(listCamera(state({ city: "chicagofood", zone: z })), { kind: "frame" }, "another city's zone is not this one's");
});

test("given up, the area's rows still on screen hold the camera under the zone's name, with nowhere to go", () => {
  assert.deepEqual(listCamera(state({ areaRows: true })), { kind: "still", id: "zone|FoodNYC" });
});

test("a list that failed never moves the camera", () => {
  assert.deepEqual(listCamera(state({ failed: true })), { kind: "still", id: "failed|FoodNYC" });
  assert.deepEqual(listCamera(state({ failed: true, held: "list|FoodNYC|a" })).kind, "still");
});

test("a held camera stays wherever it is: there is no remembered camera to fly to", () => {
  const cam = listCamera(state({ held: "list|FoodNYC|a" }));
  assert.deepEqual(cam, { kind: "still", id: "list|FoodNYC|a" });
  assert.deepEqual(listCamera(state({ held: "list|FoodNYC|b" })), { kind: "frame" }, "another list frames its pins");
});

const after = (h: Holding, s: Partial<Parameters<typeof adopt>[1]> = {}) =>
  adopt(h, { city: "FoodNYC", zone: false, areaRows: false, current: true, frameId: "list|FoodNYC|top", placeOpen: false, ...s });

test("out of a zone by hand, the whole city's rows make the reader's camera that list's view", () => {
  const leaving: Holding = { leaving: "FoodNYC", held: null };
  assert.deepEqual(after(leaving, { areaRows: true, current: false }), leaving, "not while the area's rows are on screen");
  assert.deepEqual(after(leaving, { current: false }), leaving, "not while the city's are loading, or have failed");
  assert.deepEqual(after(leaving), { leaving: null, held: "list|FoodNYC|top" });
  assert.deepEqual(after(leaving, { city: "chicagofood" }), leaving, "only in the city it was left in");
});

test("a failed whole-city list keeps waiting, and a retry that answers still holds the camera", () => {
  let h: Holding = { leaving: "FoodNYC", held: null };
  h = after(h, { current: false }); // the request failed: no rows, not current
  assert.equal(listCamera(state({ failed: true, held: h.held })).kind, "still");
  h = after(h); // the retry answered
  assert.deepEqual(listCamera(state({ frameId: "list|FoodNYC|top", held: h.held })), { kind: "still", id: "list|FoodNYC|top" });
});

test("the held camera lasts only while it is that list: another sort, and back, frames each", () => {
  let h: Holding = { leaving: null, held: "list|FoodNYC|top" };
  h = after(h, { frameId: "list|FoodNYC|top", current: false }); // gems loading, top's rows dimmed
  assert.equal(h.held, "list|FoodNYC|top");
  h = after(h, { frameId: "list|FoodNYC|gems" }); // gems arrived
  assert.equal(h.held, null);
  assert.deepEqual(listCamera(state({ frameId: "list|FoodNYC|gems", held: h.held })), { kind: "frame" });
  h = after(h, { frameId: "list|FoodNYC|top" }); // and back to top
  assert.deepEqual(listCamera(state({ frameId: "list|FoodNYC|top", held: h.held })), { kind: "frame" });
});

test("a restaurant opened ends the hold, so closing it frames the list as before there were zones", () => {
  assert.deepEqual(after({ leaving: null, held: "list|FoodNYC|top" }, { placeOpen: true }), { leaving: null, held: null });
  assert.deepEqual(after({ leaving: "FoodNYC", held: null }, { placeOpen: true }), { leaving: null, held: null });
});

// ---- The shared first page ----

test("only the whole city's first page is shared, so a list kept to an area never forgets it", () => {
  assert.equal(sharesFirstPage(0, "", true), true);
  assert.equal(sharesFirstPage(0, "-74,40.7,-73.9,40.8", true), false);
  assert.equal(sharesFirstPage(50, "", true), false);
  assert.equal(sharesFirstPage(0, "", false), false);
});

// ---- Whose move it was ----

/** A clock the test runs by hand. */
function fakeClock() {
  let now = 0;
  let next = 1;
  const due = new Map<number, { at: number; fn: () => void }>();
  const clock: Clock = {
    now: () => now,
    set: (fn, ms) => {
      const id = next++;
      due.set(id, { at: now + ms, fn });
      return id;
    },
    clear: (h) => void due.delete(h as number),
  };
  const advance = (ms: number) => {
    now += ms;
    for (const [id, t] of [...due].sort((a, b) => a[1].at - b[1].at)) {
      if (t.at <= now) {
        due.delete(id);
        t.fn();
      }
    }
  };
  return { clock, advance };
}

function watched() {
  const { clock, advance } = fakeClock();
  let looks = 0;
  const w = moveWatch(() => void looks++, ZONE_SETTLE_MS, clock);
  return { w, advance, looks: () => looks };
}

test("the app's own moves never count: flying to a city, a restaurant, a fitted list", () => {
  const { w, advance, looks } = watched();
  w.app();
  w.start(false);
  w.move(false);
  w.end(false);
  advance(5000);
  assert.equal(looks(), 0);
});

test("a reader's move counts once it has settled, not on every frame", () => {
  const { w, advance, looks } = watched();
  w.start(true);
  for (let i = 0; i < 30; i++) w.move(true);
  advance(1000);
  assert.equal(looks(), 0, "nothing while the move is under way");
  w.end(true);
  advance(ZONE_SETTLE_MS - 1);
  assert.equal(looks(), 0);
  advance(1);
  assert.equal(looks(), 1);
});

test("moving again before the map settles waits for the second move to end", () => {
  const { w, advance, looks } = watched();
  w.start(true);
  w.end(true);
  advance(ZONE_SETTLE_MS / 2);
  w.start(true);
  advance(ZONE_SETTLE_MS);
  assert.equal(looks(), 0);
  w.end(true);
  advance(ZONE_SETTLE_MS);
  assert.equal(looks(), 1);
});

test("the app taking the camera before a reader's move settles calls it off", () => {
  const { w, advance, looks } = watched();
  w.start(true);
  w.end(true);
  advance(10);
  w.app(); // opening a restaurant flies to it
  w.start(false);
  w.end(false);
  advance(5000);
  assert.equal(looks(), 0);
});

test("a reader who takes over a move the app began has moved the map", () => {
  const { w, advance, looks } = watched();
  w.app();
  w.start(false);
  w.move(false);
  w.move(true); // a drag stops the flight
  w.end(false);
  advance(ZONE_SETTLE_MS);
  assert.equal(looks(), 1);
});

test("a wheel during the app's flight takes it over, though the zoom carries no originalEvent", () => {
  const { w, advance, looks } = watched();
  w.app();
  w.start(false);
  w.input(); // the reader turns the wheel; MapLibre stops the flight
  w.end(false);
  advance(40);
  w.start(false);
  w.move(false);
  w.end(false);
  advance(ZONE_SETTLE_MS);
  assert.equal(looks(), 1);
});

test("a turn of the wheel counts though MapLibre's zoom for it carries no originalEvent", () => {
  const { w, advance, looks } = watched();
  w.input(); // the wheel event on the map
  advance(40); // MapLibre waits to tell a wheel from a trackpad
  w.start(false);
  w.move(false);
  advance(200);
  w.end(false);
  advance(ZONE_SETTLE_MS);
  assert.equal(looks(), 1);
});

test("a press just before the app moves the camera does not make the app's flight the reader's", () => {
  const { w, advance, looks } = watched();
  w.input(); // a press on the map
  advance(50);
  w.app(); // the list arrives and the map fits it
  w.start(false);
  w.move(false);
  w.end(false);
  advance(5000);
  assert.equal(looks(), 0);
});

test("a hand on the map long before an app move does not make it the reader's", () => {
  const { w, advance, looks } = watched();
  w.input();
  advance(INPUT_MS + 1);
  w.start(false);
  w.move(false);
  w.end(false);
  advance(5000);
  assert.equal(looks(), 0);
});

test("stopping the watch drops a look that has not settled", () => {
  const { w, advance, looks } = watched();
  w.start(true);
  w.end(true);
  w.stop();
  advance(5000);
  assert.equal(looks(), 0);
});
