import { useLayoutEffect, useRef, useState, type MouseEvent } from "react";
import type { City } from "../../api/types";
import type { IconName } from "../../lib/icons";
import type { MineView } from "../../lib/mine";
import type { Theme } from "../../lib/theme";
import { formatRoute, applyPatch, type Route } from "../../state/route";
import { signInHref, type Mine } from "../../state/mine";
import { Brand } from "../Brand";
import { Icon } from "../Icon";
import { Legal } from "../Legal";
import { ThemeButton } from "../ThemeButton";
import { Dropdown, Option } from "../ui/Dropdown";

interface Props {
  route: Route;
  go: (patch: Partial<Route>) => void;
  cities: City[] | null;
  cityName: string;
  mine: Mine;
  mineView: MineView;
  /** Whether Ask is switched on; its page is not offered until it is known to be. */
  askOn: boolean | null;
  onFind: () => void;
  theme: Theme;
  onTheme: () => void;
}

interface Stop {
  id: string;
  icon: IconName;
  label: string;
  to: Partial<Route>;
}

const EXPLORE: Stop = { id: "explore", icon: "compass", label: "Explore", to: { page: "", q: "", ask: "", mine: "" } };
const TRENDING: Stop = { id: "trending", icon: "trend", label: "Trending", to: { page: "trending" } };
const ASK: Stop = { id: "ask", icon: "ask", label: "Ask", to: { page: "ask" } };
const WISHLIST: Stop = { id: "want", icon: "wishlist", label: "Wishlist", to: { mine: "want" } };
const VISITED: Stop = { id: "been", icon: "visited", label: "Visited", to: { mine: "been" } };

/** Where the reader is, of the places the side bar goes. */
function here(route: Route, mineView: MineView): string {
  if (route.screen === "profile") return "profile";
  if (route.page) return route.page;
  if (mineView === "been" || mineView === "want") return mineView;
  return "explore";
}

/** Goes there in the page. A press that asks for a new tab is left to the link. */
const follow = (e: MouseEvent, then: () => void) => {
  if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
  e.preventDefault();
  then();
};

/** A stop as a link, so that it can be opened in a tab of its own. Leaving a
 *  restaurant open would carry it along to a page it was not opened from. */
function useStops({ route, go, mineView }: Pick<Props, "route" | "go" | "mineView">) {
  const at = here(route, mineView);
  const patch = (s: Stop): Partial<Route> => ({
    screen: "city", ...s.to, place: null,
    // Leaving out where they have been is a way of looking at the ranking, kept
    // through the other pages (lib/settings.ts returning does it for their own lists).
    ...(s.id === "explore" && route.mine === "hide" ? { mine: "hide" as const } : {}),
  });
  return { at, href: (s: Stop) => formatRoute(applyPatch(route, patch(s))), go: (s: Stop) => go(patch(s)) };
}

/** The city's name as the head of the side bar has room for it. */
const headName = (name: string, short: string): string => {
  const plain = name.replace(/ City$/, "");
  return plain.length <= 11 ? plain : short;
};

function CityMenu({ route, go, cities, cityName }: Pick<Props, "route" | "go" | "cities" | "cityName">) {
  const short = cities?.find((c) => c.subreddit === route.city)?.short ?? cityName;
  // The narrow bar has room for the short name alone (Shell.css .icons).
  return (
    <Dropdown label={`City: ${cityName}`} className="city-b" button={<><span className="city-w">{headName(cityName, short)}</span><span className="city-s">{short}</span><Icon name="down" size={14} /></>}>
      {() => (cities ?? []).map((c) => (
        <Option key={c.subreddit} chosen={c.subreddit === route.city} onPick={() => go({ screen: "city", city: c.subreddit })}>{c.name}</Option>
      ))}
    </Dropdown>
  );
}

/**
 * The side bar, the same on every page of a city and on the reader's own:
 * the city, the search, the pages, and the reader's lists. The mark behind
 * the page that is open slides to the next.
 */
export function Sidebar(props: Props) {
  const { route, go, cities, cityName, mine, askOn, onFind, theme, onTheme } = props;
  const stops = useStops(props);
  const nav = useRef<HTMLElement>(null);
  const [y, setY] = useState<number | null>(null);
  const signedIn = !!mine.me?.email;
  useLayoutEffect(() => {
    const el = nav.current?.querySelector<HTMLElement>('[aria-current="page"]');
    setY(el ? el.offsetTop : null);
  }, [stops.at, askOn, signedIn]);

  const stop = (s: Stop) => (
    <a
      key={s.id} className="nav" href={stops.href(s)} aria-current={stops.at === s.id ? "page" : undefined} aria-label={s.label}
      onClick={(e) => follow(e, () => stops.go(s))}
    >
      <span className="nav-i"><Icon name={s.icon} size={19} stroke={1.9} /></span><span className="nav-w">{s.label}</span>
    </a>
  );
  return (
    <aside className="side">
      <div className="side-top">
        <a className="logo wordmark" href="/" aria-label="forktheory, all cities" onClick={(e) => follow(e, () => go({ screen: "home" }))}>
          <span className="logo-w"><Brand /></span>
          <span className="logo-k" aria-hidden="true"><Icon name="fork" size={22} /></span>
        </a>
        <CityMenu route={route} go={go} cities={cities} cityName={cityName} />
      </div>
      <button type="button" className="find" onClick={onFind} aria-label="Search" aria-keyshortcuts="/"><Icon name="search" size={17} /><span>Search</span></button>
      <nav className="navs" aria-label="Main" ref={nav}>
        <span className={y === null ? "nav-on" : "nav-on on"} aria-hidden="true" style={y === null ? undefined : { transform: `translateY(${y}px)` }} />
        {stop(EXPLORE)}
        {stop(TRENDING)}
        {askOn && stop(ASK)}
        {signedIn && <p className="nav-head">Your places</p>}
        {signedIn && stop(VISITED)}
        {signedIn && stop(WISHLIST)}
      </nav>
      <Legal />
      <div className="side-foot">
        <Me route={route} go={go} mine={mine} at={stops.at} />
        <ThemeButton theme={theme} onFlip={onTheme} />
      </div>
    </aside>
  );
}

/** The reader's own page, or the way in for one who is not signed in. Nothing
 *  where the site has no sign-in, since there is then no page to have. */
function Me({ route, go, mine, at }: Pick<Props, "route" | "go" | "mine"> & { at: string }) {
  if (!mine.me?.sign_in) return <span className="me-none" />;
  if (!mine.me.email) {
    return (
      <a className="nav me" href={signInHref()} aria-label="Sign in"><span className="nav-i"><Icon name="user" size={19} stroke={1.9} /></span><span className="nav-w">Sign in</span></a>
    );
  }
  const to: Partial<Route> = { screen: "profile", profile: "visited" };
  return (
    <a
      className="nav me" href={formatRoute(applyPatch(route, to))} aria-label="Profile" aria-current={at === "profile" ? "page" : undefined}
      onClick={(e) => follow(e, () => go(to))}
    >
      <span className="me-face" aria-hidden="true">{mine.me.email[0].toUpperCase()}</span><span className="nav-w">Profile</span>
    </a>
  );
}

/** The same on a phone: the city and the search along the top, the pages
 *  along the foot, where a thumb is. */
export function PhoneBars(props: Props) {
  const { route, go, cities, cityName, mine, askOn, onFind, theme, onTheme } = props;
  const stops = useStops(props);
  const signedIn = !!mine.me?.email;
  const foot = [EXPLORE, TRENDING, ...(askOn ? [ASK] : []), ...(signedIn ? [VISITED, WISHLIST] : [])];
  return (
    <>
      <header className="top-bar">
        <a className="logo wordmark" href="/" aria-label="forktheory, all cities" onClick={(e) => follow(e, () => go({ screen: "home" }))}><Brand /></a>
        <CityMenu route={route} go={go} cities={cities} cityName={cityName} />
        <span className="top-end">
          <button type="button" className="icon-btn" aria-label="Search" onClick={onFind}><Icon name="search" size={19} /></button>
          <ThemeButton theme={theme} onFlip={onTheme} />
          <Me route={route} go={go} mine={mine} at={stops.at} />
        </span>
      </header>
      <nav className="foot-bar" aria-label="Main">
        {foot.map((s) => (
          <a key={s.id} href={stops.href(s)} aria-current={stops.at === s.id ? "page" : undefined} onClick={(e) => follow(e, () => stops.go(s))}>
            <Icon name={s.icon} size={21} stroke={1.9} /><span>{s.label}</span>
          </a>
        ))}
      </nav>
    </>
  );
}
