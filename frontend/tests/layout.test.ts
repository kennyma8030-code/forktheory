// The city view's panel widths at the window sizes that matter, what of the
// map shows between them, and the small wording helpers the panels share.
// Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { monthYear, whereLine } from "../src/lib/format.ts";
import { FOOT, GAP, ICONS_ONLY, MARGIN, PHONE, SHEET, SHEET_PEEK, TOPBAR, cityLayout, mapFrame, mapPadding, restAt, sheetHeight, sheetStops } from "../src/lib/layout.ts";

const WIDTHS = [721, 800, 1024, 1239, 1240, 1280, 1380, 1381, 1440, 1699, 1700, 1920, 2560];

test("the map's window starts a gap past the list, and past the restaurant when it stands beside it", () => {
  for (const width of WIDTHS) {
    const l = cityLayout(width);
    assert.equal(l.phone, false, `at ${width}`);
    assert.equal(l.mapLeft, l.side + l.list + GAP, `at ${width}`);
    assert.equal(l.mapLeftOpen, l.over ? l.mapLeft : l.mapLeft + l.place + GAP, `at ${width}`);
  }
});

test("with the list put away the map, or the restaurant, starts at the side bar", () => {
  for (const width of WIDTHS) {
    const l = cityLayout(width, true);
    assert.deepEqual([l.listEnd, l.placeLeft, l.mapLeft], [l.side, l.side, l.side], `at ${width}`);
    assert.equal(l.mapLeftOpen, l.over ? l.side : l.side + l.place + GAP, `at ${width}`);
    assert.equal(mapFrame(width, 900, false, false, true).left, l.mapLeft, `at ${width}`);
  }
  assert.equal(cityLayout(PHONE, true).mapLeft, 0);
  assert.deepEqual(mapFrame(390, 844, false, false, true), mapFrame(390, 844, false, false));
});

test("some map is always left to see, a restaurant open or not", () => {
  for (const width of WIDTHS) {
    const l = cityLayout(width);
    assert.ok(width - MARGIN - l.mapLeft >= 150, `the list at ${width} leaves ${width - MARGIN - l.mapLeft}`);
    assert.ok(width - MARGIN - l.mapLeftOpen >= 150, `a restaurant at ${width} leaves ${width - MARGIN - l.mapLeftOpen}`);
  }
});

test("a restaurant stands beside the list where there is room, and over it where there is not", () => {
  assert.deepEqual([1026, 1240, 1280, 1440, 1920].map((w) => cityLayout(w).over), [false, false, false, false, false]);
  assert.deepEqual([721, 800, 1025].map((w) => cityLayout(w).over), [true, true, true]);
});

test("the side bar keeps its words until the window is narrow", () => {
  assert.deepEqual([cityLayout(ICONS_ONLY).icons, cityLayout(ICONS_ONLY).side], [false, 200]);
  assert.deepEqual([cityLayout(ICONS_ONLY - 1).icons, cityLayout(ICONS_ONLY - 1).side], [true, 68]);
});

test("the panels and the text's edge widen with the window, and never the other way", () => {
  assert.deepEqual([1280, 1440, 1920].map((w) => cityLayout(w).list), [424, 504, 520]);
  assert.deepEqual([1280, 1440, 1920].map((w) => cityLayout(w).place), [368, 400, 440]);
  assert.deepEqual([1280, 1440, 1920].map((w) => cityLayout(w).edge), [18, 22, 24]);
  for (let i = 1; i < WIDTHS.length; i++) {
    const a = cityLayout(WIDTHS[i - 1]), b = cityLayout(WIDTHS[i]);
    assert.ok(b.list >= a.list && b.place >= a.place && b.edge >= a.edge, `${WIDTHS[i - 1]} to ${WIDTHS[i]}`);
  }
});

test("a phone is told apart at 720, and gives each panel the whole width", () => {
  const phone = cityLayout(PHONE);
  assert.deepEqual([phone.phone, phone.side, phone.list, phone.place, phone.over], [true, 0, PHONE, PHONE, true]);
  assert.equal(cityLayout(PHONE + 1).phone, false);
});

test("the map is seen through a frame: the margin all round, and the panels on its left", () => {
  const l = cityLayout(1440);
  assert.deepEqual(mapFrame(1440, 900, false, false), { top: MARGIN, right: MARGIN, bottom: MARGIN, left: l.mapLeft });
  assert.equal(mapFrame(1440, 900, false, true).left, l.mapLeftOpen);
  // Folding the sheet is a phone's: it changes nothing here.
  assert.deepEqual(mapFrame(1440, 900, true, false), mapFrame(1440, 900, false, false));
});

test("on a phone it shows between the bar above and the sheet, which folds down to a strip", () => {
  assert.equal(sheetHeight(844, false), Math.round(844 * SHEET));
  assert.equal(sheetHeight(844, true), SHEET_PEEK);
  assert.deepEqual(mapFrame(390, 844, false, false), { top: TOPBAR, right: 0, bottom: Math.round(844 * SHEET) + FOOT, left: 0 });
  assert.equal(mapFrame(390, 844, true, false).bottom, SHEET_PEEK + FOOT);
});

test("a sheet let go of goes to the nearest of its three heights, or the next one the way it was flicked", () => {
  const stops = sheetStops(844);
  assert.deepEqual(stops, { peek: SHEET_PEEK, half: 473, full: 844 - TOPBAR - FOOT - 8 });
  assert.equal(restAt(SHEET_PEEK + 10, stops, 0), "peek");
  assert.equal(restAt(460, stops, 0), "half");
  assert.equal(restAt(700, stops, 0), "full");
  assert.equal(restAt(460, stops, 1), "peek");
  assert.equal(restAt(700, stops, 1), "half");
  assert.equal(restAt(SHEET_PEEK + 10, stops, -1), "half");
  assert.equal(restAt(480, stops, -1), "full");
  // At an end already, it stays there.
  assert.equal(restAt(stops.full, stops, -1), "full");
  assert.equal(restAt(stops.peek, stops, 1), "peek");
});

test("the map's padding is its frame and air inside it, more above for a pin's height", () => {
  const frame = mapFrame(1440, 900, false, false), pad = mapPadding(1440, frame);
  assert.deepEqual(pad, { top: frame.top + 48, right: frame.right + 40, bottom: frame.bottom + 40, left: frame.left + 40 });
});

test("the air gives way before a narrow map does, but some is always kept", () => {
  for (const width of WIDTHS) {
    for (const open of [false, true]) {
      const frame = mapFrame(width, 900, false, open), pad = mapPadding(width, frame);
      const air = pad.left - frame.left, room = width - frame.left - frame.right;
      assert.ok(air >= 16 && air <= 40, `${air} of air at ${width}`);
      assert.ok(room - 2 * air >= room * 0.7, `${room - 2 * air} of ${room} left at ${width}`);
    }
  }
});

test("a place is described without separators", () => {
  assert.equal(whereLine("Pizza", "Greenwich Village"), "Pizza, Greenwich Village");
  assert.equal(whereLine(null, "Flushing"), "Flushing");
  assert.equal(whereLine("Thai", null), "Thai");
  assert.equal(whereLine(null, undefined), "");
});

test("a summary's date reads as a month and a year", () => {
  assert.equal(monthYear("2026-11-08T05:06:20.901849Z"), "November 2026");
  assert.equal(monthYear(null), "");
  assert.equal(monthYear("not a date"), "");
});
