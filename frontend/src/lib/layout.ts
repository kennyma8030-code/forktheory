// How wide the city view's panels are at a given window width, and so where
// the map shows between them. The styles take these numbers as custom
// properties (shell/Shell.css) and the map takes them as its padding, so the
// two cannot disagree. Pure, so the arithmetic can be tested on its own
// (frontend/tests).

/** At or below this there is one panel at a time, the list is a sheet over
 *  the bottom of the map, and the side bar is a row along the foot. */
export const PHONE = 720;
/** Under this the side bar is only its icons. */
export const ICONS_ONLY = 1240;

/** From here the name is set larger and the side bar is wider (shell/Shell.css). */
export const WIDE = 1700;

/** The margin around the frame, and the gap between two panels in it. */
export const MARGIN = 14;
export const GAP = 7;

const AIR = 40;       // between a panel and anything the map centres
const MAP_LEAST = 150; // less map than this beside a restaurant is no use: it lies over the list instead

/** Pixels in from each edge of the map. */
export interface Edges {
  top: number;
  right: number;
  bottom: number;
  left: number;
}

export interface CityLayout {
  phone: boolean;
  /** The side bar shows its icons and no words. */
  icons: boolean;
  side: number;
  list: number;
  place: number;
  /** The text's distance from a panel's edge. */
  edge: number;
  /** The open restaurant lies over the list, there being no room beside it. */
  over: boolean;
  /** The x the list ends at, where its handle is, and the x the restaurant starts at. */
  listEnd: number;
  placeLeft: number;
  /** The x where the map's window starts, with nothing open and with a restaurant. */
  mapLeft: number;
  mapLeftOpen: number;
}

/** `shut` is the list put away by its handle (shell/Fold.tsx): what stood
 *  beside it then starts at the side bar. A phone folds its sheet instead. */
export function cityLayout(width: number, shut = false): CityLayout {
  if (width <= PHONE) {
    return { phone: true, icons: false, side: 0, list: width, place: width, edge: 18, over: true, listEnd: 0, placeLeft: 0, mapLeft: 0, mapLeftOpen: 0 };
  }
  const icons = width < ICONS_ONLY;
  // From 1381 on the list is wide enough for its filters to stand in two rows.
  const [side, list, place, edge] = width >= WIDE ? [240, 520, 440, 24] : width > 1380 ? [200, 504, 400, 22] : icons ? [68, 412, 368, 18] : [200, 424, 368, 18];
  const listEnd = shut ? side : side + list, mapLeft = shut ? side : listEnd + GAP;
  const over = width - MARGIN - (mapLeft + place + GAP) < MAP_LEAST;
  return { phone: false, icons, side, list, place, edge, over, listEnd, placeLeft: over ? side : mapLeft, mapLeft, mapLeftOpen: over ? mapLeft : mapLeft + place + GAP };
}

/** On a phone the list is a sheet over the bottom of the map: this share of
 *  the height, or this many pixels folded down to see the map, which is its
 *  handle and the search bar. Both stand on the row of pages along the foot. */
export const SHEET = 0.56;
export const SHEET_PEEK = 82;
export const FOOT = 58;
/** The bar with the city and the search along the top of a phone. */
export const TOPBAR = 56;

/** What of the whole window the map does not show, from each edge: the
 *  frame it is seen through. */
export function mapFrame(width: number, height: number, peek: boolean, open: boolean, shut = false): Edges {
  const l = cityLayout(width, shut);
  if (l.phone) return { top: TOPBAR, right: 0, bottom: sheetHeight(height, peek) + FOOT, left: 0 };
  return { top: MARGIN, right: MARGIN, bottom: MARGIN, left: open ? l.mapLeftOpen : l.mapLeft };
}

export const sheetHeight = (height: number, peek: boolean) => (peek ? SHEET_PEEK : Math.round(height * SHEET));

/** Where the sheet can rest: folded down, over part of the map, or up to the
 *  bar along the top. */
export type Rest = "peek" | "half" | "full";
export type Stops = Record<Rest, number>;
const SLIVER = 8; // of the map, left in sight over a sheet that is all the way up
export const sheetStops = (height: number): Stops =>
  ({ peek: SHEET_PEEK, half: sheetHeight(height, false), full: Math.max(sheetHeight(height, false), height - TOPBAR - FOOT - SLIVER) });

const FLICK = 0.4; // pixels a millisecond: faster than a finger that is placing the sheet

/** Where a sheet let go of at height `at` comes to rest: the next stop the way
 *  it was flicked, or else the nearest. `speed` is down the page. */
export function restAt(at: number, stops: Stops, speed: number): Rest {
  const all: Rest[] = ["peek", "half", "full"];
  if (speed > FLICK) return [...all].reverse().find((r) => stops[r] < at) ?? "peek";
  if (speed < -FLICK) return all.find((r) => stops[r] > at) ?? "full";
  return all.reduce((near, r) => (Math.abs(stops[r] - at) < Math.abs(stops[near] - at) ? r : near));
}

/** The map's padding: its frame, and air inside it so that no pin the map
 *  frames is cut by an edge. The air gives way before a narrow map does. */
export function mapPadding(width: number, frame: Edges): Edges {
  const air = Math.min(AIR, Math.max(16, Math.round((width - frame.left - frame.right) * 0.12)));
  return { top: frame.top + air + 8, right: frame.right + air, bottom: frame.bottom + air, left: frame.left + air };
}
