import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { api } from "./api/client";
import type { LedgerItem, MyPlace, SearchItem } from "./api/types";
import type { MatchView } from "./components/place/Comments";
import { BRAND_NAME } from "./brand";
import { Leaderboard } from "./components/city/Leaderboard";
import { Home } from "./components/home/Home";
import { MapCredit } from "./components/MapCredit";
import { PlacePanels } from "./components/place/Place";
import type { Scope } from "./components/Search";
import { useCities } from "./hooks/useCities";
import { useFacets } from "./hooks/useFacets";
import { useFetch } from "./hooks/useFetch";
import { useHoverPreview } from "./hooks/useHoverPreview";
import { useLoadingScreen } from "./hooks/useLoadingScreen";
import { usePrefetch } from "./hooks/usePrefetch";
import { useRanking } from "./hooks/useRanking";
import { useRestaurant } from "./hooks/useRestaurant";
import { useRoute } from "./hooks/useRoute";
import { useAsk, useAskEnabled } from "./hooks/useAsk";
import { useSearch } from "./hooks/useSearch";
import { useTheme } from "./hooks/useTheme";
import { useViewport } from "./hooks/useViewport";
import { useWall } from "./hooks/useWall";
import { cityLineup, cityView, pinBounds } from "./lib/cities";
import { plural } from "./lib/format";
import { isRankable, pct } from "./lib/rating";
import { cuisineKind } from "./lib/cuisine";
import { hiddenKeys, isOwnList, levelLabel, type MineView } from "./lib/mine";
import { arrival, enters, levelPercent } from "./lib/settings";
import { BOARD, SHEET, SHEET_PEEK, cityLayout, mapCover, mapSides, type Edges } from "./lib/layout";
import { PIN_LIMIT } from "./lib/paging";
import { commentTotal } from "./lib/results";
import { rowMetric } from "./lib/sorts";
import {
  DefaultViews, adopt, boxParam, listCamera, reframe, viewZoom, zoneFor, type DefaultView, type Holding, type MapLook, type Zone,
} from "./lib/zone";
import MapView, { type MapPin, type MapTarget } from "./map/MapView";
import { HOME, setCurrentCity } from "./state/city";
import { useMine } from "./state/mine";
import type { Route } from "./state/route";
import { useSettings } from "./state/settings";
import { Profile } from "./components/profile/Profile";
import { ProfileMenu } from "./components/ProfileMenu";
import "./components/city/City.css";


const PLACE_ZOOM = 15.2;
/** The closest the list's pins are ever framed. */
const LIST_MAX_ZOOM = 13.5;
const NOT_HOLDING: Holding = { leaving: null, held: null };

const NO_HITS: SearchItem[] = [];
const NO_DOTS: { lat: number; lng: number }[] = [];
const NO_PLACES: MyPlace[] = [];
const PROFILE_TITLES = { account: "Account", visited: "Visited", wishlist: "Wishlist", settings: "Settings" } as const;

/**
 * One map for the whole app, fixed behind everything, and two things drawn
 * over it: the landing page (which scrolls, and veils the map with
 * its first screen rather than covering it) and a city's panels: the list, the restaurant beside it,
 * and that restaurant's comments. Moving between them, and onto a
 * restaurant, moves the map's camera rather than swapping one map for
 * another.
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
  // The city highlighted on the landing page, which the map behind it shows.
  // A city the landing page names but the API has no board for is shown on
  // the map with no pins: there is no list of its places to ask for. Until
  // the cities have answered, the highlight can only be New York (the list
  // of names is drawn from that answer), so its pins are asked for alongside
  // the cities rather than after them, and still come if the cities fail.
  const [preview, setPreview] = useState(settings.homeCity || HOME);

  // What the landing page draws behind its title: the wall's cards, the
  // cities, and the pins above. The loading screen (index.html) holds until
  // each has answered, however it answered.
  const wall = useWall(!inCity);
  const lifted = useLoadingScreen(inCity ? "other" : "home", {
    wall: wall.settled, cities: !cities.loading, pins: true,
  });
  // With the screen down and the landing page showing, each city's default
  // ranking is read ahead, so opening one has its list already.
  const boards = useMemo(() => cities.data?.map((c) => c.subreddit) ?? null, [cities.data]);
  usePrefetch(boards, preview, lifted && !inCity);

  const facets = useFacets(inCity ? route.city : null);
  // ---- The area of the map the list is kept to, once the reader has zoomed
  // in past the city's default view (lib/zone.ts). It belongs to one visit
  // of one city's list: leaving the city, or searching, which lists its own
  // answer and moves the map to the city, gives the whole city back. A
  // restaurant opened from inside it keeps it, so closing the restaurant
  // goes back to the same rows and the same part of the map. ----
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
  const go = useCallback((patch: Partial<Route>) => {
    move(enters(routeNow.current, patch) ? { ...arrival(settings, signedIn), ...patch } : patch);
  }, [move, settings, signedIn]);
  const ownList = inCity && !route.q && !route.ask && isOwnList(mineView);
  const myPlaces = mine.city === route.city ? mine.places : NO_PLACES;
  const own = useMemo(() => (ownList ? myPlaces.filter((p) => p.status === mineView) : NO_PLACES), [ownList, myPlaces, mineView]);
  const hidden = useMemo(() => hiddenKeys(mineView, myPlaces), [mineView, myPlaces]);
  const listing = inCity && !route.q && !route.ask && !ownList;
  const [zoneState, setZone] = useState<Zone | null>(null);
  const zone = listing && zoneState?.city === route.city ? zoneState : null;
  useEffect(() => setZone(null), [listing, route.city]);
  // On zooming back out by hand the camera stays where the reader put it,
  // rather than being pulled back to frame the whole city (lib/zone.ts adopt).
  const holding = useRef<Holding>(NOT_HOLDING);
  useEffect(() => {
    holding.current = NOT_HOLDING;
  }, [listing, route.city]);
  // Each list's default view, by list, for measuring a zone against while
  // the rows on screen are only an area's.
  const defaults = useRef(new DefaultViews());

  // A search lists its own answer in the panel (SearchResults), so the
  // ranking is not asked for under it and the map carries no pins of a list
  // that is not on screen: it pins the answer's places instead, all of them,
  // whatever area the list was kept to before (a search ends the zone).
  const ranking = useRanking(route, listing, zone ? boxParam(zone.box) : "");
  const searching = inCity && route.q !== "";
  const search = useSearch(route.city, searching ? route.q : null);
  const hits = (searching && search.data?.items) || NO_HITS;
  // A question takes the list's place the same way, and the map pins the
  // places its latest answer names. The conversation is held here, not in
  // the panel, because a phone takes the panel down while a restaurant is
  // open (hooks/useAsk.ts). Ask shows anywhere only once the server says it
  // is switched on.
  const askOn = useAskEnabled();
  const asking = inCity && route.ask !== "";
  const ask = useAsk(route.city, asking ? route.ask : null, route.dev);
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
  const listed = rowOf(key);
  const lone = useFetch(
    key && !listed ? `${route.city}|${key}|${ranking.window}|${route.topic}` : null,
    () => api.ledgerEntity(key as string, ranking.window, route.topic),
  );
  const loneItem = lone.current && lone.data?.entity_key === key ? lone.data : null;
  // Kept while the same place is open, so a list reloading under it does not blank the panel.
  const kept = useRef<LedgerItem | null>(null);
  const found = listed ?? loneItem;
  if (found) kept.current = found;
  else if (kept.current?.entity_key !== key) kept.current = null;
  const item = key ? kept.current : null;
  const detail = useRestaurant(key);
  // The restaurant whose comments are open. They stay shut until asked for,
  // and another restaurant starts with them shut again.
  const [talk, setTalk] = useState<string | null>(null);
  const talking = key !== null && talk === key;
  const setComments = useCallback((on: boolean) => setTalk(on ? key : null), [key]);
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

  // ---- The row the pointer is resting on, previewed beside the list. It
  // only ever highlights that row's pin: the map does not move for a hover. ----
  const { shown, hover } = useHoverPreview(inCity && !key && !view.phone);
  const previewed = rowOf(shown?.key);
  // The panels' widths (lib/layout.ts). The map is padded for the panels
  // that stay put, so a preview coming and going does not shift it.
  const layout = useMemo(
    () => cityLayout(view.width, key ? (talking ? "comments" : "open") : previewed ? "preview" : "list"),
    [view.width, key, talking, previewed],
  );
  // An open restaurant pads the map for whichever of its two arrangements
  // reaches further, so the comments opening and closing do not shift it either.
  const sides = useMemo(() => {
    if (!key) return mapSides(view.width, cityLayout(view.width, "list"));
    const alone = cityLayout(view.width, "open");
    const both = cityLayout(view.width, "comments");
    return mapSides(view.width, both.covered > alone.covered ? both : alone);
  }, [view.width, key]);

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
  const pointed = hot ?? previewed?.entity_key ?? null;
  const pointedRow = rowOf(pointed);
  const pointedPin: MapPin | null = useMemo(
    () => (inCity && pointedRow?.location
      ? { key: pointedRow.entity_key, rank: null, name: pointedRow.name, lat: pointedRow.location.lat, lng: pointedRow.location.lng, label: pointedRow.name, pct: pointedRow.rating && isRankable(pointedRow.rating) && pointedRow.rating.pct_pos != null ? pct(pointedRow.rating.pct_pos) : null, icon: cuisineKind(pointedRow.cuisine) }
      : null),
    [inCity, pointedRow],
  );
  const pins: MapPin[] = useMemo(() => {
    if (!inCity) {
      // The landing page shows the whole country, with one pin per city.
      return cityLineup(cities.data ?? []).map((c) => {
        const [lng, lat] = cityView(c.subreddit).center;
        return { key: c.subreddit, rank: null, name: c.name, lat, lng, label: c.board ? `Open ${c.name}` : `${c.name}, coming soon` };
      });
    }
    // What colours a row's pin: its percentage, or null with too few voices.
    const shade = (i: { rating?: LedgerItem["rating"] }) => (i.rating && isRankable(i.rating) && i.rating.pct_pos != null ? pct(i.rating.pct_pos) : null);
    // A row's own words, for a pin whose row has been read.
    const said = (i: LedgerItem, rank: number) => {
      const m = rowMetric(route.sort, i);
      return `${rank}. ${i.name}, ${m.big} ${m.small}`;
    };
    // A search's answer is short enough to pin whole, in its own order.
    const out: MapPin[] = asking
      // An answer's places, unnumbered: it ranks nothing.
      ? askHits.map((p) => ({ key: p.entity_key, rank: null, name: p.name, lat: p.location.lat, lng: p.location.lng, label: p.name, pct: null, icon: cuisineKind(p.cuisine) }))
      : ownList
      ? own.flatMap((p, n) => (p.location && p.on_board
        ? [{ key: p.entity_key, rank: n + 1, name: p.name, lat: p.location.lat, lng: p.location.lng, label: `${n + 1}. ${p.name}`, pct: p.pct, icon: cuisineKind(p.cuisine) }]
        : []))
      : searching
      ? hits.flatMap((i, n) => (i.location
        ? [{ key: i.entity_key, rank: n + 1, name: i.name, lat: i.location.lat, lng: i.location.lng, label: `${n + 1}. ${i.name}, ${plural(i.people, "person", "people")}` }]
        : []))
      : ranking.pool
        ? ranking.pool.map(([rank, k, name, lat, lng, percent, cuisine]) => {
          const shown = percent ?? null;
          const icon = cuisineKind(cuisine);
          // A pool held over from the last list (or ahead of its rows) keeps
          // the map full but says no number: its positions are another list's.
          if (!ranking.poolNumbered) return { key: k, rank, name, lat, lng, label: name, pct: shown, icon };
          const row = ranking.items[places.get(k) ?? -1];
          return { key: k, rank, name, lat, lng, label: row ? said(row, rank) : `${rank}. ${name}`, pct: shown, icon };
        })
        // The places did not come (or have not yet): the rows read so far.
        : ranking.items.slice(0, PIN_LIMIT).flatMap((i, n) => (i.location
          ? [{ key: i.entity_key, rank: n + 1, name: i.name, lat: i.location.lat, lng: i.location.lng, label: said(i, n + 1), pct: shade(i), icon: cuisineKind(i.cuisine) }]
          : []));
    // Where the reader has been, when they asked the list to leave it out,
    // leaves the map with its row.
    const shown = hidden.size ? out.filter((p) => !hidden.has(p.key)) : out;
    // A place opened from search, or from further down than the map is
    // given, has no pin of its own, but is still somewhere.
    if (item?.location && !shown.some((p) => p.key === item.entity_key)) {
      shown.push({ key: item.entity_key, rank: null, name: item.name, lat: item.location.lat, lng: item.location.lng, label: item.name, pct: shade(item), icon: cuisineKind(item.cuisine) });
    }
    // A pin the reader has rated takes their rating's colour in place of
    // the subreddit's, when they have asked for that. Only the colour: the
    // list and the restaurant still say what the subreddit says.
    if (!settings.myRatingsOnMap || mine.byKey.size === 0 || mine.city !== route.city) return shown;
    return shown.map((p) => {
      const level = mine.byKey.get(p.key)?.ratings.overall;
      return level == null ? p : { ...p, pct: levelPercent(level), label: `${p.label}, you said ${levelLabel(level)}` };
    });
  }, [inCity, cities.data, asking, askHits, ownList, own, hidden, searching, hits, ranking.pool, ranking.poolNumbered, ranking.items, places, route.sort, item, settings.myRatingsOnMap, mine.byKey, mine.city, route.city]);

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
    const framed: { entity_key: string; location?: { lat: number; lng: number } | null }[] = asking ? askHits : searching ? hits : ownList ? own : ranking.lead;
    const bounds = pinBounds(framed.flatMap((i) => (i.location ? [i.location] : [])), searching || asking || ownList);
    const view: DefaultView = bounds ? { bounds, maxZoom: LIST_MAX_ZOOM } : cityView(route.city);
    return { view, id: bounds ? `list|${route.city}|${framed.map((i) => i.entity_key).join("\n")}` : `city|${route.city}` };
  }, [asking, askHits, searching, hits, ownList, own, ranking.lead, route.city]);
  // The whole list's rows are on screen: its default view is known, and kept
  // for while the rows are only an area's.
  if (listing && ranking.current && !ranking.areaRows && !ranking.error) defaults.current.note(ranking.list, frame.view);
  // Whether the reader's camera stands for the list's view (lib/zone.ts adopt).
  holding.current = adopt(holding.current, {
    city: route.city, zone: zone !== null, areaRows: ranking.areaRows, current: ranking.current, frameId: frame.id, placeOpen: key !== null,
  });
  const held = holding.current.held;

  const target: MapTarget = useMemo(() => {
    if (!inCity) {
      // Over the highlighted city from high up, with its region around it;
      // choosing the city is what zooms in.
      return { id: `home|${preview}`, center: cityView(preview).center, zoom: view.phone ? 5 : 6 };
    }
    if (key) {
      const at = item?.location;
      // No coordinates (or not known yet): hold the map where it is.
      return at ? { id: `place|${route.city}|${key}`, center: [at.lng, at.lat], zoom: PLACE_ZOOM } : { id: `place|${route.city}|${key}|` };
    }
    // Inside an area the camera is the reader's, and a camera the reader is
    // holding, or a list that failed, does not move it (lib/zone.ts).
    const cam = listCamera({ city: route.city, zone, areaRows: ranking.areaRows, failed: ranking.error !== null, frameId: frame.id, held });
    if (cam.kind === "zone") return { id: cam.id, center: cam.center, zoom: cam.zoom };
    if (cam.kind === "still") return { id: cam.id, still: true };
    return { id: frame.id, ...frame.view };
  }, [inCity, preview, view.phone, key, item, route.city, zone, ranking.areaRows, ranking.error, frame, held]);

  // The map's padding for the list with nothing open beside it: what its
  // default view is framed in.
  const listPadding: Edges = useMemo(() => {
    if (view.phone) return { top: 56, right: 28, bottom: (peek ? SHEET_PEEK : Math.round(view.height * SHEET)) + 16, left: 28 };
    const s = mapSides(view.width, cityLayout(view.width, "list"));
    return { top: 48, right: s.right, bottom: 48, left: s.left };
  }, [view.phone, view.width, view.height, peek]);
  const padding: Edges = useMemo(() => {
    if (!inCity) {
      return view.phone
        ? { top: 80, right: 20, bottom: 40, left: 20 }
        : { top: 140, right: 40, bottom: 60, left: Math.round(view.width * 0.38) };
    }
    return view.phone || !key ? listPadding : { top: 48, right: sides.right, bottom: 48, left: sides.left };
  }, [inCity, view.phone, view.width, key, listPadding, sides]);
  // What the list covers of the map: the area a reader zooms in on is only
  // the part they can see past it.
  const cover = useMemo(() => mapCover(view.width, view.height, peek), [view.width, view.height, peek]);
  // The zoom of the list's default view, which zooming in past keeps the
  // list to the map's area. Always the list asked for, whether or not the
  // camera has gone there: the whole list's view when its rows have been
  // seen, else the city's own view.
  const base = viewZoom(defaults.current.get(ranking.list) ?? cityView(route.city), view.width, view.height, listPadding);

  // A reader's move has settled (map/MapView.tsx): zoomed in past the list's
  // default view, the list follows what they can see; back out at it, the
  // whole city again, with the camera left where they put it. What can be
  // seen changing under a still camera only reshapes an area in force.
  const zoneNow = useRef(zone);
  zoneNow.current = zone;
  const baseNow = useRef(base);
  baseNow.current = base;
  const onLook = useCallback((look: MapLook) => {
    if (!look.reader) {
      setZone((z) => reframe(z, look));
      return;
    }
    const next = zoneFor(route.city, look, baseNow.current);
    const h = holding.current;
    if (next) holding.current = NOT_HOLDING;
    else if (zoneNow.current || h.leaving) holding.current = { leaving: route.city, held: null };
    setZone(next);
  }, [route.city]);
  // The note's way out: the whole city, framed as it opened.
  const wholeCity = useCallback(() => {
    holding.current = NOT_HOLDING;
    setZone(null);
  }, []);

  // ---- Moving about ----
  const openPlace = useCallback((place: string) => {
    setHot(null);
    setPeek(false);
    // In the same update as the route, so the preview's panel is the one
    // that grows into the restaurant rather than a new one replacing it.
    hover.cancel();
    go({ place });
  }, [go, hover]);
  const closePlace = useCallback(() => {
    const was = route.place;
    go({ place: null });
    // Back to the row it was opened from, for whoever is using the keyboard.
    if (was) requestAnimationFrame(() => document.querySelector<HTMLElement>(`.row[data-key="${CSS.escape(was)}"]`)?.focus({ preventScroll: true }));
  }, [go, route.place]);
  // Set by a city picked on the landing page, so only that arrival gets the
  // list's entrance (City.css); a direct load or a switch inside a city does not.
  const [fromPick, setFromPick] = useState(false);
  // Kept for the whole stay: taking the class off would start the panel's
  // ordinary entrance over again.
  useEffect(() => {
    if (!inCity) setFromPick(false);
  }, [inCity]);
  const openCity = useCallback((city: string) => {
    setFromPick(true);
    go({ city });
  }, [go]);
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

  useEffect(() => {
    setHot(null);
    hover.cancel();
  }, [route.city, route.sort, route.screen, hover]);

  useEffect(() => {
    const here = [inCity && item && key ? item.name : null, inCity ? scope.name : null].filter(Boolean).join(", ");
    const title = onProfile ? PROFILE_TITLES[route.profile] : here;
    document.title = title ? `${title} | ${BRAND_NAME}` : BRAND_NAME;
  }, [inCity, onProfile, route.profile, item, key, scope.name]);

  const grab = view.phone && (
    <button
      type="button" className="panel-grab" aria-expanded={!peek}
      aria-label={peek ? "Show the list" : "Show more of the map"} onClick={() => setPeek((p) => !p)}
    />
  );
  const lit = inCity ? hot ?? previewed?.entity_key ?? null : preview;
  // The city's averages, as --avg-overall, --avg-taste and so on: what the
  // percentages inside are coloured against (styles/global.css .q). Held
  // clear of 0 and 100, the ends of the scale, so it always has two sides.
  const averages = Object.fromEntries(
    Object.entries(cities.data?.find((c) => c.subreddit === route.city)?.averages ?? {})
      .map(([k, v]) => [`--avg-${k}`, Math.max(5, Math.min(95, v))]),
  );
  const widths = { "--board": `${BOARD}px`, "--place-x": `${layout.placeLeft}px`, "--place": `${layout.place}px`, "--comments": `${layout.comments}px`, ...averages } as CSSProperties;

  return (
    <>
      <div className="map-stage" style={averages as CSSProperties}>
        <MapView
          target={target} padding={padding} pins={pins} extra={pointedPin} dots={dots} hot={lit} selected={key} live={inCity}
          thin={inCity && !searching && !asking && !ownList} theme={theme} cover={cover} onLook={listing && !key ? onLook : undefined}
          onHot={hotPin} onPick={pickPin}
        />
      </div>

      <Home
        cities={cities.data} pool={wall.pool} citiesError={cities.error} active={preview} onActive={setPreview}
        onOpen={openCity} onPlace={(city, place) => go({ city, place })} onSearch={(city, q) => go({ city, q })}
        onAsk={askOn ? askFrom : undefined}
        hidden={inCity || onProfile} theme={theme} onTheme={flipTheme}
      />

      {onProfile && <Profile cities={cities.data} page={route.profile} go={go} themeChoice={themeChoice} onThemeChoice={chooseTheme} />}

      {inCity && (
        <div className={fromPick ? "city from-pick" : "city"} style={widths}>
          {/* A phone has room for one panel: the restaurant takes the list's place. */}
          {!(view.phone && key) && (
            <aside className={`panel board-panel${key ? " away" : ""}${peek ? " peek" : ""}`} aria-label={scope.name}>
              {grab}
              <Leaderboard
                route={route} go={go} scope={scope} facets={facets.current ? facets.data : null} ranking={ranking} search={search} ask={ask} askOn={askOn} onAsk={askFrom}
                inZone={zone !== null} onWholeCity={wholeCity}
                hot={lit} onHot={setHot} onOpen={openPlace} selected={null} hover={hover} theme={theme} onTheme={flipTheme}
                mine={mine} mineView={mineView} own={own} hidden={hidden}
              />
            </aside>
          )}
          {key ? (
            <PlacePanels
              mode="open" entityKey={key} item={item} error={!item ? lone.error : null} columns={layout.columns}
              comments={talking} match={match} onComments={setComments} rowTop={0} viewportHeight={view.height} grab={grab} peek={peek} dev={route.dev}
              onOpen={() => openPlace(key)} onClose={closePlace} onHold={hover.hold} onRelease={hover.leave}
              theme={theme} onTheme={flipTheme}
            />
          ) : previewed && shown && (
            <PlacePanels
              mode="preview" entityKey={previewed.entity_key} item={previewed} error={null} columns={false}
              comments={false} onComments={setComments} rowTop={shown.top} viewportHeight={view.height} dev={route.dev}
              onOpen={() => openPlace(previewed.entity_key)} onClose={hover.cancel} onHold={hover.hold} onRelease={hover.leave}
            />
          )}
          <MapCredit />
          {/* On a desk the corner over the map; a phone has it in the panel's own top row. */}
          <div className="city-profile"><ProfileMenu /></div>
        </div>
      )}
    </>
  );
}
