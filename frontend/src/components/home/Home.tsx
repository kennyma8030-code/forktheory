import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { City } from "../../api/types";
import type { WallCard } from "../../lib/wall";
import { TAGLINE } from "../../brand";
import { Brand } from "../Brand";
import { cityLineup, type LineupCity } from "../../lib/cities";
import { countWord } from "../../lib/format";
import { stepIndex, wheelGestures } from "../../lib/gesture";
import { calm } from "../../lib/motion";
import type { Theme } from "../../lib/theme";
import { Icon } from "../Icon";
import { Legal } from "../Legal";
import { MapCredit } from "../MapCredit";
import { Search, type Scope } from "../Search";
import { ThemeButton } from "../ThemeButton";
import { ProfileMenu } from "../ProfileMenu";
import { Wall } from "./Wall";
import "./Home.css";

interface Props {
  cities: City[] | null;
  /** The wall's cards (hooks/useWall.ts), read by App so it can tell when they have answered. */
  pool: WallCard[];
  citiesError: string | null;
  /** The city highlighted in the list, which the map behind is showing. */
  active: string;
  onActive: (subreddit: string) => void;
  onOpen: (subreddit: string) => void;
  onPlace: (subreddit: string, key: string) => void;
  onSearch: (subreddit: string, query: string) => void;
  /** Absent while Ask is switched off: the box then only searches. */
  onAsk?: (subreddit: string, question: string) => void;
  /** True while a city is open: the page fades out and stops taking part. */
  hidden: boolean;
  theme: Theme;
  onTheme: () => void;
}

// Real searches of both kinds: a topic lists the places people bring up
// under it, a name opens that restaurant.
const HINTS = ["omakase", "Katz's Delicatessen", "date night", "birria tacos", "tasting menu"];

// How much of the hero has to scroll away for its exit to be complete. The
// title is gone well before the next screen has fully arrived.
const EXIT_AT = 0.55;
// How long after a wheel, touch, key or press a scroll still counts as the reader's.
const USER_SCROLL_MS = 1500;
// How far a finger has to travel to be a swipe rather than a tap.
const SWIPE_PX = 40;

/**
 * The landing page: the title and search over a wall of drifting cards,
 * then, one screen down, the cities over the map.
 *
 * Scrolling drives the hero's exit. `--p` runs from 0 to 1 as it leaves and
 * back again on the way up, and every layer's lift, fade and blur is
 * computed from it in CSS, so the exit reverses exactly. A small scroll
 * commits: once the reader has moved the page anywhere between the two
 * screens it is carried the rest of the way in the direction it was moving.
 *
 * On the cities the page holds still and a scroll steps the highlight
 * instead: one city per gesture, down the list and back up it, with the map
 * following as it does on hover. Up from the first city leaves
 * for the title; down from the last does nothing.
 *
 * The cities are the whole lineup (lib/cities.ts), not only the ones with a
 * board: a city the API does not list is named, and choosing it says it is
 * coming soon instead of opening a board that is not there.
 */
export function Home({ cities, pool, citiesError, active, onActive, onOpen, onPlace, onSearch, onAsk, hidden, theme, onTheme }: Props) {
  const root = useRef<HTMLDivElement>(null);
  const hero = useRef<HTMLElement>(null);
  const list = useRef<HTMLElement>(null);
  // Where the page was scrolled to, read before it is taken out of the flow.
  const lastY = useRef(0);
  const wasHidden = useRef(hidden);
  const lineup = useMemo(() => (cities ? cityLineup(cities) : null), [cities]);

  // The coming-soon city last chosen, whose note is showing, and how many
  // times it has been chosen. Moving on to another city puts the note away.
  // The city just chosen, for the small settle animation while the page fades
  // out (Home.css). Cleared when the landing page comes back.
  const [picked, setPicked] = useState<string | null>(null);
  const [soon, setSoon] = useState<{ city: string; presses: number } | null>(null);
  useEffect(() => setSoon((s) => (s?.city === active ? s : null)), [active]);
  const soonCity = lineup?.find((c) => c.subreddit === soon?.city && !c.board) ?? null;

  // A city with a board opens; one without only says it is coming.
  const choose = (c: LineupCity) => {
    if (c.board) {
      setPicked(c.subreddit);
      onOpen(c.subreddit);
      return;
    }
    onActive(c.subreddit);
    setSoon((s) => ({ city: c.subreddit, presses: s?.city === c.subreddit ? s.presses + 1 : 1 }));
  };

  useEffect(() => {
    if (!hidden) setPicked(null);
  }, [hidden]);

  // What the listeners below read: always the latest, without re-attaching them.
  const now = useRef({ lineup, active, onActive, choose });
  now.current = { lineup, active, onActive, choose };

  useEffect(() => {
    if (hidden) return;
    const el = root.current;
    const still = calm();
    const wheel = wheelGestures();
    let raf = 0;
    let settle = 0;
    let auto = false;
    let lastQ: number | undefined;
    let heading: 1 | -1 = 1;
    // When the reader last did something that scrolls. The page also moves
    // on its own (a layout shift as fonts and the map arrive, the browser
    // restoring a position), and none of that may carry it anywhere.
    let userAt = -Infinity;
    let pressed = false;
    let touchY: number | null = null;
    const byUser = () => performance.now() - userAt < USER_SCROLL_MS;
    const touched = () => { userAt = performance.now(); };

    const between = (q: number) => q > 0.02 && q < 0.98;
    const progress = () => (hero.current ? Math.max(0, Math.min(1, window.scrollY / hero.current.offsetHeight)) : 0);
    // The carried scroll is over once scrolling has been quiet for a moment.
    // If it was cut short and the page rests between the two screens, it is
    // carried on; never while a scrollbar is held, and never before the
    // reader has scrolled at all.
    const rest = () => {
      auto = false;
      if (!still && !pressed && userAt > -Infinity && between(progress())) carry(heading);
    };
    const carry = (to: 1 | -1) => {
      auto = true;
      // Armed here too: a carry to where the page already is scrolls nothing,
      // and would otherwise never be seen to end.
      window.clearTimeout(settle);
      settle = window.setTimeout(rest, 400);
      (to > 0 ? list.current : hero.current)?.scrollIntoView({ behavior: still ? "auto" : "smooth", block: "start" });
    };

    const update = () => {
      raf = 0;
      if (!el || !hero.current || !list.current) return;
      lastY.current = window.scrollY;
      if (still) return;
      const q = progress();
      if (lastQ !== undefined && q !== lastQ) heading = q > lastQ ? 1 : -1;
      if (!auto && byUser() && lastQ !== undefined && q !== lastQ && between(q)) carry(heading);
      lastQ = q;
      el.style.setProperty("--p", Math.min(1, q / EXIT_AT).toFixed(4));
    };
    const onScroll = () => {
      if (!raf) raf = requestAnimationFrame(update);
      window.clearTimeout(settle);
      settle = window.setTimeout(rest, 160);
    };

    // ---- On the cities, a scroll steps through them instead of moving the page ----

    // Only while the whole screen of cities is in view. Where it is taller
    // than the window (a short one, or a phone with many cities stacked over
    // the card) the page has to scroll to be read, so it scrolls as usual.
    const stepping = () => {
      const h = hero.current;
      const c = list.current;
      return !!h && !!c && window.scrollY >= h.offsetHeight - 2 && c.offsetHeight <= window.innerHeight + 1;
    };
    const index = () => (now.current.lineup ?? []).findIndex((c) => c.subreddit === now.current.active);
    const step = (dir: 1 | -1) => {
      const all = now.current.lineup ?? [];
      const next = all[stepIndex(index(), dir, all.length)];
      if (next && next.subreddit !== now.current.active) now.current.onActive(next.subreddit);
    };
    // Up from the first city is the way back to the title.
    const stepOrLeave = (dir: 1 | -1) => (dir < 0 && index() <= 0 ? carry(-1) : step(dir));

    const onWheel = (e: WheelEvent) => {
      touched();
      if (e.ctrlKey) return;                 // a pinch-zoom, not a scroll
      const fresh = wheel.fresh(performance.now());
      if (auto) {
        // Coasting must neither cut a carry short nor step a city on arrival.
        e.preventDefault();
        wheel.spend();
        return;
      }
      if (!stepping()) {
        wheel.spend();
        return;
      }
      if (!fresh) {
        e.preventDefault();
        return;
      }
      const dir = e.deltaY > 0 ? 1 : e.deltaY < 0 ? -1 : 0;
      // Up from the first city is left to the page, which scrolls back to the hero.
      if (!dir || (dir < 0 && index() <= 0)) return;
      e.preventDefault();
      wheel.spend();
      step(dir);
    };

    const onKey = (e: KeyboardEvent) => {
      touched();
      if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
      const target = e.target as HTMLElement;
      if (target.closest?.("input, textarea, select, [contenteditable]") || !stepping()) return;
      const dir = e.key === "ArrowDown" || e.key === "PageDown" ? 1 : e.key === "ArrowUp" || e.key === "PageUp" ? -1 : 0;
      if (dir) {
        e.preventDefault();
        const onName = !!target.closest?.(".city-name");
        stepOrLeave(dir);
        // Focus follows the highlight when it was on a name, so the two never part.
        if (onName) requestAnimationFrame(() => el?.querySelector<HTMLElement>('.city-name[aria-pressed="true"]')?.focus());
      } else if (e.key === "Enter" && !target.closest?.("button, a")) {
        const city = now.current.lineup?.find((c) => c.subreddit === now.current.active);
        if (!city) return;
        e.preventDefault();
        now.current.choose(city);
      }
    };

    const onTouchStart = (e: TouchEvent) => {
      touched();
      touchY = stepping() && e.touches.length === 1 ? e.touches[0].clientY : null;
    };
    const onTouchMove = (e: TouchEvent) => {
      touched();
      if (touchY != null && e.cancelable) e.preventDefault();
    };
    const onTouchEnd = (e: TouchEvent) => {
      if (touchY == null) return;
      const dy = e.changedTouches[0].clientY - touchY;
      touchY = null;
      // A finger moving up is a scroll down. Less than this is a tap.
      if (Math.abs(dy) >= SWIPE_PX) stepOrLeave(dy < 0 ? 1 : -1);
    };
    const onDown = () => { pressed = true; touched(); };
    const onUp = () => { pressed = false; };

    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("wheel", onWheel, { passive: false });
    window.addEventListener("touchstart", onTouchStart, { passive: true });
    window.addEventListener("touchmove", onTouchMove, { passive: false });
    window.addEventListener("touchend", onTouchEnd, { passive: true });
    window.addEventListener("pointerdown", onDown, { passive: true });
    window.addEventListener("pointerup", onUp, { passive: true });
    document.addEventListener("keydown", onKey);
    update();
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("wheel", onWheel);
      window.removeEventListener("touchstart", onTouchStart);
      window.removeEventListener("touchmove", onTouchMove);
      window.removeEventListener("touchend", onTouchEnd);
      window.removeEventListener("pointerdown", onDown);
      window.removeEventListener("pointerup", onUp);
      document.removeEventListener("keydown", onKey);
      if (raf) cancelAnimationFrame(raf);
      window.clearTimeout(settle);
    };
  }, [hidden]);

  // Opening a city takes this page out of the flow, which would snap it back
  // to its top mid-fade; pinning it where it was scrolled to lets it fade in
  // place. Coming back lands on the cities, where the reader left from. A
  // fresh load starts at the title, whatever position the browser remembers.
  const loaded = useRef(false);
  useLayoutEffect(() => {
    const el = root.current;
    if (!el) return;
    if (hidden) {
      el.style.top = `${-lastY.current}px`;
      el.setAttribute("inert", "");
    } else {
      el.style.top = "";
      el.removeAttribute("inert");
      if (wasHidden.current && hero.current) {
        window.scrollTo(0, hero.current.offsetHeight);
        // With reduced motion nothing follows the scroll, so the hero is left as it is.
        if (!calm()) el.style.setProperty("--p", "1");
      } else if (!loaded.current) {
        window.history.scrollRestoration = "manual";
        window.scrollTo(0, 0);
      }
    }
    loaded.current = true;
    wasHidden.current = hidden;
  }, [hidden]);

  const scopes: Scope[] = useMemo(
    () => (cities ?? []).map((c) => ({ subreddit: c.subreddit, name: c.name, short: c.short })),
    [cities],
  );

  return (
    <div className={hidden ? "home gone" : "home"} ref={root} aria-hidden={hidden}>
      <div className="hero-veil" aria-hidden="true" />
      <section className="hero" ref={hero}>
        <Wall pool={pool} />
        <div className="hero-bar bar-tools">
          <ThemeButton theme={theme} onFlip={onTheme} />
          <ProfileMenu />
        </div>
        <div className="hero-front">
          <div className="hero-block">
            <h1 className="hero-title">
              <Brand />
            </h1>
            <p className="hero-tag">{TAGLINE}</p>
            <div className="hero-search">
              {scopes.length > 0 && (
                <Search
                  scopes={scopes} label="Search a restaurant, dish or neighborhood" hints={HINTS}
                  onPlace={onPlace} onSearch={onSearch} onAsk={onAsk}
                />
              )}
            </div>
          </div>
        </div>
        <button
          type="button" className="hero-cue"
          onClick={() => list.current?.scrollIntoView({ behavior: calm() ? "auto" : "smooth", block: "start" })}
        >
          Pick a city
          <Icon name="down" size={16} className="bob" />
        </button>
        <Legal />
      </section>

      <section className="cities" ref={list} aria-label="Cities">
        <div className="cities-bar">
          <span className="wordmark"><Brand /></span>
          <span className="bar-tools">
            <ThemeButton theme={theme} onFlip={onTheme} />
            <ProfileMenu />
          </span>
        </div>
        <div className={picked ? "cities-list picked" : "cities-list"}>
          <p className="cities-kicker">
            {lineup ? `${countWord(lineup.length)} ${lineup.length === 1 ? "city" : "cities"}` : "Cities"}
          </p>
          {lineup?.map((c) => {
            const on = c.subreddit === active;
            const note = `soon-${c.subreddit}`;
            return (
              <div key={c.subreddit} className={c.subreddit === picked ? "city-row picked" : "city-row"}>
                <button
                  type="button" className="city-name" aria-pressed={on} aria-describedby={c.board ? undefined : note}
                  onMouseEnter={() => onActive(c.subreddit)} onFocus={() => onActive(c.subreddit)}
                  onClick={() => choose(c)}
                >
                  {c.name}
                  {/* A city without a board has no arrow; it gets its note instead, once chosen. */}
                  {c.board && <Icon name="arrow" size={36} stroke={2.4} />}
                </button>
                {/* A city without a board always says so to a screen reader,
                    as the button's description; the eye sees the same note
                    once the city is chosen. */}
                {!c.board && (
                  <span id={note} className={soonCity?.subreddit === c.subreddit ? "city-soon pop" : "sr"}>Coming soon</span>
                )}
              </div>
            );
          })}
          {/* Said politely each time a city without a board is chosen. A
              repeat press changes the text by a trailing no-break space, so
              it is announced again rather than taken as no change. */}
          <p className="sr" aria-live="polite">
            {soonCity && soon
              ? `${soonCity.name} is coming soon. Its leaderboard has not been added yet.${soon.presses % 2 ? "" : "\u00A0"}`
              : ""}
          </p>
          {!cities && !citiesError && [0, 1, 2].map((i) => <span key={i} className="city-name skel" aria-hidden="true">&nbsp;</span>)}
          {citiesError && (
            <p className="cities-err" role="alert">
              The cities could not be loaded: {citiesError}{" "}
              <button type="button" className="textlink" onClick={() => window.location.reload()}>Try again</button>
            </p>
          )}
        </div>

        <MapCredit />
      </section>
    </div>
  );
}
