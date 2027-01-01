// The part of the map the reader has asked the city's list to be kept to.
// Pure and free of runtime imports, so what area it covers, where the camera
// goes and which camera moves count can be tested without a browser
// (frontend/tests).

import type { Edges } from "./layout";

/** An area in degrees. */
export interface Box {
  west: number;
  south: number;
  east: number;
  north: number;
}

/** Pixels of the map, from its top left corner. */
export interface Rect {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

/** Where the map is (map/MapView.tsx). */
export interface MapLook {
  zoom: number;
  /** [longitude, latitude] of the camera, within the map's padding. */
  center: [number, number];
  /** What the reader can see past the panels, or null when they cover it all. */
  box: Box | null;
  /** A move the reader made has settled. False when only what can be seen
   *  changed under a still camera: the window resized, the sheet folded. */
  reader: boolean;
}

/** A city's list kept to part of its map, and the camera that showed it,
 *  so the map can go back there after a restaurant is closed. */
export interface Zone {
  city: string;
  box: Box;
  center: [number, number];
  zoom: number;
}

/** How long the map has to be still after a reader's move before the list
 *  follows it: one ask for a pan that comes to rest, not one per frame or per
 *  pause in a flick. */
export const ZONE_SETTLE_MS = 350;

/** Less than this, in pixels, is too little map left to call an area. */
const MIN_SIDE = 40;

/** The part of a width x height map that no panel covers, or null if the
 *  panels leave too little of it. */
export function visibleRect(width: number, height: number, cover: Edges): Rect | null {
  const r = { x0: Math.max(0, cover.left), y0: Math.max(0, cover.top), x1: width - Math.max(0, cover.right), y1: height - Math.max(0, cover.bottom) };
  return r.x1 - r.x0 >= MIN_SIDE && r.y1 - r.y0 >= MIN_SIDE ? r : null;
}

// Five decimals is about a metre: finer only makes two asks for one view
// look different to every cache between here and the database.
const round = (v: number) => Math.round(v * 1e5) / 1e5;

/** `b` rounded and held to the world, or null if nothing is left of it. The
 *  API refuses a box across the antimeridian (app/geo.py); the map shows one
 *  copy of the world and no city is near it, so one is never sent. */
export function cleanBox(b: Box): Box | null {
  const out = {
    west: round(Math.max(-180, b.west)), south: round(Math.max(-90, b.south)),
    east: round(Math.min(180, b.east)), north: round(Math.min(90, b.north)),
  };
  const ok = [out.west, out.south, out.east, out.north].every(Number.isFinite) && out.west < out.east && out.south < out.north;
  return ok ? out : null;
}

/** The zone `look` gives `city`: the area the reader can see. Null when the
 *  panels leave none of it in sight. */
export function zoneFor(city: string, look: MapLook): Zone | null {
  const box = look.box && cleanBox(look.box);
  return box && { city, box, center: look.center, zoom: look.zoom };
}

/** `zone` kept to what can be seen now that the view has changed under a
 *  still camera (a resize, the sheet folding): the same zone with the new
 *  box. Never starts or ends one: that is the reader's to do. */
export function reframe(zone: Zone | null, look: MapLook): Zone | null {
  const box = zone && look.box && cleanBox(look.box);
  return zone && box ? { ...zone, box, center: look.center, zoom: look.zoom } : zone;
}

/** `box` as the API's ?bbox= takes it: west,south,east,north. */
export const boxParam = (b: Box) => `${b.west},${b.south},${b.east},${b.north}`;

/** How far past each edge of the view its places are asked for, as a share of
 *  the view: a short drag then finds them there already. */
const AROUND = 0.25;

/** The area to ask for so that `view` and a little round it are known. */
export function around(view: Box): Box | null {
  const dx = (view.east - view.west) * AROUND;
  const dy = (view.north - view.south) * AROUND;
  return cleanBox({ west: view.west - dx, south: view.south - dy, east: view.east + dx, north: view.north + dy });
}

/** Whether all of `view` lies in one of `known`, areas whose every place is
 *  here already, so that there is nothing to ask for. */
export const isKnown = (view: Box, known: Box[]) =>
  known.some((k) => k.west <= view.west && k.south <= view.south && k.east >= view.east && k.north >= view.north);

/** A list's default view: its pins fitted, or a centre and zoom. */
export interface DefaultView {
  bounds?: [[number, number], [number, number]];
  maxZoom?: number;
  center?: [number, number];
  zoom?: number;
}

// ---- Where the camera goes while the list is shown ----

/** zone: the zone's own camera, named once, so the map only goes there when
 *  it was somewhere else (back from a restaurant). still: do not move at all,
 *  not even to make room. frame: frame the list's pins, as it always has. */
export type ListCamera =
  | { kind: "zone"; id: string; center: [number, number]; zoom: number }
  | { kind: "still"; id: string }
  | { kind: "frame" };

export interface ListState {
  city: string;
  zone: Zone | null;
  /** The rows on screen were kept to an area, whatever is asked for now. */
  areaRows: boolean;
  /** The list could not be loaded. */
  failed: boolean;
  /** The name of the view that frames the list's pins (App.tsx). */
  frameId: string;
  /** A frame the reader's own camera stands for (see `adopt`), or null. */
  held: string | null;
}

/**
 * The camera for the list. Inside a zone it is the reader's: the map never
 * refits to rows that are only part of the list. Rows of an area still on
 * screen, a list that failed, or a list whose view the reader's camera
 * stands for hold the camera exactly where it is, wherever that is: a
 * remembered camera is never flown to, since the reader may have moved on.
 */
export function listCamera(s: ListState): ListCamera {
  if (s.zone && s.zone.city === s.city) return { kind: "zone", id: `zone|${s.city}`, center: s.zone.center, zoom: s.zone.zoom };
  if (s.failed) return { kind: "still", id: `failed|${s.city}` };
  if (s.areaRows) return { kind: "still", id: `zone|${s.city}` };
  if (s.held === s.frameId) return { kind: "still", id: s.frameId };
  return { kind: "frame" };
}

export interface Holding {
  /** The reader zoomed out of a zone in this city and the whole city's rows
   *  have not arrived yet. */
  leaving: string | null;
  /** The frame whose view the reader's camera stands for. */
  held: string | null;
}

/**
 * The bookkeeping behind "zooming out by hand leaves the camera where the
 * reader put it". Once the whole city's rows are here after a reader left a
 * zone, the camera they left stands for that list's view (`held`), so the
 * map does not fly to frame it. That lasts only while it is that list: a new
 * sort or filter frames its own list again, and so does a restaurant opened
 * and closed, as before there were zones.
 */
export function adopt(h: Holding, s: { city: string; zone: boolean; areaRows: boolean; current: boolean; frameId: string; placeOpen: boolean }): Holding {
  if (s.placeOpen) return { leaving: null, held: null };
  if (h.leaving === s.city && !s.zone && !s.areaRows && s.current) return { leaving: null, held: s.frameId };
  if (h.held !== null && h.held !== s.frameId && s.current && !s.areaRows) return { leaving: h.leaving, held: null };
  return h;
}

// ---- Whose move it was ----

/** Timers, so that tests can run the clock. */
export interface Clock {
  now: () => number;
  set: (fn: () => void, ms: number) => unknown;
  clear: (handle: unknown) => void;
}

const REAL_CLOCK: Clock = {
  now: () => performance.now(),
  set: (fn, ms) => setTimeout(fn, ms),
  clear: (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
};

/** How recently the reader must have used the map itself for a move without
 *  an originalEvent to be theirs: longer than the wheel's own wait before it
 *  starts zooming. */
export const INPUT_MS = 250;

/**
 * Which of the map's moves are the reader's, and when one has settled. The
 * map's move events carry the DOM event that caused them (originalEvent)
 * when a person did: a drag, a pinch, the zoom buttons, the keys, and the
 * coasting after a flick. The app's own moves, flying to a city or a
 * restaurant or fitting a list, carry none, and must never narrow the list:
 * opening a restaurant would otherwise shrink the list under it.
 *
 * The wheel is the exception. MapLibre (6.19) zooms for a single notch of a
 * mouse wheel from a timer, and the events of that zoom carry no
 * originalEvent, so a turn of the wheel would look like the app's own move.
 * The map tells `input()` about every wheel and press on it instead, and a
 * move under way within INPUT_MS of one counts as the reader's too.
 *
 * Except a move the app started: the map calls `app()` just before it moves
 * the camera itself, and that move is the app's until it ends, whatever
 * input came just before it. The reader's input during it takes over: they
 * have stopped the flight and the moves after are theirs.
 *
 * Feed it the map's movestart, move and moveend with whether each came from
 * a person; `settled` runs once the map has been still for `ms` after a move
 * a person made. Any move starting meanwhile, the app's included, calls it
 * off: the reader is moving again, or the app has taken the camera.
 */
export function moveWatch(settled: () => void, ms: number = ZONE_SETTLE_MS, clock: Clock = REAL_CLOCK) {
  let byReader = false;
  let appMoving = false;
  let timer: unknown = null;
  let touched = -Infinity;
  const cancel = () => {
    if (timer !== null) clock.clear(timer);
    timer = null;
  };
  const recent = () => !appMoving && clock.now() - touched <= INPUT_MS;
  return {
    /** The reader used the map itself: a wheel or a press. */
    input() {
      touched = clock.now();
      appMoving = false;
    },
    /** The app is about to move the camera. Input before this is spent. */
    app() {
      appMoving = true;
      touched = -Infinity;
      cancel();
    },
    start(person: boolean) {
      cancel();
      if (person || recent()) byReader = true;
    },
    move(person: boolean) {
      if (person || recent()) byReader = true;
    },
    end(person: boolean) {
      const mine = byReader || person;
      byReader = false;
      appMoving = false;
      cancel();
      if (mine) {
        timer = clock.set(() => {
          timer = null;
          settled();
        }, ms);
      }
    },
    stop: cancel,
  };
}
