// Which of a list's places wear a pin on the map, and which of those have room
// to say their name. A list runs to thousands of places and the map has room
// for a few dozen pins at a time, so the best placed of the ones in view wear
// one and every other place is a dot in its score's colour (map/style.ts),
// more of them turning into pins, and more pins into names, as the reader
// zooms in. A spot here is the middle of a pin, not the place it points at. Pure, so the rules can be tested on
// their own (frontend/tests).
import { HUES } from "./mine.ts";

/** Where a place is on the screen, in px. */
export interface Spot {
  x: number;
  y: number;
}

/** A part of the map, in px. */
export interface Box {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

/** Two pins nearer than this both ways lie on each other: one is some 64px by
 *  32 (map/map.css) and wants a little ground around it. */
const PIN_GAP = { x: 74, y: 44 };
/** Half a pin, for what one may not lie on. */
export const PIN_HALF = { x: 34, y: 16 };
/** One pin for about this much open map, in px²: a laptop's window beside
 *  the list has room for four dozen, so the map is still there to be read. */
const PIN_AREA = 12_000;
const FEWEST = 8;
/** However big the screen. Each pin is moved on every frame of a zoom, and at
 *  twice as many the zoom stuttered on a large one. */
const MOST = 72;
/** What a short answer may fill the map with: each of its places was asked for. */
export const MOST_FACES = MOST;

/** How much nearer the edge of the map's window than the padding (lib/layout.ts
 *  mapPadding) the middle of a pin may stand: as far as shows all of it. */
const EDGE_AIR = 6;
/** What the zoom buttons and the credit take of the bottom right corner
 *  (shell/Shell.css), with half a pin added so that none is cut by them. */
const CONTROLS = { width: 72, height: 134 };
const CREDIT = { width: 316, height: 26 };
/** And the offer to search the area, of the middle of the top: kept clear
 *  before it is made, so that no pin has to leave when it is. */
const OFFER = { width: 226, height: 30 };

/** The part of a map of this size that a pin may stand in: what the frame
 *  shows of it, less a margin. The padding is the frame's own edges. */
export function openBox(
  width: number, height: number, padding: { top: number; right: number; bottom: number; left: number },
): Box {
  const taken = (pad: number) => Math.max(0, pad - EDGE_AIR);
  return { left: taken(padding.left), top: taken(padding.top), right: width - taken(padding.right), bottom: height - taken(padding.bottom) };
}

/** What stands on the map at the edges of `box`, which no pin goes under: the
 *  credit and, but for a phone, whose map has no room to spare, the zoom
 *  buttons and the offer to search here. */
export const corners = (box: Box, desk = true): Box[] => [
  { ...box, left: box.right - CREDIT.width, top: box.bottom - CREDIT.height },
  ...(desk ? [
    { ...box, left: box.right - CONTROLS.width, top: box.bottom - CONTROLS.height },
    { left: (box.left + box.right - OFFER.width) / 2, right: (box.left + box.right + OFFER.width) / 2, top: box.top, bottom: box.top + OFFER.height },
  ] : []),
];

/** How many pins a box has room for. */
export function pinBudget(box: Box): number {
  const area = Math.max(0, box.right - box.left) * Math.max(0, box.bottom - box.top);
  return Math.max(FEWEST, Math.min(MOST, Math.round(area / PIN_AREA)));
}

const inBox = (s: Spot, b: Box) => s.x >= b.left && s.x <= b.right && s.y >= b.top && s.y <= b.bottom;

/** Spots kept so far, in cells the size of the gap, so that asking whether
 *  a new one is too near looks at nine cells and not at every spot. */
function spacer(gap: Spot) {
  const cells = new Map<number, Spot[]>();
  const cell = (cx: number, cy: number) => cx * 2_097_152 + cy;
  return {
    near(s: Spot): boolean {
      const cx = Math.floor(s.x / gap.x);
      const cy = Math.floor(s.y / gap.y);
      for (let i = cx - 1; i <= cx + 1; i++) {
        for (let j = cy - 1; j <= cy + 1; j++) {
          for (const o of cells.get(cell(i, j)) ?? []) {
            if (Math.abs(o.x - s.x) < gap.x && Math.abs(o.y - s.y) < gap.y) return true;
          }
        }
      }
      return false;
    },
    add(s: Spot) {
      const id = cell(Math.floor(s.x / gap.x), Math.floor(s.y / gap.y));
      const held = cells.get(id);
      if (held) held.push(s);
      else cells.set(id, [s]);
    },
  };
}

interface Around {
  /** The open place: it wears a pin wherever it is and whatever is beside it. */
  keep?: number;
  /** What the open place's name takes beside its pin, which nothing else may
   *  have, not even one that was there first. */
  held?: Box;
  /** What a pin may not cover: a neighbourhood's name, the zoom buttons. */
  taken?: Box[];
  /** The ones wearing a pin already, which a name arriving late under them
   *  does not take it from: the map would flicker as its names came in. */
  worn?: (index: number) => boolean;
}

/**
 * Which of `spots` wear a pin, as indexes into it. `spots` are a list's
 * places best first, on screen or off it.
 *
 * Pins are spaced over every spot, not only the ones in view, so dragging
 * the map does not change which of two neighbours has the pin; then the best
 * `most` of them inside the box are drawn.
 */
export function pinRoom(spots: Spot[], box: Box, most: number, { keep = -1, held, taken = [], worn = () => false }: Around = {}): number[] {
  const spaced = spacer(PIN_GAP);
  const faces: number[] = [];
  if (spots[keep]) {
    spaced.add(spots[keep]);
    faces.push(keep);
  }
  let room = most;
  spots.forEach((s, i) => {
    if (i === keep || spaced.near(s)) return;
    if (held && inBox(s, held)) return;
    if (!worn(i) && taken.some((b) => inBox(s, b))) return;
    spaced.add(s);
    if (room > 0 && inBox(s, box)) {
      faces.push(i);
      room--;
    }
  });
  return faces;
}

/** About how wide a name is in a pin (map/map.css .pin-n), which cuts a long
 *  one. Reckoned and not measured: it only has to say what fits. */
export const nameWidth = (name: string) => Math.min(150, Math.round(name.length * 7.2)) + 8;

/** What a pin saying `name` keeps the middle of any other out of. */
export function nameBox(s: Spot, name: string): Box {
  const half = nameWidth(name) / 2 + PIN_GAP.x;
  return { left: s.x - half, right: s.x + half, top: s.y - PIN_GAP.y, bottom: s.y + PIN_GAP.y };
}

/**
 * Which of `pins` (indexes into `spots`, best first) have room beside them to
 * say their name: one that would lie on another pin, on a better one's name or
 * on something `taken`, or reach out of `box`, keeps quiet until it is
 * pointed at.
 */
export function pinNames(pins: number[], spots: Spot[], names: (index: number) => string, box: Box, taken: Box[] = []): number[] {
  const wide = new Map<number, number>();
  for (const i of pins) {
    const grown = nameWidth(names(i)) / 2;
    const s = spots[i];
    const clear = pins.every((j) => j === i || Math.abs(spots[j].y - s.y) >= PIN_GAP.y
      || Math.abs(spots[j].x - s.x) >= PIN_GAP.x + grown + (wide.get(j) ?? 0));
    const inside = s.x - grown >= box.left && s.x + grown <= box.right;
    if (clear && inside && !taken.some((b) => s.x + grown >= b.left && s.x - grown <= b.right && s.y >= b.top && s.y <= b.bottom)) wide.set(i, grown);
  }
  return [...wide.keys()];
}

/** The hue of a score, in degrees, read against the city's average: the same
 *  sum as styles/global.css .q, for the dots, which the map draws itself and
 *  no stylesheet reaches. */
export function scoreHue(percent: number, average: number): number {
  const floor = Math.max(0, average - 30);
  const share = (v: number) => Math.max(0, Math.min(1, v));
  const step = (share((percent - floor) / (average - floor)) + share((percent - average) / (100 - average))) * 2;
  const under = Math.min(HUES.length - 2, Math.floor(step));
  return Math.round(HUES[under] + (HUES[under + 1] - HUES[under]) * (step - under));
}

export interface PoolState<T> {
  /** The places the pins endpoint last gave, or null. */
  places: T | null;
  failed: boolean;
  /** Another answer is on its way. */
  loading: boolean;
  /** The list (its request key) the places answer. */
  asked: string | null;
  /** The list the rows on screen answer, or null with none on screen. */
  rows: string | null;
  /** The list asked for now. */
  current: string | null;
  city: string;
}

/**
 * Which of a list's places (the pins endpoints) the map draws, and whether
 * their positions may number the pins against the rows beside them.
 *
 * Numbered only when the places answer the same list as the rows on screen:
 * an area's positions are counted within it (app/routers/ledger.py), so the
 * places of another area or sort would put the wrong numbers on the pins.
 * Otherwise the places are still drawn, unnumbered, while they are the
 * newest there are for this city: while the next list's are on their way,
 * or when they are the current list's and its rows are what is late. So a
 * pan, a sort or a filter never empties the map down to a page's worth of
 * pins and fills it again. Null after a failure, or for another city: the
 * map then pins the rows read so far.
 */
export function poolToDraw<T>(s: PoolState<T>): { pool: T | null; numbered: boolean } {
  if (s.places === null || s.failed || s.asked === null) return { pool: null, numbered: false };
  if (s.asked === s.rows) return { pool: s.places, numbered: true };
  const newest = s.asked.startsWith(`${s.city}|`) && (s.loading || s.asked === s.current);
  return { pool: newest ? s.places : null, numbered: false };
}
