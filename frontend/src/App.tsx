// First, so that these stand before everything else's.
import "./styles/parts";
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { flushSync } from "react-dom";
import { api } from "./api/client";
import type { PinRow, CollectionPlace, LedgerItem, MyPlace, SearchItem } from "./api/types";
import type { MatchView } from "./components/place/Comments";
import { BRAND_NAME } from "./brand";
import { ListPane } from "./components/city/ListPane";
import { OwnPane } from "./components/city/OwnPane";
import type { Scope } from "./components/Search";
import { SearchBar } from "./components/search/SearchBar";
import { SearchPane } from "./components/search/SearchPane";
import { Grab } from "./components/shell/Grab";
import { MapWindow } from "./components/shell/MapWindow";
import { Fold } from "./components/shell/Fold";
import { CityMenu, PhoneBars, Sidebar } from "./components/shell/Sidebar";
import { Plate } from "./components/ui/Plate";
import { RatePop } from "./components/ui/RatePop";
import { Tips } from "./components/ui/Tip";
import { Toaster } from "./components/ui/Toast";
import { useAhead, usePlaceAhead } from "./hooks/useAhead";
import { sessionStore, useAsk, useAskEnabled } from "./hooks/useAsk";
import { useCities } from "./hooks/useCities";
import { useFacets, useHoods } from "./hooks/useFacets";
import { useFetch } from "./hooks/useFetch";
import { useLinger } from "./hooks/useLinger";
import { useLoadingScreen } from "./hooks/useLoadingScreen";
import { useNames } from "./hooks/useNames";
import { useNearby } from "./hooks/useNearby";
import { useRanking } from "./hooks/useRanking";
import { useRestaurant } from "./hooks/useRestaurant";
import { useRoute } from "./hooks/useRoute";
import { useSearch } from "./hooks/useSearch";
import { useTheme } from "./hooks/useTheme";
import { useSheet } from "./hooks/useSheet";
import { useViewport } from "./hooks/useViewport";
import { pastQuestions } from "./lib/ask";
import { cityView, pinBounds } from "./lib/cities";
import { cuisineKind, cuisineLabel } from "./lib/cuisine";
import { plural } from "./lib/format";
import { FOOT, TOPBAR, cityLayout, mapFrame, mapPadding, sheetStops, type Edges, type Rest } from "./lib/layout";
import { hiddenKeys, isOwnList, levelLabel, type MineView } from "./lib/mine";
import { PIN_LIMIT } from "./lib/paging";
import { outOfTen } from "./lib/rating";
import { commentTotal } from "./lib/results";
import { arriving, enters, onRanking, returning } from "./lib/settings";
import { shareOf, sortOf } from "./lib/sorts";
import { adopt, boxParam, listCamera, reframe, zoneFor, type DefaultView, type Holding, type MapLook, type Zone } from "./lib/zone";
import { calm } from "./lib/motion";
import { later } from "./lib/later";
import type { MapControls, MapPin, MapTarget } from "./map/MapView";
import { setCurrentCity } from "./state/city";
import { useCollection } from "./state/collections";
import { readAgain, useMine } from "./state/mine";
import { formatRoute, type Route } from "./state/route";
import { useSettings } from "./state/settings";
import "./components/city/City.css";
import "./components/shell/Shell.css";

const PLACE_ZOOM = 15.2;
/** The closest the list's pins are ever framed. */
const LIST_MAX_ZOOM = 13.5;
/** And a collection's, which is often a few doors of one neighborhood. */
const COLLECTION_MAX_ZOOM = 15.5;
const NOT_HOLDING: Holding = { leaving: null, held: null };
/** How long a panel takes to leave (--slow, styles/tokens.css). */
const LEAVE_MS = 460;

const NO_HITS: SearchItem[] = [];
// What the first screen can be drawn without, in files of their own, so that
// the list waits for none of it. The map is the most of it by far: a megabyte
// (index.html asks for that ahead). Their styles stay with the page's own
// (styles/parts.ts), whose order decides between them.
const MapView = later(() => import("./map/MapView").then((m) => m.default));
const PlacePanel = later(() => import("./components/place/PlacePanel").then((m) => m.PlacePanel));
const AskPane = later(() => import("./components/ask/AskPane").then((m) => m.AskPane));
const Profile = later(() => import("./components/profile/Profile").then((m) => m.Profile));
const Gallery = later(() => import("./components/collections/Gallery").then((m) => m.Gallery));
const One = later(() => import("./components/collections/One").then((m) => m.One));
const Snow = later(() => import("./components/snow/Snow").then((m) => m.default), { quiet: true });

/** Fetches the parts `route` opens on, without waiting for the first draw to
 *  find out that it needs them (main.tsx). */
export function readParts(route: Route): void {
  void MapView.read();
  if (route.screen === "profile") void Profile.read();
  if (route.place) void PlacePanel.read();
  if (route.page === "ask") void AskPane.read();
  if (route.page === "collections") void (route.collection ? One : Gallery).read();
}
/** And the others, before anyone opens them (hooks/useAhead.ts). */
const readRest = () => [PlacePanel, AskPane, Profile, Gallery, One].forEach((part) => void part.read());
const NO_PINS: MapPin[] = [];
/** What a pin says a place is: its food's picture, and the word for it. */
const facts = (cuisine: string | null | undefined) => ({ icon: cuisineKind(cuisine), cuisine: cuisine ? cuisineLabel(cuisine) : null });
/** And, for one whose row has been read, where it is and what it costs. */
const rowFacts = (i: LedgerItem) => ({ ...facts(i.cuisine), area: i.neighborhood ?? i.borough, price: i.price_tier });
const NO_DOTS: { lat: number; lng: number }[] = [];
const NO_PLACES: MyPlace[] = [];
const NO_COLLECTED: CollectionPlace[] = [];
const PROFILE_TITLES = { account: "Account", visited: "Visited", wishlist: "Wishlist", preferences: "Preferences", settings: "Settings", about: "About" } as const;

/** What a move changes when it leads to another list than the one on screen. */
const LISTS = ["screen", "city", "q", "page", "ask", "collection", "mine"] as const;
/** A sheet that was down comes up, and one that is up stays where it is. */
const raised = (rest: Rest): Rest => (rest === "peek" ? "half" : rest);

/**
 * One map for the whole app, fixed behind everything, and a frame over it that
 * it shows through: the side bar, a list, the restaurant beside it, and the
 * map's window. The bare address opens the reader's home city (lib/settings.ts
 * opened): there is no landing page for now. The one there was is kept,
 * unused, in components/home, hooks/useWall.ts and hooks/usePrefetch.ts. Moving between them, and onto a restaurant, moves the map's camera
 * rather than swapping one map for another.
 */
export default function App() {
  const { route, go: move } = useRoute();
  // Set while rendering, before any child asks the API for anything: every
  // request made below is this city's (state/city.ts).
  setCurrentCity(route.city);
  const inCity = route.screen === "city";
  const onProfile = route.screen === "profile";
  const view = useViewport();
  // Night or day, for the page and the map together.
  const { theme, choice: themeChoice, flip: flipTheme, choose: chooseTheme } = useTheme();
  // How this reader has asked the site to open (the profile's settings page).
  const settings = useSettings();

  const cities = useCities();
  // A city draws its own loading states, so the loading screen lifts at once.
  useLoadingScreen("other", { wall: true, cities: true, pins: true });

  const facets = useFacets(inCity ? route.city : null);
  const hoods = useHoods(inCity ? route.city : null);
  // ---- The reader's own places (state/mine.ts). They belong to someone
  // signed in: anyone else finds the way to sign in where a list would be,
  // and has no visits for the ranking to leave out. One of
  // their two lists takes the ranking's place in the panel, as a search's
  // answer does, and the map pins it whole. ----
  const mine = useMine(inCity ? route.city : null);
  const mineView: MineView = mine.me?.email || isOwnList(route.mine) ? route.mine : "";
  // Every move goes through here, so that arriving in a city, from wherever,
  // opens it the way the reader's settings say (lib/settings.ts arrival).
  const routeNow = useRef(route);
  routeNow.current = route;
  const signedIn = Boolean(mine.me?.email);
  // Whether visited places were left out of this city's ranking when it was
  // last on screen, which a visit to one of the reader's own lists forgets.
  const hiding = useRef({ city: "", on: false });
  if (!inCity || hiding.current.city !== route.city) hiding.current = { city: inCity ? route.city : "", on: false };
  if (route.mine === "hide") hiding.current.on = inCity;
  else if (onRanking(route)) hiding.current.on = false;
  // How far up a phone's sheet is (hooks/useSheet.ts).
  const [rest, setRest] = useState<Rest>("half");
  const peek = rest === "peek";
  const go = useCallback((patch: Partial<Route>) => {
    const from = routeNow.current;
    // Going to a list is asking to see it.
    if (LISTS.some((k) => k in patch)) setRest(raised);
    move(enters(from, patch) ? arriving(patch, settings, signedIn) : returning(from, patch, hiding.current.on));
  }, [move, settings, signedIn]);
  const ownList = inCity && !route.q && !route.page && isOwnList(mineView);
  const myPlaces = mine.city === route.city ? mine.places : NO_PLACES;
  const own = useMemo(() => (ownList ? myPlaces.filter((p) => p.status === mineView) : NO_PLACES), [ownList, myPlaces, mineView]);
  const hidden = useMemo(() => hiddenKeys(mineView, myPlaces), [mineView, myPlaces]);
  const listing = inCity && !route.q && !route.page && !ownList;
  // The reader's collections are a page of their own, with no map. One of
  // them stands where the ranking would, and the map pins it whole.
  const gallery = inCity && route.page === "collections" && !route.collection;
  // Nothing on it yet but the word that it is coming.
  const analytics = inCity && route.page === "analytics";
  const mapless = gallery || analytics;
  const opened = useCollection(inCity ? route.collection : "");
  const collected = opened.c?.places ?? NO_COLLECTED;
  // Its restaurants are one city's: a link that names another, or a first
  // restaurant added from another, moves the page there.
  const itsCity = opened.c?.subreddit;
  useEffect(() => {
    if (itsCity && itsCity !== routeNow.current.city) go({ city: itsCity, collection: routeNow.current.collection, place: routeNow.current.place });
  }, [itsCity, go]);
  // ---- The area of the map the list is kept to, once the reader has moved
  // the map and asked for it (lib/zone.ts). `offered` is where they have
  // moved to, until they do. Both belong to one visit of one city's list:
  // leaving the city, or a search or another page, which lists its own
  // answer, gives the whole city back. A restaurant opened from inside an
  // area keeps it, so closing the restaurant goes back to the same rows and
  // the same part of the map. ----
  // How many times the reader has asked for the whole list to be framed again.
  const [again, setAgain] = useState(0);
  const [zoneState, setZone] = useState<Zone | null>(null);
  const zone = listing && zoneState?.city === route.city ? zoneState : null;
  const [offered, setOffered] = useState<Zone | null>(null);
  useEffect(() => {
    setZone(null);
    setOffered(null);
  }, [listing, route.city]);
  // On giving an area up the camera stays where the reader put it, rather
  // than being pulled back to frame the whole city (lib/zone.ts adopt).
  const holding = useRef<Holding>(NOT_HOLDING);
  useEffect(() => {
    holding.current = NOT_HOLDING;
  }, [listing, route.city]);
  // A search lists its own answer in the panel (SearchPane), so the
  // ranking is not asked for under it and the map carries no pins of a list
  // that is not on screen: it pins the answer's places instead, all of them,
  // whatever area the list was kept to before (a search ends the zone).
  const ranking = useRanking(route, listing, zone ? boxParam(zone.box) : "");
  // The places round where the reader has moved the map to, for the map alone.
  const nearby = useNearby(route, ranking.list, listing && !zone ? offered?.box ?? null : null);
  const searching = inCity && route.q !== "";
  const search = useSearch(route.city, searching ? route.q : null);
  const hits = (searching && search.data?.items) || NO_HITS;
  // An answer takes the list's place the same way, and the map pins the places
  // the latest one names. The conversation is held here, not
  // in the pane, which is taken down when the reader goes to look at the list
  // and should still be there when they come back (hooks/useAsk.ts). Ask shows
  // anywhere only once the server says it is switched on.
  const askOn = useAskEnabled();
  const asking = inCity && route.page === "ask";
  const ask = useAsk(route.city, asking && route.ask ? route.ask : null, route.dev);
  const startAsk = ask.ask;
  const askFrom = useCallback((city: string, question: string) => {
    // The request first, so the conversation is already this question's
    // when the route arrives at it and nothing restores over it.
    startAsk(city, question);
    go({ city, ask: question });
  }, [startAsk, go]);
  const answered = useMemo(() => {
    for (let i = ask.turns.length - 1; i >= 0; i--) {
      const t = ask.turns[i];
      if (t.state === "done") return t.reply;
    }
    return null;
  }, [ask.turns]);
  const askHits = useMemo(
    () => Object.values(answered?.places ?? {}).flatMap((p) => {
      const at = Array.isArray(p.location) ? p.location : null;
      return at && Number.isFinite(at[0]) && Number.isFinite(at[1])
        ? [{ entity_key: p.entity_key, name: p.name, cuisine: p.cuisine, location: { lat: at[0], lng: at[1] } }]
        : [];
    }),
    [answered],
  );
  const [hot, setHot] = useState<string | null>(null);
  useAhead(route.city, !listing || ranking.current || ranking.error !== null, readRest);
  usePlaceAhead(route.city, inCity ? hot : null);

  // ---- The open restaurant, as a list row: the list's own when it is on
  // the list, otherwise fetched alone (a searched place, a shared link). ----
  const key = inCity ? route.place : null;
  // Where each place is in the list, worked out once per list: it is asked
  // on every render, and a list read to its end is thousands of rows.
  const places = useMemo(() => new Map(ranking.items.map((i, n) => [i.entity_key, n])), [ranking.items]);
  const rowOf = (k: string | null | undefined) => (k != null ? ranking.items[places.get(k) ?? -1] ?? null : null);
  // The panel shows it a moment longer than it is open, while it slides away.
  // Not into another city, though, which would be asked for this one's.
  const shownIn = `${route.city}|`;
  const lingering = useLinger(key && shownIn + key, LEAVE_MS);
  const shownKey = lingering?.startsWith(shownIn) ? lingering.slice(shownIn.length) : null;
  const listed = rowOf(shownKey);
  const [tries, setTries] = useState(0);
  const lone = useFetch<LedgerItem>(
    shownKey && !listed ? `${route.city}|${shownKey}|${ranking.window}|${tries}` : null,
    (_, show) => api.ledgerEntity(shownKey as string, ranking.window, "", show),
  );
  const loneItem = lone.current && lone.data?.entity_key === shownKey ? lone.data : null;
  // Kept while the same place is open, so a list reloading under it does not blank the panel.
  const kept = useRef<{ city: string; item: LedgerItem } | null>(null);
  const found = listed ?? loneItem;
  if (found) kept.current = { city: route.city, item: found };
  else if (kept.current?.item.entity_key !== shownKey || kept.current.city !== route.city) kept.current = null;
  const shownItem = shownKey ? kept.current?.item ?? null : null;
  const item = key ? shownItem : null;
  const detail = useRestaurant(shownKey);
  // The open restaurant as the search found it. Its count in the search's
  // list still opens the comments it counts, from the restaurant instead of
  // from under its row. The board's own count needs no way of its own: the
  // restaurant's comments are everyone who brought it up.
  const match: MatchView | null = useMemo(() => {
    const answer = search.data;
    const hit = key && answer?.ranked_by === "matching_people" ? hits.find((i) => i.entity_key === key) : null;
    if (!answer || !hit || commentTotal(hit) === 0) return null;
    return { query: route.q, answer: `${route.city}|${route.q}|${answer.mode}`, item: hit, matched: answer.matched ?? null };
  }, [search.data, hits, key, route.city, route.q]);

  // ---- The frame (lib/layout.ts): the panels' widths, and what of the
  // window the map shows through. ----
  // The list put away by its handle, until the reader goes anywhere that is read in it.
  const [shut, setShut] = useState(false);
  const reading = [route.city, route.page, route.q, route.ask, route.collection, isOwnList(mineView) ? mineView : ""].join("|");
  useEffect(() => setShut(false), [reading]);
  const layout = useMemo(() => cityLayout(view.width, shut), [view.width, shut]);
  // An answer, and the search bar's rows over a phone's keys, want its whole height.
  const [finding, setFinding] = useState(false);
  const tall = view.phone && (asking || finding);
  const full = onProfile || mapless;
  const stops = useMemo(() => sheetStops(view.height), [view.height]);
  const sheet = tall ? view.height - TOPBAR - FOOT : stops[rest];
  const col = useRef<HTMLElement>(null);
  useSheet(col, view.phone && !tall && !full, rest, stops, setRest);
  // The search bar folds away with the rest of what stands over a phone's
  // ranking (city/ListPane.tsx), but it is all there is of a sheet that is down.
  const bare = view.phone && listing && !finding && !peek && settings.bare;
  const frameOf = useCallback((open: boolean): Edges => mapFrame(view.width, view.height, peek, open, shut), [view.width, view.height, peek, shut]);

  const scope: Scope = useMemo(() => {
    const c = cities.data?.find((x) => x.subreddit === route.city);
    return { subreddit: route.city, name: c?.name ?? `r/${route.city}`, short: c?.short ?? route.city };
  }, [cities.data, route.city]);

  // ---- What the map shows ----
  // The map is handed the places of the whole list, as far down as the API
  // gives them, and draws the ones its view has room for: more of them the
  // further in the reader goes (lib/pins.ts). So a row can be on the list
  // and have no pin just now. The row the pointer rests on is drawn while
  // it does, so every row can still be found on the map. It is handed to
  // the map apart from the rest, so that moving the pointer down the rows
  // puts up one pin and leaves the others alone.
  const names = useNames(route.city, inCity && (searching || asking));
  const pointedRow = rowOf(hot);
  // What the pins score: whatever the list beside them ranks by, so that a pin
  // and its row never say two numbers. Everywhere else, the place as a whole.
  const scored = listing ? sortOf(route.sort).of : "overall";
  const pointedPin: MapPin | null = useMemo(
    () => (inCity && pointedRow?.location
      ? { key: pointedRow.entity_key, rank: null, name: pointedRow.name, lat: pointedRow.location.lat, lng: pointedRow.location.lng, label: pointedRow.name, pct: shareOf(pointedRow, scored), ...rowFacts(pointedRow) }
      : null),
    [inCity, pointedRow, scored],
  );
  const pins: MapPin[] = useMemo(() => {
    if (!inCity || mapless) return NO_PINS;
    // A row's own words, for a pin whose row has been read.
    const said = (i: LedgerItem, rank: number) => {
      const p = shareOf(i, scored);
      return `${rank}. ${i.name}${p == null ? "" : `, ${outOfTen(p)} out of 10`}`;
    };
    // Neither a search nor an answer says how its places score; the names do.
    const scoreOf = (k: string) => names?.get(k)?.pct ?? null;
    // The places past the list's own, round where the reader is looking. They
    // come after it, so its best placed have the pins first, and say no
    // number: theirs count within their area and not down the list.
    const further = (pool: PinRow[]): MapPin[] => {
      if (!nearby.length) return NO_PINS;
      const held = new Set(pool.map((r) => r[1]));
      return nearby.flatMap(([, k, name, lat, lng, percent, cuisine]) =>
        (held.has(k) ? [] : [{ key: k, rank: null, name, lat, lng, label: name, pct: percent ?? null, ...facts(cuisine) }]));
    };
    // A search's answer is short enough to pin whole, in its own order.
    const out: MapPin[] = asking
      // An answer's places, unnumbered: it ranks nothing.
      ? askHits.map((p) => ({ key: p.entity_key, rank: null, name: p.name, lat: p.location.lat, lng: p.location.lng, label: p.name, pct: scoreOf(p.entity_key), ...facts(p.cuisine) }))
      : ownList || route.collection
      ? (ownList ? own : collected).flatMap((p, n) => (p.location && p.on_board
        ? [{ key: p.entity_key, rank: n + 1, name: p.name, lat: p.location.lat, lng: p.location.lng, label: `${n + 1}. ${p.name}`, pct: p.pct, ...facts(p.cuisine) }]
        : []))
      : searching
      ? hits.flatMap((i, n) => (i.location
        ? [{ key: i.entity_key, rank: n + 1, name: i.name, lat: i.location.lat, lng: i.location.lng, label: `${n + 1}. ${i.name}, ${plural(i.people, "person", "people")}`, pct: scoreOf(i.entity_key), ...facts(i.cuisine) }]
        : []))
      : ranking.pool
        ? ranking.pool.map(([rank, k, name, lat, lng, percent, cuisine]): MapPin => {
          const shown = percent ?? null;
          // A pool held over from the last list (or ahead of its rows) keeps
          // the map full but says no number: its positions are another list's.
          const row = ranking.items[places.get(k) ?? -1];
          const about = row ? rowFacts(row) : facts(cuisine);
          if (!ranking.poolNumbered) return { key: k, rank, name, lat, lng, label: name, pct: shown, ...about };
          return { key: k, rank, name, lat, lng, label: row ? said(row, rank) : `${rank}. ${name}`, pct: shown, ...about };
        }).concat(further(ranking.pool))
        // The places did not come (or have not yet): the rows read so far.
        : ranking.items.slice(0, PIN_LIMIT).flatMap((i, n) => (i.location
          ? [{ key: i.entity_key, rank: n + 1, name: i.name, lat: i.location.lat, lng: i.location.lng, label: said(i, n + 1), pct: shareOf(i, scored), ...rowFacts(i) }]
          : []));
    // Where the reader has been, when they asked the list to leave it out,
    // leaves the map with its row. Only the ranking leaves any out.
    const shown = listing && hidden.size ? out.filter((p) => !hidden.has(p.key)) : out;
    // A place opened from search, or from further down than the map is
    // given, has no pin of its own, but is still somewhere.
    if (item?.location && !shown.some((p) => p.key === item.entity_key)) {
      shown.push({ key: item.entity_key, rank: null, name: item.name, lat: item.location.lat, lng: item.location.lng, label: item.name, pct: shareOf(item, scored), ...rowFacts(item) });
    }
    // A pin the reader has rated says their own word for it, in its colour,
    // in place of the subreddit's score, when they have asked for that. The
    // list and the restaurant still say what the subreddit says.
    if (!settings.myRatingsOnMap || mine.byKey.size === 0 || mine.city !== route.city) return shown;
    return shown.map((p) => {
      const level = mine.byKey.get(p.key)?.ratings.overall;
      return level == null ? p : { ...p, level, word: levelLabel(level) ?? undefined, label: `${p.label}, you said ${levelLabel(level)}` };
    });
  }, [inCity, onProfile, names, cities.data, asking, askHits, ownList, own, mapless, route.collection, collected, listing, hidden, searching, hits, ranking.pool, ranking.poolNumbered, ranking.items, nearby, places, item, settings.myRatingsOnMap, mine.byKey, mine.city, route.city, scored]);

  const dots = useMemo(
    () => (key && detail.data?.locations && detail.data.locations.length > 1 ? detail.data.locations.slice(1) : NO_DOTS),
    [key, detail.data],
  );

  // How the list frames the map: the first page only, so pages added by
  // scrolling, and the pins of the places past them, do not move it from
  // where the reader has it. A search's answer is framed whole, so every
  // one of its pins is in sight. Named by the rows it frames, so the map
  // refits when the list changes and not before. This view is also what a
  // zone is measured against (`base` below), so the zone's line is the view
  // the map actually fits.
  const frame = useMemo(() => {
    const framed: { entity_key: string; location?: { lat: number; lng: number } | null }[] = asking ? askHits : searching ? hits : ownList ? own : route.collection ? collected : ranking.lead;
    const bounds = pinBounds(framed.flatMap((i) => (i.location ? [i.location] : [])), !listing);
    const view: DefaultView = bounds ? { bounds, maxZoom: route.collection ? COLLECTION_MAX_ZOOM : LIST_MAX_ZOOM } : cityView(route.city);
    // The way back to the whole city frames the list again though it has not
    // changed, so how often it has been asked for is part of the name.
    return { view, id: `${again}|` + (bounds ? `list|${route.city}|${framed.map((i) => i.entity_key).join("\n")}` : `city|${route.city}`) };
  }, [again, asking, askHits, searching, hits, ownList, own, route.collection, collected, listing, ranking.lead, route.city]);
  // Whether the reader's camera stands for the list's view (lib/zone.ts adopt).
  holding.current = adopt(holding.current, {
    city: route.city, zone: zone !== null, areaRows: ranking.areaRows, current: ranking.current, frameId: frame.id, placeOpen: key !== null,
  });
  const held = holding.current.held;

  const target: MapTarget = useMemo(() => {
    // Behind the reader's own page the map waits where it was.
    if (!inCity || mapless) return { id: "profile", still: true };
    if (key) {
      // From its pin where its row has yet to be fetched, so that a press on
      // the map moves it at once.
      const at = item?.location ?? pins.find((p) => p.key === key);
      // No coordinates (or not known yet): hold the map where it is.
      return at ? { id: `place|${route.city}|${key}`, center: [at.lng, at.lat], zoom: PLACE_ZOOM } : { id: `place|${route.city}|${key}|` };
    }
    // Inside an area the camera is the reader's, and a camera the reader is
    // holding, or a list that failed, does not move it (lib/zone.ts).
    const cam = listCamera({ city: route.city, zone, areaRows: ranking.areaRows, failed: ranking.error !== null, frameId: frame.id, held });
    if (cam.kind === "zone") return { id: cam.id, center: cam.center, zoom: cam.zoom };
    if (cam.kind === "still") return { id: cam.id, still: true };
    return { id: frame.id, ...frame.view };
  }, [inCity, mapless, pins, key, item, route.city, zone, ranking.areaRows, ranking.error, frame, held]);

  const padding: Edges = useMemo(() => mapPadding(view.width, frameOf(key !== null && !view.phone)), [view.phone, view.width, key, frameOf]);
  // What of the map the frame hides: the area a reader asks for is only the
  // part they can see.
  const cover = useMemo(() => frameOf(false), [frameOf]);

  // A reader's move has settled (map/MapView.tsx). With no area in force it
  // is offered as one; with one, the list follows. What can be seen changing
  // under a still camera only reshapes what there is.
  const zoneNow = useRef(zone);
  zoneNow.current = zone;
  const onLook = useCallback((look: MapLook) => {
    if (!look.reader) {
      setZone((z) => reframe(z, look));
      setOffered((z) => reframe(z, look));
      return;
    }
    const next = zoneFor(route.city, look);
    if (zoneNow.current) setZone((z) => next ?? z);
    else setOffered(next);
  }, [route.city]);
  const searchArea = useCallback(() => {
    if (!offered) return;
    holding.current = NOT_HOLDING;
    setZone(offered);
    setOffered(null);
  }, [offered]);
  const leaveArea = useCallback(() => {
    holding.current = { leaving: route.city, held: null };
    setZone(null);
  }, [route.city]);
  // The way back to the whole city, framed as it opened.
  const wholeCity = useCallback(() => {
    holding.current = NOT_HOLDING;
    setZone(null);
    setOffered(null);
    setAgain((n) => n + 1);
  }, []);

  // ---- Moving about ----
  const openPlace = useCallback((place: string) => {
    setHot(null);
    setRest(raised);
    go({ place });
  }, [go]);
  const closePlace = useCallback(() => {
    const was = route.place;
    go({ place: null });
    // Back to the card it was opened from, for whoever is using the keyboard.
    if (was) requestAnimationFrame(() => document.querySelector<HTMLElement>(`.card[data-key="${CSS.escape(was)}"] .card-go`)?.focus({ preventScroll: true }));
  }, [go, route.place]);

  // ---- The search bar, at the head of every page of a city ----
  const answerIs = !asking ? "none" : ask.waiting ? "waiting" : answered ? "answered" : "open";
  const leave = useCallback(() => go({ q: "", page: "", ask: "" }), [go]);
  const askHere = useCallback((question: string) => askFrom(route.city, question), [askFrom, route.city]);
  const toPast = useCallback((question: string) => go({ page: "ask", ask: question }), [go]);
  const toPlace = useCallback((place: string) => go({ screen: "city", place }), [go]);
  const toSearch = useCallback((q: string) => go({ screen: "city", q, place: null }), [go]);
  // From a list to its answer: the one this tab has, or a new one.
  const answerInstead = () => (pastQuestions(sessionStore(), route.city).includes(route.q) ? toPast(route.q) : askHere(route.q));
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey) return;
      const typing = e.target instanceof HTMLElement && e.target.closest("input, textarea, [contenteditable], dialog");
      const bar = document.getElementById("bar");
      if (e.key === "/" && !typing && bar) {
        e.preventDefault();
        // Nothing that is put away can be focused.
        flushSync(() => setShut(false));
        bar.focus({ preventScroll: true });
      } else if (e.key === "Escape" && key && !typing) closePlace();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [key, closePlace]);

  useEffect(() => setHot(null), [route.city, route.sort, route.page, route.screen]);

  useEffect(() => {
    const here = [inCity && item && key ? item.name : null, inCity ? scope.name : null].filter(Boolean).join(", ");
    const title = onProfile ? PROFILE_TITLES[route.profile] : gallery ? "Collections" : analytics ? "Analytics" : !key && opened.c ? opened.c.name || "Collection" : here;
    document.title = title ? `${title} | ${BRAND_NAME}` : BRAND_NAME;
  }, [inCity, onProfile, route.profile, gallery, analytics, opened.c, item, key, scope.name]);

  const controls = useRef<MapControls | null>(null);
  // The city's averages, as --avg-overall, --avg-taste and so on: what the
  // percentages inside are coloured against (styles/global.css .q). Held
  // clear of 0 and 100, the ends of the scale, so it always has two sides.
  const averages = Object.fromEntries(
    Object.entries(cities.data?.find((c) => c.subreddit === route.city)?.averages ?? {})
      .map(([k, v]) => [`--avg-${k}`, Math.max(5, Math.min(95, v))]),
  );
  const widths = {
    "--side-w": `${layout.side}px`, "--list-w": `${layout.list}px`, "--place-w": `${layout.place}px`, "--list-x": `${layout.listEnd}px`, "--place-x": `${layout.placeLeft}px`, "--edge": `${layout.edge}px`,
    "--map-x": `${key && !view.phone ? layout.mapLeftOpen : layout.mapLeft}px`, "--sheet-h": `${sheet}px`, ...averages,
  } as CSSProperties;
  // The map reads its colours against the average of what its pins score.
  const mapWidths = scored === "overall" ? widths : { ...widths, "--avg-overall": averages[`--avg-${scored}`] ?? 70 } as CSSProperties;
  const bars = {
    route, cities: cities.data, cityName: scope.name, mine, mineView, theme, onTheme: flipTheme,
    // Pressed for the page it is already on, a stop still brings its list back.
    go: (patch: Partial<Route>) => {
      setShut(false);
      go(patch);
    },
  };
  const pane = { hot, onHot: setHot, selected: key, onOpen: openPlace };

  return (
    <>
      <div className={["map-stage", view.phone ? "" : "framed", shut && !key ? "shut" : "", full ? "away" : ""].filter(Boolean).join(" ")} style={mapWidths}>
        <MapView
          controls={controls} target={target} padding={padding} pins={pins} extra={pointedPin} dots={dots} hot={hot} selected={key} live={inCity}
          thin={listing} theme={theme} cover={cover} onLook={listing && !key ? onLook : undefined}
          onHot={setHot} onPick={openPlace}
        />
      </div>

      {settings.snow && !calm() && <Snow theme={theme} />}

      <div className={["shell", layout.phone ? "phone" : "", layout.icons ? "icons" : "", layout.over ? "over" : "", shut && !view.phone ? "shut" : "", key ? "placed" : ""].filter(Boolean).join(" ")} style={widths}>
        {view.phone ? <PhoneBars {...bars} /> : <Sidebar {...bars} />}
        {onProfile ? (
          <main className="full"><Profile cities={cities.data} onCities={cities.error ? cities.retry : undefined} page={route.profile} city={route.city} go={go} themeChoice={themeChoice} onThemeChoice={chooseTheme} /></main>
        ) : gallery ? (
          <main className="full"><Gallery cities={cities.data} city={route.city} go={go} /></main>
        ) : analytics ? (
          <main className="full"><div className="empty whole"><Plate /><h1>Currently being built</h1></div></main>
        ) : (
          <>
            <main ref={col} className={["col", tall ? "tall" : peek && view.phone ? "peek" : "", finding ? "finding" : ""].filter(Boolean).join(" ")} aria-label={scope.name}>
              {view.phone && !tall && (
                <Grab rest={rest} onRest={setRest} />
              )}
              {!route.collection && <div className={bare ? "fold folds bar-fold" : "fold folds bar-fold on"}>
                <div>
                  <SearchBar
                    key={`bar|${route.city}`} scope={scope} query={searching ? route.q : ""} answer={answerIs} open={finding} onOpenChange={setFinding}
                    onPlace={toPlace} onSearch={toSearch} onAsk={askOn ? askHere : undefined} onPast={toPast} onFollow={ask.follow} onStop={ask.stop} onLeave={leave}
                    cities={view.phone ? undefined : <CityMenu route={route} go={go} cities={cities.data} cityName={scope.name} align="right" />}
                  />
                </div>
              </div>}
              {route.collection ? (
                <One key={route.collection} opened={opened} cities={cities.data} city={route.city} go={go} onTyping={() => setRest("full")} {...pane} />
              ) : asking ? (
                <AskPane
                  scope={scope} ask={ask} enabled={askOn} dev={route.dev} onPlaces={() => go({ q: route.ask, place: null })}
                  placeHref={(place) => formatRoute({ ...route, place }) || "/"} {...pane}
                />
              ) : searching ? (
                <SearchPane query={route.q} search={search} {...pane} onClose={leave} onAsk={askOn ? answerInstead : undefined} />
              ) : ownList && isOwnList(mineView) ? (
                <OwnPane
                  key={mineView} view={mineView} signIn={signedIn || !mine.me ? null : { offered: mine.me.sign_in }} places={own} loaded={mine.city === route.city && mine.loaded} failed={mine.city === route.city && mine.failed}
                  onRetry={readAgain} {...pane}
                />
              ) : (
                <ListPane
                  key={route.city} route={route} go={go} facets={facets.current ? facets.data : null} hoods={hoods} ranking={ranking}
                  inZone={zone !== null} onWholeCity={wholeCity} signedIn={signedIn} hidden={hidden} {...pane}
                />
              )}
            </main>
            <section className={key ? "place on" : "place"} aria-label={shownItem?.name ?? "Restaurant"} aria-hidden={key ? undefined : true}>
              {shownKey && (
                <PlacePanel
                  key={route.city}
                  entityKey={shownKey} item={shownItem} detail={detail.data} error={!shownItem ? lone.error : null} match={match}
                  onClose={closePlace} onOpen={openPlace} onRetry={() => setTries((n) => n + 1)} dev={route.dev}
                />
              )}
            </section>
            {!view.phone && <Fold shut={shut} onFlip={() => setShut((s) => !s)} />}
            <MapWindow
              controls={controls} onHome={wholeCity} offered={offered !== null && listing && !key} inZone={zone !== null && !key}
              onArea={searchArea} onLeaveArea={leaveArea}
            />
          </>
        )}
      </div>
      <RatePop />
      <Tips />
      <Toaster />
    </>
  );
}
