// Which of a list's places wear a face on the map. A list runs to thousands
// of places and the map has room for a few dozen faces at a time, so the best
// placed of the ones in view wear one and every other place is a dot in its
// score's colour (map/style.ts), more of them turning into faces as the reader
// zooms in. Pure and free of runtime imports so the rules can be tested on
// their own (frontend/tests).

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

/** Two faces nearer than this lie on each other: one is 34px across
 *  (map/map.css) and wants a little ground around it. */
const FACE_GAP = 42;
/** One face for about this much open map, in px²: a laptop's window beside
 *  the list has room for some thirty, so the map is still there to be read. */
const FACE_AREA = 21_000;
const FEWEST = 8;
const MOST = 36;
/** What a short answer may fill the map with: each of its places was asked for. */
export const MOST_FACES = 44;

/** How near the edge of the map's window a face may stand. The padding keeps
 *  more air than this inside the frame (lib/layout.ts mapPadding). */
const EDGE_AIR = 14;
/** What the zoom buttons and the credit take of the bottom right corner
 *  (shell/Shell.css), with half a face added so that none is cut by them. */
const CONTROLS = { width: 56, height: 136 };
const CREDIT = { width: 300, height: 26 };

/** The part of a map of this size that a face may stand in: what the frame
 *  shows of it, less a margin. The padding is the frame's own edges. */
export function openBox(
  width: number, height: number, padding: { top: number; right: number; bottom: number; left: number },
): Box {
  const taken = (pad: number) => Math.max(0, pad - EDGE_AIR);
  return { left: taken(padding.left), top: taken(padding.top), right: width - taken(padding.right), bottom: height - taken(padding.bottom) };
}

/** What stands on the map in the corner of `box`, which no face goes under:
 *  the credit and, but for a phone, the zoom buttons. */
export const corners = (box: Box, buttons = true): Box[] => [
  { ...box, left: box.right - CREDIT.width, top: box.bottom - CREDIT.height },
  ...(buttons ? [{ ...box, left: box.right - CONTROLS.width, top: box.bottom - CONTROLS.height }] : []),
];

/** How many faces a box has room for. */
export function pinBudget(box: Box): number {
  const area = Math.max(0, box.right - box.left) * Math.max(0, box.bottom - box.top);
  return Math.max(FEWEST, Math.min(MOST, Math.round(area / FACE_AREA)));
}

const inBox = (s: Spot, b: Box) => s.x >= b.left && s.x <= b.right && s.y >= b.top && s.y <= b.bottom;

/** Spots kept so far, in cells the size of the gap, so that asking whether
 *  a new one is too near looks at nine cells and not at every spot. */
function spacer(gap: number) {
  const cells = new Map<number, Spot[]>();
  const cell = (cx: number, cy: number) => cx * 2_097_152 + cy;
  return {
    near(s: Spot): boolean {
      const cx = Math.floor(s.x / gap);
      const cy = Math.floor(s.y / gap);
      for (let i = cx - 1; i <= cx + 1; i++) {
        for (let j = cy - 1; j <= cy + 1; j++) {
          for (const o of cells.get(cell(i, j)) ?? []) {
            if (Math.hypot(o.x - s.x, o.y - s.y) < gap) return true;
          }
        }
      }
      return false;
    },
    add(s: Spot) {
      const id = cell(Math.floor(s.x / gap), Math.floor(s.y / gap));
      const held = cells.get(id);
      if (held) held.push(s);
      else cells.set(id, [s]);
    },
  };
}

interface Around {
  /** The open place: it wears a face wherever it is and whatever is beside it. */
  keep?: number;
  /** What a face may not cover: a neighbourhood's name, the zoom buttons. */
  taken?: Box[];
  /** The ones wearing a face already, which a name arriving late under them
   *  does not take it from: the map would flicker as its names came in. */
  worn?: (index: number) => boolean;
}

/**
 * Which of `spots` wear a face, as indexes into it. `spots` are a list's
 * places best first, on screen or off it.
 *
 * Faces are spaced over every spot, not only the ones in view, so dragging
 * the map does not change which of two neighbours has the face; then the best
 * `most` of them inside the box are drawn.
 */
export function pinRoom(spots: Spot[], box: Box, most: number, { keep = -1, taken = [], worn = () => false }: Around = {}): number[] {
  const spaced = spacer(FACE_GAP);
  const faces: number[] = [];
  if (spots[keep]) {
    spaced.add(spots[keep]);
    faces.push(keep);
  }
  let room = most;
  spots.forEach((s, i) => {
    if (i === keep || spaced.near(s)) return;
    if (!worn(i) && taken.some((b) => inBox(s, b))) return;
    spaced.add(s);
    if (room > 0 && inBox(s, box)) {
      faces.push(i);
      room--;
    }
  });
  return faces;
}

/** The hue of a score, in degrees, read against the city's average: the same
 *  sum as styles/global.css .q, for the dots, which the map draws itself and
 *  no stylesheet reaches. */
export function scoreHue(percent: number, average: number): number {
  const floor = Math.max(0, average - 30);
  const share = (v: number) => Math.max(0, Math.min(1, v));
  return Math.round(share((percent - floor) / (average - floor)) * 48 + share((percent - average) / (100 - average)) * 92);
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
