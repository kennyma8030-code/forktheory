import { useCallback, useEffect, useRef, type MutableRefObject } from "react";
import { Map as MapLibre, Marker, setWorkerUrl, type GeoJSONSource, type MapMouseEvent, type PointLike } from "maplibre-gl";
// MapLibre finds its worker beside its own file, which a bundle no longer
// is; asking Vite for the worker's URL keeps the two together in dev and in
// the build.
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";
import "./maplibre.css";
import type { CuisineKind } from "../lib/cuisine";
import { FOOD_ART } from "../lib/food";
import { PHONE, type Edges } from "../lib/layout";
import { mapIsDrawn } from "../lib/drawn";
import { keepNames, namesOf, viewOf } from "../lib/mapNames";
import { calm } from "../lib/motion";
import { priceWord } from "../lib/details";
import { MOST_FACES, PIN_HALF, corners, nameBox, openBox, pinBudget, pinNames, pinRoom, type Box } from "../lib/pins";
import { TONES, levelStep } from "../lib/mine";
import { outOfTen, quality } from "../lib/rating";
import type { Theme } from "../lib/theme";
import { ZONE_SETTLE_MS, moveWatch, visibleRect, type MapLook } from "../lib/zone";
import { AREA_NAMES, LABEL_FONT, PLACES, QUIET, dotOpacity, fontRequest, mapStyle, placeDots, type PlaceDots } from "./style";

setWorkerUrl(workerUrl);
// The map finds out that it needs its lettering only once the first tiles
// have come, and the first faces wait for the names it is used for. Asked for
// here it comes beside the tiles instead of after them.
fetch(LABEL_FONT).catch(() => {});

/** A place on the map. It is a dot in its score's colour, drawn by the map
 *  itself (map/style.ts), or, for the few the view has room for, a face: a
 *  button laid over the map, with its food's picture and its score as the
 *  list writes it, that points at where the place is. Close up, one with
 *  room says its name too. */
export interface MapPin {
  key: string;
  /** Its place in the list beside it; null is an open place the list does
   *  not hold. */
  rank: number | null;
  name: string;
  lat: number;
  lng: number;
  /** What a screen reader says for it: the row's own words. */
  label: string;
  /** The place's percent positive, which colours the pin; null for a place
   *  with too few voices, drawn grey; absent for a pin that is not a rated
   *  place at all (a city), drawn in the accent. */
  pct?: number | null;
  /** The reader's own rating, whose colour it has instead. What it says it
   *  scores is still `pct`. */
  level?: number;
  /** The reader's own word for it, said in place of the score. */
  word?: string;
  /** The kind of cuisine whose picture the face shows; absent for a pin with
   *  none (a city). */
  icon?: CuisineKind;
  /** What its card says under its name: always the cuisine, and the rest for
   *  a place whose row has been read. */
  cuisine?: string | null;
  area?: string | null;
  price?: string | null;
}

/** Where the camera should be. `id` names the view: the map moves when it
 *  changes and holds still while it does not, however often it re-renders. */
export interface MapTarget {
  id: string;
  center?: [number, number];
  zoom?: number;
  /** [[west, south], [east, north]] to fit instead of a centre. */
  bounds?: [[number, number], [number, number]];
  maxZoom?: number;
  /** Stay exactly where the camera is, not even easing the padding: the
   *  camera is the reader's (lib/zone.ts listCamera), and any camera call
   *  would end a gesture they have under way. */
  still?: boolean;
}

/** What the page's own zoom buttons call (shell/MapWindow.tsx). */
export interface MapControls {
  zoomBy: (by: number, event: Event) => void;
}

interface Props {
  controls: MutableRefObject<MapControls | null>;
  target: MapTarget;
  /** The part of the map covered by the panel, so nothing is centred under it. */
  padding: Edges;
  pins: MapPin[];
  /** Whether `pins` are a whole list's places, best first, of which only the
   *  leading few in view wear a face, so that the map can still be read
   *  (lib/pins.ts). False is a short answer, each of them asked for: as many
   *  wear one as do not lie on each other. */
  thin: boolean;
  /** The place of the row the pointer is on, for one further down the list
   *  than `pins` go. Apart from them so that it comes and goes without the
   *  rest being gone over. */
  extra: MapPin | null;
  /** Further locations of the open place, drawn small and without a name. */
  dots: { lat: number; lng: number }[];
  hot: string | null;
  selected: string | null;
  /** False on the landing page, where the map is a backdrop. */
  live: boolean;
  /** Night or day. The map reads its colours off the page (map/style.ts),
   *  so this only says when to read them again. */
  theme: Theme;
  /** What the panels cover of the map, from each edge: left out of the
   *  area a look reports, since nobody can see it. */
  cover: Edges;
  /** Called once a move the reader made has settled, and when what can be
   *  seen changes under a still camera (the cover, the window), with where
   *  the map is (lib/zone.ts). Absent while the reader's moves should not
   *  narrow the list: on the landing page, under a search, beside an open
   *  restaurant. */
  onLook?: (look: MapLook) => void;
  onHot: (key: string | null) => void;
  onPick: (key: string) => void;
}

interface Face {
  marker: Marker;
  el: HTMLButtonElement;
  /** What it was last drawn as. The faces are gone over on every move of the
   *  map, and one that has not changed is left alone. */
  pin: MapPin;
  /** Here only while the pointer is on its row or its dot. It lets the
   *  pointer through, so that moving along a street of dots goes from each to
   *  the next instead of catching on the first one's face. */
  guest: boolean;
}

type Handlers = { current: { onHot: (key: string | null) => void; onPick: (key: string) => void } };

// Each picture is the same string for every face that wears it.
const pictures = new Map<CuisineKind, string>();
function picture(kind: CuisineKind): string {
  let svg = pictures.get(kind);
  if (!svg) {
    svg = `<svg class="food" aria-hidden="true" width="20" height="20" viewBox="0 0 16 16">${FOOD_ART[kind]}</svg>`;
    pictures.set(kind, svg);
  }
  return svg;
}

/** Puts a face for `p` on the map, or brings the one it has up to date.
 *  `order` staggers the entrance of those that arrive together. */
function wear(m: MapLibre, faces: Map<string, Face>, handlers: Handlers, p: MapPin, guest: boolean, order = 0): boolean {
  let f = faces.get(p.key);
  if (f && f.pin === p && f.guest === guest) return false;
  const fresh = !f;
  if (!f) {
    const el = document.createElement("button");
    el.type = "button";
    el.className = "pin";
    el.innerHTML = p.icon === undefined
      ? '<span class="pin-in"><span class="pin-face"></span><span class="pin-tag"></span></span>'
      : '<span class="pin-in"><span class="pin-body"><span class="pin-food"></span><span class="pin-n"><span></span></span><b class="pin-s score"></b></span></span>'
        + '<span class="pin-card"><span class="pin-card-h"><b></b><span class="price"></span></span><span class="meta facts"></span></span>';
    const key = p.key;
    el.addEventListener("mouseenter", () => handlers.current.onHot(key));
    el.addEventListener("mouseleave", () => handlers.current.onHot(null));
    el.addEventListener("focus", () => handlers.current.onHot(key));
    el.addEventListener("blur", () => handlers.current.onHot(null));
    el.addEventListener("click", (e) => {
      e.stopPropagation();
      handlers.current.onPick(key);
    });
    el.style.setProperty("--i", String(Math.min(order, 14)));
    f = { el, pin: p, guest, marker: new Marker({ element: el, anchor: p.icon === undefined ? "center" : "bottom" }).setLngLat([p.lng, p.lat]).addTo(m) };
    faces.set(key, f);
  } else if (f.pin.lng !== p.lng || f.pin.lat !== p.lat) {
    f.marker.setLngLat([p.lng, p.lat]);
  }
  const { el } = f;
  const say = (what: string, words: string) => { el.querySelector(what)!.textContent = words; };
  if (p.icon === undefined) say(".pin-tag", p.name);
  else {
    if (fresh || f.pin.icon !== p.icon) el.querySelector(".pin-food")!.innerHTML = picture(p.icon);
    say(".pin-n span", p.name);
    say(".pin-s", p.word ?? (p.pct == null ? "" : outOfTen(p.pct)));
    say(".pin-card b", p.name);
    say(".pin-card .price", p.price && priceWord(p.price) ? p.price : "");
    el.querySelector(".pin-card .facts")!.replaceChildren(...[p.cuisine, p.area].filter(Boolean).map((said) => {
      const fact = document.createElement("span");
      fact.textContent = said as string;
      return fact;
    }));
  }
  f.pin = p;
  f.guest = guest;
  el.setAttribute("aria-label", p.label);
  el.classList.toggle("city", p.icon === undefined);
  el.classList.toggle("guest", guest);
  const tone = levelStep(p.level)?.tone;
  const shade = tone ? undefined : p.pct;
  TONES.forEach((t) => el.classList.toggle(t, t === tone));
  el.classList.toggle("yours-pin", tone !== undefined);
  el.classList.toggle("q-pin", shade != null);
  el.classList.toggle("unrated", shade === null);
  if (shade != null) el.style.setProperty("--q", String(quality(shade)["--q"]));
  else el.style.removeProperty("--q");
  el.tabIndex = guest ? -1 : 0;
  return fresh;
}

/** Hangs a face's card where the map's window shows all of it: over the face,
 *  clear of the pointer and of the street below, moved along at a side, and
 *  under it at the top. On the way somewhere it hangs straight, since where
 *  the face is now is not where it will be. */
function hang(m: MapLibre, f: Face, padding: Edges, flying: boolean) {
  const size = m.getContainer();
  const open = openBox(size.clientWidth, size.clientHeight, padding);
  const at = m.project([f.pin.lng, f.pin.lat]);
  const card = f.el.querySelector<HTMLElement>(".pin-card");
  if (!card) return;
  const half = card.offsetWidth / 2;
  const shift = flying || at.x < open.left || at.x > open.right ? 0
    : Math.max(0, open.left - (at.x - half)) - Math.max(0, at.x + half - open.right);
  f.el.style.setProperty("--shift", `${Math.round(shift)}px`);
  f.el.classList.toggle("under", !flying && at.y - PIN_TALL - card.offsetHeight < open.top - 12);
}

// How long a pin takes to leave (map.css .bye).
const BYE_MS = 200;

/** Takes a pin off the map, once it has shrunk away. */
function leave(marker: Marker) {
  marker.getElement().classList.add("bye");
  window.setTimeout(() => marker.remove(), calm() ? 0 : BYE_MS);
}

// A move inside a city is a second, like the panel's own transitions; down
// into one from the landing page's height is longer, and one between cities
// crosses a continent and gets longer still to do it.
const NEAR_MS = 1100;
const DEEP_MS = 1700;
const FAR_MS = 2400;
// How often the faces are chosen again while the map is dragged: often enough
// that it fills as it goes, seldom enough to cost nothing.
const MOVE_MS = 120;
// How many new ones are put up in one frame.
const AT_ONCE = 4;
// And by how much it has to have zoomed. The room between places changes
// with every frame of a zoom, and faces chosen for each would only flicker.
const ZOOM_STEP = 0.8;
// How long after the page was opened the first faces still wait for the map's
// names, which they keep clear of. Later than this the reader has had the
// list for a while and the map has been slow, so the faces come first, and
// those that turn out to stand on a name are chosen again when it is drawn.
const NAMES_BY = 2000;
/** How near a dot, in px, the pointer or a finger has to come to mean it. */
const REACH = { mouse: 10, touch: 18 };
/** The room a neighbourhood's name takes, from its middle, with half a pin
 *  added: about what it is long, up to where it is broken into two lines. */
const areaRoom = (name: string) => ({ x: PIN_HALF.x + Math.min(name.length, 14) * 4, y: PIN_HALF.y + 9 });
/** A face from its tip to its top, and how far over its place its middle is
 *  (map.css .pin). */
const PIN_TALL = 38;
const PIN_RISE = PIN_TALL - PIN_HALF.y;
/** The zoom from which faces with room for it say their names: a
 *  neighbourhood fills the window there, and the reader is choosing among
 *  what is in it. Further out, a name here and there would mean nothing. */
const NAMED_FROM = 13.4;

/** Whether the camera is already at `center` and `zoom`, so going there would
 *  be an animation of nothing. A zone's camera is where the reader left the
 *  map (App.tsx), and flying to it then would fight a gesture they had just
 *  begun. */
function already(m: MapLibre, center: [number, number], zoom: number): boolean {
  const here = m.getCenter();
  return Math.abs(here.lng - center[0]) < 1e-7 && Math.abs(here.lat - center[1]) < 1e-7 && Math.abs(m.getZoom() - zoom) < 1e-4;
}

/** The view a map is in, as its names are written down by (lib/mapNames.ts). */
function viewNow(m: MapLibre): string {
  const c = m.getCenter();
  const el = m.getContainer();
  return viewOf(c.lng, c.lat, m.getZoom(), el.clientWidth, el.clientHeight);
}

/** The room the names on a map take, as far as they are drawn. */
function drawnNames(m: MapLibre): Box[] {
  const out: Box[] = [];
  if (!m.getLayer(AREA_NAMES[0])) return out;
  for (const f of m.queryRenderedFeatures({ layers: AREA_NAMES })) {
    if (f.geometry.type !== "Point") continue;
    const { x, y } = m.project(f.geometry.coordinates as [number, number]);
    const room = areaRoom(String(f.properties.name ?? ""));
    out.push({ left: x - room.x, right: x + room.x, top: y - room.y, bottom: y + room.y });
  }
  return out;
}

/** Whether a view (MapTarget.id) is a visit away from a list, to a restaurant
 *  or the reader's own page, which ends where it began. */
const isVisit = (id: string) => id === "profile" || id.startsWith("place|");

const NO_DOTS: PlaceDots = placeDots([], 70);

export default function MapView({ controls, target, padding, pins, thin, extra, dots, hot, selected, live, theme, cover, onLook, onHot, onPick }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<MapLibre | null>(null);
  const faces = useRef(new Map<string, Face>());
  // The places whose dot is put away under their face.
  const masked = useRef(new Set<string>());
  const minor = useRef<Marker[]>([]);
  const moved = useRef<string | null>(null);
  // Where the reader had the map when they went to look at a restaurant.
  const before = useRef<{ id: string; center: [number, number]; zoom: number } | null>(null);
  // The handlers the markers call: always the latest, without rebuilding a marker.
  const handlers = useRef({ onHot, onPick });
  handlers.current = { onHot, onPick };
  const first = useRef({ target, padding, controls });
  const styled = useRef(theme);
  // What the map was last asked to show. The faces are chosen again as the
  // map moves, long after the render that asked.
  const asked = useRef({ pins, thin, extra, padding, hot, selected, live });
  asked.current = { pins, thin, extra, padding, hot, selected, live };
  // The app's own flight: under way, being started, and when it lands.
  const flight = useRef({ on: false, starting: false, lands: 0 });
  // The zoom the faces were last chosen at, whether they may be chosen yet,
  // whether they have been since the names of that zoom were drawn, and
  // whether the names of the opening view are written down.
  const laid = useRef({ zoom: NaN, ready: false, named: false, written: false });
  // The dots the map holds, and the pins they were made from.
  const sown = useRef<{ pins: MapPin[]; average: number; data: PlaceDots }>({ pins: [], average: 70, data: NO_DOTS });

  // Lights the open place and the one pointed at, brings the latter a face
  // if it has none, and puts away the dots that are under a face.
  const greet = useCallback(() => {
    const m = map.current;
    if (!m) return;
    const now = asked.current;
    const up = faces.current;
    for (const [key, f] of up) {
      if (!f.guest || (key === now.hot && now.live)) continue;
      up.delete(key);
      leave(f.marker);
    }
    if (now.live && now.hot !== null && !up.has(now.hot)) {
      const p = now.pins.find((x) => x.key === now.hot) ?? (now.extra?.key === now.hot ? now.extra : null);
      if (p) wear(m, up, handlers, p, true);
    }
    for (const [key, f] of up) {
      f.el.classList.toggle("on", key === now.selected);
      f.el.classList.toggle("hot", key === now.hot);
      if (now.live && (key === now.selected || key === now.hot)) hang(m, f, now.padding, flight.current.on);
    }
    if (!m.getSource(PLACES)) return;
    for (const key of masked.current) {
      if (up.has(key)) continue;
      masked.current.delete(key);
      m.setFeatureState({ source: PLACES, id: key }, { face: false });
    }
    for (const key of up.keys()) {
      if (masked.current.has(key)) continue;
      masked.current.add(key);
      m.setFeatureState({ source: PLACES, id: key }, { face: true });
    }
  }, []);

  // With a place open the rest stand back, so that it is found at a glance.
  const strength = useCallback(() => dotOpacity() * (asked.current.selected === null ? 1 : 0.45), []);

  // The next few of the faces still to be put up.
  const coming = useRef(0);

  // Chooses which places wear a face, by key: ones that stay are updated in
  // place, so a face under the pointer survives a new sort.
  const lay = useCallback(() => {
    const m = map.current;
    if (!m) return;
    const now = asked.current;
    const up = faces.current;
    const worn = (key: string) => up.get(key)?.guest === false;
    let show = now.pins;
    let named: Set<string> | null = null;
    // Until the names are drawn they are taken to be where they were when
    // this view was last opened, and then there is nothing to wait for.
    const stood = now.live && !laid.current.written ? namesOf(viewNow(m)) : null;
    if (stood) laid.current.ready = true;
    if (now.live && (flight.current.on || !laid.current.ready)) {
      // On the way somewhere the open place shows and the rest hold still:
      // the ones for where the camera lands are chosen when it has.
      show = now.pins.filter((p) => p.key === now.selected || worn(p.key));
    } else if (now.live) {
      const el = m.getContainer();
      const open = openBox(el.clientWidth, el.clientHeight, now.padding);
      const zoom = m.getZoom();
      const still = laid.current.named && Math.abs(zoom - laid.current.zoom) < 0.01;
      laid.current.zoom = zoom;
      laid.current.named = still;
      const taken: Box[] = corners(open, el.clientWidth > PHONE);
      const names = drawnNames(m);
      taken.push(...(names.length || !stood ? names : stood));
      const spots = now.pins.map((p) => {
        const { x, y } = m.project([p.lng, p.lat]);
        return { x, y: y - PIN_RISE };
      });
      const keep = now.selected === null ? -1 : now.pins.findIndex((p) => p.key === now.selected);
      const chosen = pinRoom(spots, open, now.thin ? pinBudget(open) : MOST_FACES, {
        keep, taken, held: keep < 0 ? undefined : nameBox(spots[keep], now.pins[keep].name),
        worn: (i) => still && worn(now.pins[i].key),
      });
      show = chosen.map((i) => now.pins[i]);
      named = new Set(zoom < NAMED_FROM ? [] : pinNames(chosen, spots, (i) => now.pins[i].name, open, taken).map((i) => now.pins[i].key));
    }
    const wanted = new Set(show.map((p) => p.key));
    for (const [key, f] of up) {
      if (f.guest || wanted.has(key)) continue;
      up.delete(key);
      leave(f.marker);
    }
    let order = 0;
    const put = (p: MapPin) => {
      if (wear(m, up, handlers, p, false, order)) order++;
      if (named) up.get(p.key)!.el.classList.toggle("named", named.has(p.key));
    };
    // The ones already up first, then the new ones best first and a few at a
    // time: a hundred drawn in one frame hold the map still for as long as
    // it takes, just as a zoom comes to rest. A newer choice calls off what
    // is left of this one.
    cancelAnimationFrame(coming.current);
    const fresh = show.filter((p) => !up.has(p.key));
    show.forEach((p) => up.has(p.key) && put(p));
    const some = () => {
      fresh.splice(0, AT_ONCE).forEach(put);
      greet();
      if (fresh.length) coming.current = requestAnimationFrame(some);
    };
    some();
  }, [greet]);

  // Hands the map its dots. A list that shares little with the last fades in
  // over it; one that mostly holds the same places changes under them.
  const fading = useRef(0);
  const sow = useCallback(() => {
    const m = map.current;
    const source = m?.getSource<GeoJSONSource>(PLACES);
    if (!m || !source) return;
    const now = asked.current.live ? asked.current.pins : [];
    // The average the scores' colours are read against, off the page, where
    // the faces' own colours come from (App.tsx --avg-overall).
    const average = parseFloat(getComputedStyle(m.getContainer()).getPropertyValue("--avg-overall")) || 70;
    const was = sown.current;
    const same = average === was.average && now.length === was.pins.length
      && now.every((p, i) => p.key === was.pins[i].key && p.pct === was.pins[i].pct && p.level === was.pins[i].level && p.lng === was.pins[i].lng && p.lat === was.pins[i].lat);
    if (same) return;
    const held = new Set(was.pins.map((p) => p.key));
    const shared = now.reduce((n, p) => n + (held.has(p.key) ? 1 : 0), 0);
    sown.current = { pins: now, average, data: placeDots(now, average) };
    window.clearTimeout(fading.current);
    const show = () => {
      map.current?.getSource<GeoJSONSource>(PLACES)?.setData(sown.current.data);
      fade(m, strength());
    };
    if (calm() || shared > now.length / 2) return show();
    fade(m, 0);
    fading.current = window.setTimeout(show, BYE_MS);
  }, [strength]);

  // The latest cover and onLook, read when a look is reported rather than
  // when the listeners were added; whose moves are whose (lib/zone.ts); and
  // the look waiting to be reported after the view changed under a still
  // camera.
  const looking = useRef({ cover, onLook });
  looking.current = { cover, onLook };
  const watching = useRef<ReturnType<typeof moveWatch> | null>(null);
  const reframing = useRef<() => void>(() => {});

  useEffect(() => {
    if (!box.current) return;
    const t = first.current.target;
    const m = new MapLibre({
      container: box.current,
      style: mapStyle(NO_DOTS),
      center: t.center ?? [-96, 39],
      zoom: t.zoom ?? 3.4,
      minZoom: 2.5,
      maxZoom: 18,
      // The credit is drawn by the app (MapCredit), where no panel covers it.
      attributionControl: false,
      // From the landing page down into a city is six levels, one more than
      // are kept by default, and the way back out would cross bare ground.
      maxTileCacheZoomLevels: 9,
      // North stays up and the map stays flat: the pins are read against the
      // list, and a tilted or turned map makes that harder for nothing.
      dragRotate: false,
      pitchWithRotate: false,
      touchPitch: false,
      transformRequest: (url) => fontRequest(url),
    });
    m.touchZoomRotate.disableRotation();
    m.keyboard.disableRotation();
    map.current = m;
    const hand = first.current.controls;
    // A second press before the first has finished adds to where that one was
    // going. The event goes along so that the move counts as the reader's
    // (lib/zone.ts moveWatch).
    let going: number | null = null;
    if (hand) {
      hand.current = {
        zoomBy: (by, e) => {
          going = Math.max(m.getMinZoom(), Math.min(m.getMaxZoom(), (going ?? m.getZoom()) + by));
          const to = going;
          m.easeTo({ zoom: to, duration: 320 }, { originalEvent: e });
          going = m.isMoving() ? to : null;
        },
      };
    }

    // Where the map is. Only the area no panel covers is reported: north
    // stays up, so its top left and bottom right corners are the box.
    const report = (reader: boolean) => {
      const { cover, onLook } = looking.current;
      if (!onLook) return;
      const el = m.getContainer();
      const r = visibleRect(el.clientWidth, el.clientHeight, cover);
      const nw = r && m.unproject([r.x0, r.y0]);
      const se = r && m.unproject([r.x1, r.y1]);
      const c = m.getCenter();
      onLook({
        zoom: m.getZoom(), center: [c.lng, c.lat], reader,
        box: nw && se ? { west: nw.lng, south: se.lat, east: se.lng, north: nw.lat } : null,
      });
    };
    const watch = moveWatch(() => report(true));
    watching.current = watch;
    const person = (e: { originalEvent?: unknown }) => e.originalEvent != null;
    // One set of move handlers for both jobs. Whose move it is goes to the
    // watch first. Then the faces, chosen for the view, are chosen again as
    // it changes: a few times a second while the map is dragged, and when it
    // stops. Choosing them only puts markers up and takes them down; it never
    // calls the camera, so it can neither count as a gesture nor end one.
    let last = 0;
    m.on("movestart", (e) => watch.start(person(e)));
    m.on("move", (e) => {
      watch.move(person(e));
      if (flight.current.on || performance.now() - last < MOVE_MS) return;
      const zoomed = Math.abs(m.getZoom() - laid.current.zoom);
      if (zoomed > 0.01 && zoomed < ZOOM_STEP) return;
      last = performance.now();
      lay();
    });
    m.on("moveend", (e) => {
      watch.end(person(e));
      // A flight taking over from another ends that one first.
      if (flight.current.starting) return;
      going = null;
      flight.current.on = false;
      lay();
    });
    // The names the faces keep clear of are drawn once the tiles have come.
    const settle = () => {
      laid.current.ready = true;
      if (asked.current.live && !m.isMoving()) lay();
    };
    // As soon as they are: "idle" also waits for them to have faded in.
    const drawn = () => {
      if (!m.getLayer(AREA_NAMES[0]) || !m.areTilesLoaded() || !m.queryRenderedFeatures({ layers: AREA_NAMES }).length) return;
      m.off("render", drawn);
      settle();
    };
    m.on("render", drawn);
    m.on("idle", () => {
      // Those of the view the page opened on, for the next visit.
      if (!laid.current.written && asked.current.live && !m.isMoving()) {
        keepNames(viewNow(m), drawnNames(m));
        laid.current.written = true;
      }
      settle();
      laid.current.named = true;
      mapIsDrawn();
    });
    const waiting = window.setTimeout(settle, Math.max(0, NAMES_BY - performance.now()));
    // The dots are part of the style, so they can only be handed over once
    // it has loaded, and a style loaded afresh has none put away.
    m.on("style.load", () => {
      masked.current.clear();
      sow();
      greet();
    });

    // The dots answer to the pointer as the faces do, though the map draws
    // them: the nearest one within reach is meant.
    let pointed: string | null = null;
    const nearest = (at: { x: number; y: number }, reach: number): string | null => {
      if (!asked.current.live || !m.getLayer(PLACES)) return null;
      const area: [PointLike, PointLike] = [[at.x - reach, at.y - reach], [at.x + reach, at.y + reach]];
      let best: string | null = null;
      let least = reach + 1;
      for (const f of m.queryRenderedFeatures(area, { layers: [PLACES, QUIET] })) {
        if (f.geometry.type !== "Point") continue;
        const p = m.project(f.geometry.coordinates as [number, number]);
        const away = Math.hypot(p.x - at.x, p.y - at.y);
        if (away < least) {
          least = away;
          best = String(f.properties.k);
        }
      }
      return best;
    };
    const point = (key: string | null) => {
      if (key === pointed) return;
      pointed = key;
      m.getCanvas().style.cursor = key ? "pointer" : "";
      handlers.current.onHot(key);
    };
    const onPin = (e: MapMouseEvent) => e.originalEvent.target instanceof Element && e.originalEvent.target.closest(".pin") !== null;
    m.on("mousemove", (e) => {
      if (m.isMoving()) return;
      if (!onPin(e)) point(nearest(e.point, REACH.mouse));
      // The face speaks for itself from here.
      else if (pointed) {
        pointed = null;
        m.getCanvas().style.cursor = "";
      }
    });
    m.on("mouseout", () => point(null));
    m.on("click", (e) => {
      const key = nearest(e.point, window.matchMedia("(pointer: coarse)").matches ? REACH.touch : REACH.mouse);
      if (key) handlers.current.onPick(key);
    });

    // What can be seen changes under a still camera when the window is
    // resized or the panels cover more or less of the map: reported once it
    // has stopped changing, so an area in force follows what is visible.
    let frameTimer: ReturnType<typeof setTimeout> | undefined;
    reframing.current = () => {
      clearTimeout(frameTimer);
      frameTimer = setTimeout(() => report(false), ZONE_SETTLE_MS);
    };
    m.on("resize", () => reframing.current());
    // The reader's hand on the map itself, for the moves MapLibre does not
    // credit to them (lib/zone.ts moveWatch). A press on a face, or on one of
    // an open place's small pins, is left out: it opens a restaurant, or does
    // nothing, and a flight that follows is the app's. The wheel over a pin
    // still zooms the map, so it counts wherever it is.
    const surface = m.getCanvasContainer();
    const touch = (e: Event) => {
      if (e.type === "wheel" || !(e.target instanceof Element && e.target.closest(".pin, .pin-minor"))) watch.input();
    };
    const kinds = ["wheel", "pointerdown", "touchstart"] as const;
    kinds.forEach((k) => surface.addEventListener(k, touch, { passive: true, capture: true }));

    const up = faces.current;
    const away = masked.current;
    return () => {
      clearTimeout(waiting);
      clearTimeout(fading.current);
      cancelAnimationFrame(coming.current);
      kinds.forEach((k) => surface.removeEventListener(k, touch, { capture: true }));
      clearTimeout(frameTimer);
      reframing.current = () => {};
      watching.current = null;
      watch.stop();
      if (hand) hand.current = null;
      m.remove();
      map.current = null;
      up.clear();
      away.clear();
      minor.current = [];
      moved.current = null;
      laid.current = { zoom: NaN, ready: false, named: false, written: false };
      sown.current = { pins: [], average: 70, data: NO_DOTS };
    };
  }, [lay, sow, greet]);

  // A new theme repaints the map where it is. setStyle diffs the two styles
  // and changes only the colours, so the camera stays put; the dots are handed
  // over as they are, and the faces are page elements laid over the map, not
  // part of its style, so they all stay too.
  // The new palette is already on <html>: useTheme applies it in a layout
  // effect, which runs before this one.
  useEffect(() => {
    const m = map.current;
    if (!m || styled.current === theme) return;
    styled.current = theme;
    m.setStyle(mapStyle(sown.current.data));
    if (m.getLayer(PLACES)) fade(m, strength());
  }, [theme, strength]);

  useEffect(() => {
    const m = map.current;
    if (m?.getLayer(PLACES)) fade(m, strength());
  }, [selected, strength]);

  // Move when the view named by target.id changes. The first view is set
  // without an animation: there is nowhere to arrive from.
  useEffect(() => {
    const m = map.current;
    if (!m || moved.current === target.id) return;
    const from = moved.current;
    const start = from === null;
    moved.current = target.id;
    // A look at a restaurant ends where the reader had the map when they went,
    // not where the list was framed before they moved it.
    const back = before.current?.id === target.id ? before.current : null;
    if (!isVisit(target.id)) before.current = null;
    else if (from !== null && !isVisit(from)) {
      const c = m.getCenter();
      before.current = m.isMoving() ? null : { id: from, center: [c.lng, c.lat], zoom: m.getZoom() };
    }
    if (target.still) return;
    const center = back?.center ?? target.center;
    let to: { center?: [number, number]; zoom?: number } = { center, zoom: back?.zoom ?? target.zoom };
    // Already there (a zone's camera is where the reader left the map): not
    // even a jump, since any camera call ends a gesture under way.
    if ((back || !target.bounds) && center && !start && already(m, center, to.zoom ?? m.getZoom())) return;
    // Whatever follows is the app's move, not the reader's (lib/zone.ts).
    watching.current?.app();
    if (target.bounds && !back) {
      // fitBounds takes the padding off the map's size, but a map that already
      // carries padding (set when it last moved) has had it taken off once
      // already: the free area shrank twice and the pins were framed in a
      // sliver of it. So the zoom is worked out on an unpadded map, and the
      // padding is then set with the move, as everywhere else.
      const was = m.getPadding();
      m.setPadding({ top: 0, right: 0, bottom: 0, left: 0 });
      const cam = m.cameraForBounds(target.bounds, { padding, maxZoom: target.maxZoom ?? 14 });
      m.setPadding(was);
      const [[w, s], [e, n]] = target.bounds;
      if (cam?.zoom != null) to = { center: [(w + e) / 2, (s + n) / 2], zoom: cam.zoom };
    }
    if (start) {
      m.jumpTo({ ...to, padding });
      return;
    }
    // Nowhere to go (a place with no coordinates) still makes room for the panel.
    const here = m.getCenter();
    const zoom = to.zoom ?? m.getZoom();
    const across = to.center ? Math.abs(here.lng - to.center[0]) + Math.abs(here.lat - to.center[1]) > 1.5 : false;
    const deep = Math.abs(zoom - m.getZoom()) > 3;
    // Told where to land while still on the way (a city's list arriving after
    // its reader set off for it), the flight bends there in the time it had
    // left, already at speed, rather than stopping to set off again.
    const f = flight.current;
    const left = f.on ? f.lands - performance.now() : 0;
    const ms = Math.max(left, left > 0 ? NEAR_MS : across ? FAR_MS : deep ? DEEP_MS : NEAR_MS);
    f.starting = true;
    if (across) m.flyTo({ center: to.center, zoom, padding, duration: ms, curve: 1.3 });
    else m.easeTo({ ...to, zoom, padding, duration: ms, easing: left > 0 ? landing : gliding });
    f.starting = false;
    // With reduced motion the map is there already.
    f.on = m.isMoving();
    f.lands = performance.now() + ms;
  }, [target, padding]);

  // The panels covering more or less of the map (the phone's sheet folding,
  // a resize) changes what can be seen without moving the camera.
  useEffect(() => reframing.current(), [cover]);

  // The open place always wears a face and the padding is where the panels
  // are, so either changing is a new choice of faces, like new pins.
  useEffect(() => {
    sow();
    lay();
  }, [lay, sow, pins, thin, selected, padding, live]);

  useEffect(greet, [greet, extra, hot]);

  useEffect(() => {
    const m = map.current;
    if (!m) return;
    minor.current.forEach(leave);
    minor.current = dots.map((p, i) => {
      const el = document.createElement("span");
      el.className = "pin-minor";
      el.setAttribute("aria-hidden", "true");
      el.innerHTML = `<span class="pin-in" style="--i:${Math.min(i, 14)}"></span>`;
      return new Marker({ element: el }).setLngLat([p.lng, p.lat]).addTo(m);
    });
  }, [dots]);

  return <div ref={box} className={live ? "map live" : "map"} data-picked={(live && selected !== null) || undefined} aria-label="Map" />;
}

/** Turns every dot up or down together. */
function fade(m: MapLibre, to: number) {
  for (const layer of [PLACES, QUIET]) {
    m.setPaintProperty(layer, "circle-opacity", to);
    m.setPaintProperty(layer, "circle-stroke-opacity", to);
  }
}

/** Setting off gently and landing gently, and landing alone. */
const gliding = (t: number) => (t < 0.5 ? 4 * t ** 3 : 1 - (2 - 2 * t) ** 3 / 2);
const landing = (t: number) => 1 - (1 - t) ** 3;
