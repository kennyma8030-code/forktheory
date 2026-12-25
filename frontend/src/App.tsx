import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { api } from "./api/client";
import type { LedgerItem, MyPlace, SearchItem } from "./api/types";
import type { MatchView } from "./components/place/Comments";
import { BRAND_NAME } from "./brand";
import { AskPane } from "./components/ask/AskPane";
import { ListPane } from "./components/city/ListPane";
import { OwnPane } from "./components/city/OwnPane";
import { Home } from "./components/home/Home";
import { PlacePanel } from "./components/place/PlacePanel";
import { Profile } from "./components/profile/Profile";
import type { Scope } from "./components/Search";
import { Palette } from "./components/search/Palette";
import { SearchPane } from "./components/search/SearchPane";
import { MapWindow } from "./components/shell/MapWindow";
import { PhoneBars, Sidebar } from "./components/shell/Sidebar";
import { TrendingPane } from "./components/trending/TrendingPane";
import { RatePop } from "./components/ui/RatePop";
import { Tips } from "./components/ui/Tip";
import { Toaster } from "./components/ui/Toast";
import { useAsk, useAskEnabled } from "./hooks/useAsk";
import { useCities } from "./hooks/useCities";
import { useFacets, useHoods } from "./hooks/useFacets";
import { useFetch } from "./hooks/useFetch";
import { useLinger } from "./hooks/useLinger";
import { useLoadingScreen } from "./hooks/useLoadingScreen";
import { usePrefetch } from "./hooks/usePrefetch";
import { useNames } from "./hooks/useNames";
import { useRanking } from "./hooks/useRanking";
import { useRestaurant } from "./hooks/useRestaurant";
import { useRoute } from "./hooks/useRoute";
import { useSearch } from "./hooks/useSearch";
import { useTheme } from "./hooks/useTheme";
import { useTrending } from "./hooks/useTrending";
import { useViewport } from "./hooks/useViewport";
import { useWall } from "./hooks/useWall";
import { cityLineup, cityView, pinBounds } from "./lib/cities";
import { cuisineKind, cuisineLabel } from "./lib/cuisine";
import { plural } from "./lib/format";
import { FOOT, TOPBAR, cityLayout, mapFrame, mapPadding, sheetHeight, type Edges } from "./lib/layout";
import { hiddenKeys, isOwnList, levelLabel, type MineView } from "./lib/mine";
import { PIN_LIMIT } from "./lib/paging";
import { outOfTen } from "./lib/rating";
import { commentTotal } from "./lib/results";
import { arriving, enters, levelPercent, onRanking, returning } from "./lib/settings";
import { shareOf, sortOf } from "./lib/sorts";
import { adopt, boxParam, listCamera, reframe, zoneFor, type DefaultView, type Holding, type MapLook, type Zone } from "./lib/zone";
import { calm } from "./lib/motion";
import MapView, { type MapControls, type MapPin, type MapTarget } from "./map/MapView";
import { HOME, setCurrentCity } from "./state/city";
import { readAgain, useMine } from "./state/mine";
import { formatRoute, type Route } from "./state/route";
import { useSettings } from "./state/settings";
import "./components/city/City.css";
import "./components/shell/Shell.css";

const PLACE_ZOOM = 15.2;
/** The closest the list's pins are ever framed. */
const LIST_MAX_ZOOM = 13.5;
const NOT_HOLDING: Holding = { leaving: null, held: null };
/** How long a panel takes to leave (--slow, styles/tokens.css). */
const LEAVE_MS = 460;

const NO_HITS: SearchItem[] = [];
// Apart from the page, which is on screen before it is asked for.
const Snow = lazy(() => import("./components/snow/Snow"));
const NO_PINS: MapPin[] = [];
/** What a pin says a place is: its food's picture, and the word for it. */
const facts = (cuisine: string | null | undefined) => ({ icon: cuisineKind(cuisine), cuisine: cuisine ? cuisineLabel(cuisine) : null });
/** And, for one whose row has been read, where it is and what it costs. */
const rowFacts = (i: LedgerItem) => ({ ...facts(i.cuisine), area: i.neighborhood ?? i.borough, price: i.price_tier });
const NO_DOTS: { lat: number; lng: number }[] = [];
const NO_PLACES: MyPlace[] = [];
const PROFILE_TITLES = { account: "Account", visited: "Visited", wishlist: "Wishlist", settings: "Settings" } as const;

/**
 * One map for the whole app, fixed behind everything, and two things drawn
 * over it: the landing page, which scrolls and veils the map with its first
 * screen rather than covering it, and a city, which is a frame the map shows
 * through: the side bar, a list, the restaurant beside it, and the map's
 * window. Moving between them, and onto a restaurant, moves the map's camera
 * rather than swapping one map for another.
 */
export default function App() {
  const { route, go: move } = useRoute();
  // Set while rendering, before any child asks the API for anything: every
  // request made below is this city's (state/city.ts).
  setCurrentCity(route.city);
  const inCity = route.screen === "city";
  const onProfile = route.screen === "profile";
  // The frame stands around a city and around the reader's own page alike.
  const framed = inCity || onProfile;
  const view = useViewport();
  // Night or day, for the page and the map together.
  const { theme, choice: themeChoice, flip: flipTheme, choose: chooseTheme } = useTheme();
  // How this reader has asked the site to open (the profile's settings page).
  const settings = useSettings();

  const cities = useCities();
  // The city highlighted on the landing page, which the map behind it shows.
  // A city the landing page names but the API has no board for is shown on
  // the map with no pins: there is no list of its places to ask for. Until
  // the cities have answered, the highlight can only be New York (the list
  // of names is drawn from that answer), so its pins are asked for alongside
  // the cities rather than after them, and still come if the cities fail.
  const [preview, setPreview] = useState(settings.homeCity || HOME);
  // Another home city chosen in the settings is the one it opens on next.
  useEffect(() => setPreview(settings.homeCity || HOME), [settings.homeCity]);

  // What the landing page draws behind its title: the wall's cards, the
  // cities, and the pins above. The loading screen (index.html) holds until
  // each has answered, however it answered.
  const wall = useWall(!framed);
  const lifted = useLoadingScreen(framed ? "other" : "home", {
    wall: wall.settled, cities: !cities.loading, pins: true,
  });
  // With the screen down and the landing page showing, each city's default
  // ranking is read ahead, so opening one has its list already.
  const boards = useMemo(() => cities.data?.map((c) => c.subreddit) ?? null, [cities.data]);
  usePrefetch(boards, preview, lifted && !framed);

  const facets = useFacets(inCity ? route.city : null);
  const hoods = useHoods(inCity ? route.city : null);
  // ---- The reader's own places (state/mine.ts). They belong to someone
  // signed in: for anyone else the link's ?mine= names nothing. One of
  // their two lists takes the ranking's place in the panel, as a search's
  // answer does, and the map pins it whole. ----
  const mine = useMine(inCity ? route.city : null);
  const mineView: MineView = mine.me?.email ? route.mine : "";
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
  const go = useCallback((patch: Partial<Route>) => {
    const from = routeNow.current;
    move(enters(from, patch) ? arriving(patch, settings, signedIn) : returning(from, patch, hiding.current.on));
  }, [move, settings, signedIn]);
  const ownList = inCity && !route.q && !route.page && isOwnList(mineView);
  const myPlaces = mine.city === route.city ? mine.places : NO_PLACES;
  const own = useMemo(() => (ownList ? myPlaces.filter((p) => p.status === mineView) : NO_PLACES), [ownList, myPlaces, mineView]);
  const hidden = useMemo(() => hiddenKeys(mineView, myPlaces), [mineView, myPlaces]);
  const listing = inCity && !route.q && !route.page && !ownList;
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
  const searching = inCity && route.q !== "";
  const search = useSearch(route.city, searching ? route.q : null);
  const hits = (searching && search.data?.items) || NO_HITS;
  // Trending and Ask take the list's place the same way. The map pins the
  // places each names: an answer's latest. The conversation is held here, not
  // in the pane, which is taken down when the reader goes to look at the list
  // and should still be there when they come back (hooks/useAsk.ts). Ask shows
  // anywhere only once the server says it is switched on.
  const trends = inCity && route.page === "trending";
  const trending = useTrending(trends ? route.city : null);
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
  const [peek, setPeek] = useState(false);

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
  const lone = useFetch(
    shownKey && !listed ? `${route.city}|${shownKey}|${ranking.window}|${tries}` : null,
    () => api.ledgerEntity(shownKey as string, ranking.window),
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
  const layout = useMemo(() => cityLayout(view.width), [view.width]);
  // A page with something to type at its foot wants the phone's whole height.
  const tall = view.phone && asking;
  const sheet = tall ? view.height - TOPBAR - FOOT : sheetHeight(view.height, peek);
  const frameOf = useCallback((open: boolean): Edges => mapFrame(view.width, view.height, peek, open), [view.width, view.height, peek]);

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
    if (onProfile) return NO_PINS;
    if (!inCity) {
      // The landing page shows the whole country, with one pin per city.
      return cityLineup(cities.data ?? []).map((c) => {
        const [lng, lat] = cityView(c.subreddit).center;
        return { key: c.subreddit, rank: null, name: c.name, lat, lng, label: c.board ? `Open ${c.name}` : `${c.name}, coming soon` };
      });
    }
    // A row's own words, for a pin whose row has been read.
    const said = (i: LedgerItem, rank: number) => {
      const p = shareOf(i, scored);
      return `${rank}. ${i.name}${p == null ? "" : `, ${outOfTen(p)} out of 10`}`;
    };
    // Neither a search nor an answer says how its places score; the names do.
    const scoreOf = (k: string) => names?.get(k)?.pct ?? null;
    // A search's answer is short enough to pin whole, in its own order.
    const out: MapPin[] = trends
      ? trending.pins.map((p, n) => ({ key: p.key, rank: n + 1, name: p.name, lat: p.lat, lng: p.lng, label: p.name, pct: p.pct, ...facts(p.cuisine) }))
      : asking
      // An answer's places, unnumbered: it ranks nothing.
      ? askHits.map((p) => ({ key: p.entity_key, rank: null, name: p.name, lat: p.location.lat, lng: p.location.lng, label: p.name, pct: scoreOf(p.entity_key), ...facts(p.cuisine) }))
      : ownList
      ? own.flatMap((p, n) => (p.location && p.on_board
        ? [{ key: p.entity_key, rank: n + 1, name: p.name, lat: p.location.lat, lng: p.location.lng, label: `${n + 1}. ${p.name}`, pct: p.pct, ...facts(p.cuisine) }]
        : []))
      : searching
      ? hits.flatMap((i, n) => (i.location
        ? [{ key: i.entity_key, rank: n + 1, name: i.name, lat: i.location.lat, lng: i.location.lng, label: `${n + 1}. ${i.name}, ${plural(i.people, "person", "people")}`, pct: scoreOf(i.entity_key), ...facts(i.cuisine) }]
        : []))
      : ranking.pool
        ? ranking.pool.map(([rank, k, name, lat, lng, percent, cuisine]) => {
          const shown = percent ?? null;
          // A pool held over from the last list (or ahead of its rows) keeps
          // the map full but says no number: its positions are another list's.
          const row = ranking.items[places.get(k) ?? -1];
          const about = row ? rowFacts(row) : facts(cuisine);
          if (!ranking.poolNumbered) return { key: k, rank, name, lat, lng, label: name, pct: shown, ...about };
          return { key: k, rank, name, lat, lng, label: row ? said(row, rank) : `${rank}. ${name}`, pct: shown, ...about };
        })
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
      return level == null ? p : { ...p, tint: levelPercent(level), word: levelLabel(level) ?? undefined, label: `${p.label}, you said ${levelLabel(level)}` };
    });
  }, [inCity, onProfile, names, cities.data, trends, trending.pins, asking, askHits, ownList, own, listing, hidden, searching, hits, ranking.pool, ranking.poolNumbered, ranking.items, places, item, settings.myRatingsOnMap, mine.byKey, mine.city, route.city, scored]);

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
    const framed: { entity_key: string; location?: { lat: number; lng: number } | null }[] = trends ? trending.lead.map((p) => ({ entity_key: p.key, location: p })) : asking ? askHits : searching ? hits : ownList ? own : ranking.lead;
    const bounds = pinBounds(framed.flatMap((i) => (i.location ? [i.location] : [])), !listing);
    const view: DefaultView = bounds ? { bounds, maxZoom: LIST_MAX_ZOOM } : cityView(route.city);
    // The way back to the whole city frames the list again though it has not
    // changed, so how often it has been asked for is part of the name.
    return { view, id: `${again}|` + (bounds ? `list|${route.city}|${framed.map((i) => i.entity_key).join("\n")}` : `city|${route.city}`) };
  }, [again, trends, trending.lead, asking, askHits, searching, hits, ownList, own, listing, ranking.lead, route.city]);
  // Whether the reader's camera stands for the list's view (lib/zone.ts adopt).
  holding.current = adopt(holding.current, {
    city: route.city, zone: zone !== null, areaRows: ranking.areaRows, current: ranking.current, frameId: frame.id, placeOpen: key !== null,
  });
  const held = holding.current.held;

  const target: MapTarget = useMemo(() => {
    // Behind the reader's own page the map waits where it was.
    if (onProfile) return { id: "profile", still: true };
    if (!inCity) {
      // Over the highlighted city from high up, with its region around it;
      // choosing the city is what zooms in.
      return { id: `home|${preview}`, center: cityView(preview).center, zoom: view.phone ? 5 : 6 };
    }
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
  }, [inCity, onProfile, preview, pins, view.phone, key, item, route.city, zone, ranking.areaRows, ranking.error, frame, held]);

  const padding: Edges = useMemo(() => {
    if (!framed) {
      return view.phone
        ? { top: 80, right: 20, bottom: 40, left: 20 }
        : { top: 140, right: 40, bottom: 60, left: Math.round(view.width * 0.38) };
    }
    return mapPadding(view.width, frameOf(key !== null && !view.phone));
  }, [framed, view.phone, view.width, key, frameOf]);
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
    setPeek(false);
    go({ place });
  }, [go]);
  const closePlace = useCallback(() => {
    const was = route.place;
    go({ place: null });
    // Back to the card it was opened from, for whoever is using the keyboard.
    if (was) requestAnimationFrame(() => document.querySelector<HTMLElement>(`.card[data-key="${CSS.escape(was)}"] .card-go`)?.focus({ preventScroll: true }));
  }, [go, route.place]);
  const openCity = useCallback((city: string) => go({ city }), [go]);
  // The list the restaurant was opened from, as the panel steps through it.
  const order = useMemo(() => {
    const all = trends ? trending.pins.map((p) => p.key) : asking ? askHits.map((p) => p.entity_key) : searching ? hits.map((i) => i.entity_key)
      : ownList ? own.filter((p) => p.on_board).map((p) => p.entity_key) : ranking.items.map((i) => i.entity_key).filter((k) => !hidden.has(k));
    return [...new Set(all)];
  }, [trends, trending.pins, asking, askHits, searching, hits, ownList, own, ranking.items, hidden]);
  const step = useCallback((by: 1 | -1) => {
    const at = key ? order.indexOf(key) : -1;
    if (at >= 0) openPlace(order[(at + by + order.length) % order.length]);
  }, [key, order, openPlace]);
  const steps = key !== null && order.length > 1 && order.includes(key);

  // ---- The search, over whatever page it is called from ----
  const [finding, setFinding] = useState(false);
  const find = useCallback(() => setFinding(true), []);
  const unfind = useCallback(() => setFinding(false), []);
  useEffect(() => {
    if (!framed) setFinding(false);
  }, [framed]);
  useEffect(() => {
    if (!framed) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey) return;
      const typing = e.target instanceof HTMLElement && e.target.closest("input, textarea, [contenteditable], dialog");
      if (e.key === "/" && !typing) {
        e.preventDefault();
        setFinding(true);
      } else if (e.key === "Escape" && !finding && key && !typing) closePlace();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [framed, finding, key, closePlace]);

  const pickPin = useCallback((place: string) => {
    if (inCity) return openPlace(place);
    // On the landing page a pin is a city: one with a board opens, and one
    // without is only highlighted, as its name in the list would be.
    setPreview(place);
    if (cities.data?.some((c) => c.subreddit === place)) openCity(place);
  }, [inCity, openPlace, openCity, cities.data]);
  const hotPin = useCallback((k: string | null) => {
    if (inCity) setHot(k);
    else if (k) setPreview(k);
  }, [inCity]);

  useEffect(() => setHot(null), [route.city, route.sort, route.page, route.screen]);

  useEffect(() => {
    const here = [inCity && item && key ? item.name : null, inCity ? scope.name : null].filter(Boolean).join(", ");
    const title = onProfile ? PROFILE_TITLES[route.profile] : here;
    document.title = title ? `${title} | ${BRAND_NAME}` : BRAND_NAME;
  }, [inCity, onProfile, route.profile, item, key, scope.name]);

  const lit = framed ? hot : preview;
  const controls = useRef<MapControls | null>(null);
  // The city's averages, as --avg-overall, --avg-taste and so on: what the
  // percentages inside are coloured against (styles/global.css .q). Held
  // clear of 0 and 100, the ends of the scale, so it always has two sides.
  const averages = Object.fromEntries(
    Object.entries(cities.data?.find((c) => c.subreddit === route.city)?.averages ?? {})
      .map(([k, v]) => [`--avg-${k}`, Math.max(5, Math.min(95, v))]),
  );
  const widths = {
    "--side-w": `${layout.side}px`, "--list-w": `${layout.list}px`, "--place-w": `${layout.place}px`, "--edge": `${layout.edge}px`,
    "--map-x": `${key && !view.phone ? layout.mapLeftOpen : layout.mapLeft}px`, "--sheet-h": `${sheet}px`, ...averages,
  } as CSSProperties;
  // The map reads its colours against the average of what its pins score.
  const mapWidths = scored === "overall" ? widths : { ...widths, "--avg-overall": averages[`--avg-${scored}`] ?? 70 } as CSSProperties;
  const bars = {
    route, go, cities: cities.data, cityName: scope.name, mine, mineView, askOn, onFind: find, theme, onTheme: flipTheme,
  };
  const pane = { hot: lit, onHot: setHot, selected: key, onOpen: openPlace };

  return (
    <>
      <div className={framed && !view.phone ? "map-stage framed" : "map-stage"} style={mapWidths}>
        <MapView
          controls={controls} target={target} padding={padding} pins={pins} extra={pointedPin} dots={dots} hot={lit} selected={key} live={inCity}
          thin={listing} theme={theme} cover={cover} onLook={listing && !key ? onLook : undefined}
          onHot={hotPin} onPick={pickPin}
        />
      </div>

      {settings.snow && !calm() && <Suspense fallback={null}><Snow theme={theme} /></Suspense>}

      <Home
        cities={cities.data} pool={wall.pool} citiesError={cities.error} active={preview} onActive={setPreview}
        onOpen={openCity} onPlace={(city, place) => go({ city, place })} onSearch={(city, q) => go({ city, q })}
        onAsk={askOn ? askFrom : undefined}
        hidden={framed} theme={theme} onTheme={flipTheme}
      />

      {framed && (
        <div className={["shell", layout.phone ? "phone" : "", layout.icons ? "icons" : "", layout.over ? "over" : "", key ? "placed" : ""].filter(Boolean).join(" ")} style={widths}>
          {view.phone ? <PhoneBars {...bars} /> : <Sidebar {...bars} />}
          {onProfile ? (
            <main className="full"><Profile cities={cities.data} onCities={cities.error ? cities.retry : undefined} page={route.profile} go={go} themeChoice={themeChoice} onThemeChoice={chooseTheme} /></main>
          ) : (
            <>
              <main className={tall ? "col tall" : "col"} aria-label={scope.name}>
                {view.phone && !tall && (
                  <button type="button" className="grab" aria-expanded={!peek} aria-label={peek ? "Show the list" : "Show more of the map"} onClick={() => setPeek((p) => !p)} />
                )}
                {trends ? (
                  <TrendingPane key={route.city} trending={trending} {...pane} />
                ) : asking ? (
                  <AskPane
                    scope={scope} ask={ask} enabled={askOn} dev={route.dev} onAsk={(question) => askFrom(route.city, question)} onNew={() => go({ page: "ask", ask: "" })} onPast={(question) => go({ page: "ask", ask: question })}
                    placeHref={(place) => formatRoute({ ...route, place }) || "/"} {...pane}
                  />
                ) : searching ? (
                  <SearchPane query={route.q} search={search} {...pane} onClose={() => go({ q: "" })} onAsk={askOn ? () => askFrom(route.city, route.q) : undefined} />
                ) : ownList && isOwnList(mineView) ? (
                  <OwnPane key={mineView} view={mineView} places={own} loaded={mine.city === route.city && mine.loaded} failed={mine.city === route.city && mine.failed} onRetry={readAgain} {...pane} />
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
                    onStep={steps ? step : undefined} onClose={closePlace} onOpen={openPlace} onRetry={() => setTries((n) => n + 1)} dev={route.dev}
                  />
                )}
              </section>
              <MapWindow
                controls={controls} onHome={wholeCity} offered={offered !== null && listing && !key} inZone={zone !== null && !key}
                onArea={searchArea} onLeaveArea={leaveArea}
              />
            </>
          )}
        </div>
      )}
      {framed && (
        // Its scores are coloured against this city's averages, as the panels' are.
        <div style={averages as CSSProperties}>
          <Palette
            open={finding} onClose={unfind} scope={scope} onPlace={(place) => go({ screen: "city", place })} onSearch={(q) => go({ screen: "city", q, place: null })}
            onAsk={askOn ? (question) => askFrom(route.city, question) : undefined}
          />
        </div>
      )}
      <RatePop />
      <Tips />
      <Toaster />
    </>
  );
}
