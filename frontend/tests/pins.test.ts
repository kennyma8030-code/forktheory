// Run with: npm test
import { test } from "node:test";
import assert from "node:assert/strict";
import { MOST_FACES, corners, nameBox, openBox, pinBudget, pinNames, pinRoom, poolToDraw, scoreHue, type Box, type PoolState, type Spot } from "../src/lib/pins.ts";
import { HUES } from "../src/lib/mine.ts";

const WINDOW: Box = { left: 0, top: 0, right: 1000, bottom: 800 };

const AREA = [[1, "b", "B", 40.7, -74]];
const LIST = "FoodNYC|top|365|||";
const HERE = `${LIST}|-74,40.6,-73.9,40.8|0`;
const THERE = `${LIST}|-74.1,40.6,-74,40.8|0`;
const pool = (s: Partial<PoolState<typeof AREA>>) =>
  poolToDraw({ places: AREA, failed: false, loading: false, asked: HERE, rows: HERE, current: HERE, city: "FoodNYC", ...s });

test("a list's places number the pins only against the rows they were asked for beside", () => {
  // The same ask: the area's places, numbered within the area as its rows are.
  assert.deepEqual(pool({}), { pool: AREA, numbered: true });
  // An area's places never number the whole city's rows, nor another area's.
  assert.equal(pool({ rows: `${LIST}||0`, current: `${LIST}||0`, loading: true }).numbered, false);
  assert.equal(pool({ rows: THERE, current: THERE, loading: true }).numbered, false);
});

test("a pan, sort or filter keeps the last places on the map until the next ones land", () => {
  // The rows of the new area came first; its places are on their way: the
  // last area's places stay drawn, unnumbered, instead of a page of pins.
  assert.deepEqual(pool({ rows: THERE, current: THERE, loading: true }), { pool: AREA, numbered: false });
  // The new places came first and the rows are late: drawn, unnumbered.
  assert.deepEqual(pool({ asked: THERE, rows: HERE, current: THERE }), { pool: AREA, numbered: false });
  // Both still the last list's while the next loads: numbered against each other.
  assert.deepEqual(pool({ current: THERE, loading: true }), { pool: AREA, numbered: true });
});

test("a failed ask, another city's places, or places nothing is coming to replace are not drawn", () => {
  assert.equal(pool({ failed: true }).pool, null);
  assert.equal(pool({ places: null }).pool, null);
  assert.equal(pool({ asked: "FoodLosAngeles|top|365|||||0", rows: THERE, current: THERE, loading: true }).pool, null);
  assert.equal(pool({ rows: THERE, current: THERE, loading: false }).pool, null, "the old list's, with no new answer coming");
});
const at = (x: number, y: number): Spot => ({ x, y });

test("a face stands inside the window the frame leaves of the map", () => {
  // A desk: the list on the left, the frame's margin on the other three sides.
  assert.deepEqual(openBox(1440, 900, { top: 62, right: 54, bottom: 54, left: 731 }), { left: 725, top: 56, right: 1392, bottom: 852 });
  // No frame, no margin: never a box larger than the map.
  assert.deepEqual(openBox(390, 844, { top: 0, right: 0, bottom: 0, left: 0 }), { left: 0, top: 0, right: 390, bottom: 844 });
});

test("a bigger view has room for more faces, about four dozen on a laptop", () => {
  const phone = pinBudget({ left: 14, top: 90, right: 376, bottom: 300 });
  const laptop = pinBudget({ left: 717, top: 48, right: 1400, bottom: 860 });
  assert.ok(phone >= 8 && phone < laptop);
  assert.ok(laptop >= 42 && laptop <= 52);
  // However big the screen, a list never shows more than a short answer may.
  assert.ok(pinBudget({ left: 0, top: 0, right: 9000, bottom: 9000 }) <= MOST_FACES);
  assert.equal(pinBudget({ left: 0, top: 0, right: 0, bottom: 0 }), 8);
});

test("of two places that would lie on each other the better wears the face", () => {
  assert.deepEqual(pinRoom([at(500, 400), at(530, 420), at(700, 400)], WINDOW, 60), [0, 2]);
});

test("only what is in view wears a face, and it is the best of it", () => {
  const spots = [at(-200, 400), at(100, 100), at(300, 100), at(500, 100), at(2000, 100)];
  assert.deepEqual(pinRoom(spots, WINDOW, 60), [1, 2, 3]);
  assert.deepEqual(pinRoom(spots, WINDOW, 2), [1, 2]);
});

test("which of two neighbours has the face does not turn on what is in view", () => {
  // The better one is just off the left edge: its neighbour does not take
  // the face, or the two would swap as the map is dragged.
  const spots = [at(-5, 400), at(10, 400)];
  assert.deepEqual(pinRoom(spots, WINDOW, 60), []);
  assert.deepEqual(pinRoom(spots.map((s) => at(s.x + 50, s.y)), WINDOW, 60), [0]);
});

test("the open place wears a face wherever it is and whatever is beside it", () => {
  const spots = [at(500, 400), at(504, 402), at(-300, 100)];
  assert.deepEqual(pinRoom(spots, WINDOW, 60, { keep: 1 }), [1]);
  assert.deepEqual(pinRoom(spots, WINDOW, 60, { keep: 2 }), [2, 0]);
  // And costs the view none of its room.
  assert.deepEqual(pinRoom([at(100, 100), at(300, 100), at(500, 100)], WINDOW, 2, { keep: 2 }), [2, 0, 1]);
});

test("no face covers a name or the zoom buttons, unless it was there first", () => {
  const name: Box = { left: 480, top: 380, right: 520, bottom: 420 };
  const spots = [at(500, 400), at(530, 400), at(960, 700)];
  // The place on the name gives its room to its neighbour.
  assert.deepEqual(pinRoom(spots, WINDOW, 60, { taken: [name, ...corners(WINDOW)] }), [1]);
  assert.deepEqual(pinRoom(spots, WINDOW, 60, { taken: [name], worn: (i) => i === 0 }), [0, 2]);
});

test("two pins may stand one over the other nearer than side by side", () => {
  assert.deepEqual(pinRoom([at(500, 400), at(500, 445), at(550, 490)], WINDOW, 60), [0, 1, 2]);
  assert.deepEqual(pinRoom([at(500, 400), at(550, 400), at(575, 400)], WINDOW, 60), [0, 2]);
});

test("the open place's name is lain on by nothing, even what was there first", () => {
  const spots = [at(500, 400), at(590, 400), at(590, 450)];
  assert.deepEqual(pinRoom(spots, WINDOW, 60, { keep: 0 }), [0, 1, 2]);
  assert.deepEqual(pinRoom(spots, WINDOW, 60, { keep: 0, held: nameBox(spots[0], "Balthazar"), worn: () => true }), [0, 2]);
});

test("a pin says its name where that lies on no other pin, name or street sign", () => {
  const say = () => "Balthazar";
  // Alone it does; with another close at its side neither has the room.
  assert.deepEqual(pinNames([0], [at(500, 400)], say, WINDOW), [0]);
  assert.deepEqual(pinNames([0, 1], [at(500, 400), at(580, 400)], say, WINDOW), []);
  // Room for one name between them, which the better place gets.
  assert.deepEqual(pinNames([0, 1], [at(500, 400), at(630, 400)], say, WINDOW), [0]);
  assert.deepEqual(pinNames([0, 1], [at(500, 400), at(500, 460)], say, WINDOW), [0, 1]);
  assert.deepEqual(pinNames([0], [at(500, 400)], say, WINDOW, [{ left: 520, top: 380, right: 600, bottom: 420 }]), []);
  // Nor does one whose name the window's edge would cut.
  assert.deepEqual(pinNames([0], [at(30, 400)], say, WINDOW), []);
});

test("a list of thousands is thinned to what the view holds", () => {
  // Three thousand places heaped on a few streets, as a city's list is.
  const spots: Spot[] = [];
  let seed = 7;
  const next = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
  for (let i = 0; i < 3000; i++) spots.push(at(300 + next() * 400, 200 + next() * 400));
  const got = pinRoom(spots, WINDOW, 30);
  // As many as lie clear of each other in that crowd, and never more than asked.
  assert.ok(got.length > 20 && got.length <= 30);
  for (const a of got) {
    for (const b of got) {
      if (a !== b) assert.ok(Math.abs(spots[a].x - spots[b].x) >= 74 || Math.abs(spots[a].y - spots[b].y) >= 44);
    }
  }
});

test("a score's hue runs through a rating's five colours, the average the middle one", () => {
  assert.deepEqual([40, 55, 70, 85, 100].map((p) => scoreHue(p, 70)), HUES);
  assert.equal(scoreHue(10, 70), HUES[0]);
  // A thing the city is bad at: half is well on the green side.
  assert.ok(scoreHue(50, 30) > 60);
});
