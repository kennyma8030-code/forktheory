import { useEffect, useRef } from "react";
import type { Facets, HoodGroup, LedgerItem } from "../../api/types";
import type { Ranking } from "../../hooks/useRanking";
import { useNear } from "../../hooks/useAhead";
import { useReveal } from "../../hooks/useReveal";
import { useViewport } from "../../hooks/useViewport";
import { cuisineKind } from "../../lib/cuisine";
import { SORTS, WHOLE_SORTS, shareOf, sortOf } from "../../lib/sorts";
import { filterCount, type Route } from "../../state/route";
import type { Above } from "../../lib/settings";
import { setSettings, useSettings } from "../../state/settings";
import { Icon } from "../Icon";
import { Count } from "../ui/Count";
import { Dropdown, Option } from "../ui/Dropdown";
import { Food } from "../ui/Food";
import { Glide } from "../ui/Glide";
import { Pane } from "../ui/Pane";
import { CuisineRail } from "./CuisineRail";
import { Filters, NOTHING } from "./Filters";
import { CardSkeletons, PlaceCard } from "./PlaceCard";

interface Props {
  route: Route;
  go: (patch: Partial<Route>) => void;
  facets: Facets | null;
  /** The city's neighborhoods, under their boroughs. Empty where it has none to offer. */
  hoods: HoodGroup[];
  ranking: Ranking;
  /** The list is kept to part of the map, which this gives up. */
  inZone: boolean;
  onWholeCity: () => void;
  hot: string | null;
  onHot: (key: string | null) => void;
  selected: string | null;
  onOpen: (key: string) => void;
  signedIn: boolean;
  /** Places the ranking leaves out: where the reader has been, if they asked. */
  hidden: Set<string>;
}

/** A page's worth of cards arrives one after another; from there on they are
 *  below the fold and simply there. */
const TURNS = 6;

/**
 * A city's ranking: which one and how many it holds, the cuisines, what else
 * narrows it, and the restaurants. The cards are the map's pins: both are
 * drawn from the same rows, in the same order.
 */
export function ListPane({ route, go, facets, hoods, ranking, inZone, onWholeCity, hot, onHot, selected, onOpen, signedIn, hidden }: Props) {
  const sort = sortOf(route.sort);
  const { items, total, loading, error, current, hasMore, loadingMore, moreError, loadMore } = ranking;
  const box = useRef<HTMLDivElement | null>(null);

  // The next page is asked for as the reader nears the end: a mark under the
  // last card, watched from two screens off. Watched afresh after every page,
  // so one too short to push the mark out of view asks for the next too. A
  // failed page waits for the reader to ask again, or it would retry in a loop.
  const mark = useRef<HTMLLIElement>(null);
  const more = useRef(loadMore);
  more.current = loadMore;
  const waiting = current && hasMore && !loadingMore && !moreError;
  useEffect(() => {
    const el = mark.current;
    if (!el || !waiting) return;
    const seen = new IntersectionObserver((es) => es.some((e) => e.isIntersecting) && more.current(), { root: box.current, rootMargin: "1200px 0px" });
    seen.observe(el);
    return () => seen.disconnect();
  }, [waiting, items.length]);

  // Another list starts from its top. Named by its first rows, so the scroll
  // moves when the new list is there and not while the last one is still up.
  const first = ranking.lead[0]?.entity_key;
  const shown = current ? `${ranking.list}|${inZone}` : null;
  const was = useRef(shown);
  useEffect(() => {
    if (!shown || was.current === shown) return;
    if (was.current !== null) box.current?.scrollTo({ top: 0 });
    was.current = shown;
  }, [shown, first]);

  useReveal(box, selected);
  const near = useNear(route);

  const filtered = filterCount(route) > 0;
  // All that stands over the restaurants would leave a phone no room for them,
  // so there it folds away a part at a time and stays as the reader leaves
  // it: first the bubbles, then the rest and the search bar with it (App.tsx).
  const { phone } = useViewport();
  const kept = useSettings().above;
  const above = phone ? kept : 2;
  // Something is on that is folded out of sight.
  const held = filterCount(above > 0 ? { ...route, cuisine: "" } : route) > 0;
  const clear = (
    <button
      type="button" className={filtered ? "reset on" : "reset"} aria-label="Clear filters" data-tip="Clear filters" tabIndex={filtered ? 0 : -1}
      onClick={() => go(NOTHING)}
    >
      <Icon name="close" size={15} />
    </button>
  );
  const head = (
    <>
      <div className={above > 0 ? "fold folds on" : "fold folds"}>
        <div>
          <div className="head-top">
            <Dropdown
              label={`Ranking: ${sort.label}`} className="title ranks" menuClass="sorts tall"
              button={<><h1>{sort.label}</h1><Icon name="down" size={20} /></>}
            >
              {() => SORTS.flatMap((s, i) => [
                i === WHOLE_SORTS ? <span key="sep" className="dd-sep" /> : null,
                <Option key={s.id} icon={s.icon} chosen={s.id === route.sort} onPick={() => go({ sort: s.id })} near={near({ sort: s.id })}>{s.label}</Option>,
              ])}
            </Dropdown>
            {/* What acts on the whole list stands with its count, and not among the filters, where it could be left a row to itself. */}
            <div className="head-end">
              {!phone && clear}
              {signedIn && (
                <button
                  type="button" className="reset on eye" aria-pressed={route.mine === "hide"} aria-label="Hide visited"
                  data-tip={route.mine === "hide" ? "Show visited" : "Hide visited"} onClick={() => go({ mine: route.mine === "hide" ? "" : "hide" })}
                >
                  <Icon name="eyeoff" size={17} />
                </button>
              )}
              {(items.length > 0 || current) && !error && <Count n={total} />}
            </div>
          </div>
          <CuisineRail cuisines={facets?.cuisines ?? null} value={route.cuisine} onPick={(cuisine) => go({ cuisine })} near={(cuisine) => near({ cuisine })} />
        </div>
      </div>
      {/* A phone's title has no room beside it for a way to clear the filters. */}
      {phone && (
        <div className="narrows-h">
          <Fold up to={above - 1} label={above === 2 ? "Hide the filters" : "Hide all but the restaurants"} />
          <Fold to={above + 1} held={held} label={`${above === 1 ? "Show the filters" : "Show the search and cuisines"}${held ? ", some are on" : ""}`} />
          {clear}
        </div>
      )}
      <div className={above === 2 ? "fold folds on" : "fold folds"}>
        <div><Filters route={route} go={go} near={near} facets={facets} hoods={hoods} /></div>
      </div>
    </>
  );

  return (
    <Pane className="p-list" label={sort.label} head={head} box={box}>
      {error ? (
        <div className="empty" role="alert">
          <h2>This list could not be loaded</h2>
          <p>{error}</p>
          <button type="button" className="btn" onClick={ranking.retry}>Try again</button>
        </div>
      ) : current && items.length === 0 ? (
        <div className="empty">
          <Food kind={route.cuisine ? cuisineKind(route.cuisine) : "plate"} size={56} />
          <h2>No match</h2>
          {filtered && <button type="button" className="btn" onClick={() => go(NOTHING)}>Clear filters</button>}
          {inZone && <button type="button" className="btn" onClick={onWholeCity}>Whole city</button>}
        </div>
      ) : (
        <Glide by={ranking.lead.map((i) => i.entity_key).join("|")} className="cards" busy={!current && items.length > 0}>
          {items.map((item, n) => !hidden.has(item.entity_key) && (
            <Row key={item.entity_key} item={item} n={n} of={sort.of} open={selected === item.entity_key} hot={hot === item.entity_key} onOpen={onOpen} onHot={onHot} />
          ))}
          {items.length === 0 && loading && <CardSkeletons />}
          {hasMore && !moreError && <li ref={mark} className="list-end" aria-hidden="true"><span className="skel" /></li>}
          {moreError && (
            <li className="none">
              The rest could not be loaded. <button type="button" className="textlink" onClick={loadMore}>Try again</button>
            </li>
          )}
        </Glide>
      )}
    </Pane>
  );
}

/** One of the two arrows that show less or more over the restaurants. Where
 *  there is no less or no more to show it makes way for the other. */
function Fold({ up = false, to, held = false, label }: { up?: boolean; to: number; held?: boolean; label: string }) {
  const none = to < 0 || to > 2;
  return (
    <button
      type="button" className={["folder", up ? "up" : "", none ? "none" : "", held ? "held" : ""].filter(Boolean).join(" ")}
      aria-label={label} disabled={none} onClick={() => setSettings({ above: to as Above })}
    >
      <Icon name="downs" size={16} />
    </button>
  );
}

const NO_PLACE = new WeakMap<LedgerItem, Parameters<typeof PlaceCard>[0]["place"]>();
/** The item as a card takes it, made once an item, so that the card's memo holds. */
function keepable(item: LedgerItem) {
  let p = NO_PLACE.get(item);
  if (!p) NO_PLACE.set(item, (p = { entity_key: item.entity_key, name: item.name, cuisine: item.cuisine, location: item.location ?? null, pct: shareOf(item) }));
  return p;
}
const SCORES = new WeakMap<LedgerItem, NonNullable<Parameters<typeof PlaceCard>[0]["score"]>>();

function Row({ item, n, of, open, hot, onOpen, onHot }: {
  item: LedgerItem; n: number; of: ReturnType<typeof sortOf>["of"]; open: boolean; hot: boolean; onOpen: (key: string) => void; onHot: (key: string | null) => void;
}) {
  let score = of === "overall" ? undefined : SCORES.get(item);
  if (of !== "overall" && score?.of !== of) SCORES.set(item, (score = { pct: shareOf(item, of), of }));
  return (
    <PlaceCard
      place={keepable(item)} area={item.neighborhood ?? item.borough} score={score} price={item.price_tier} why={item.brief}
      turn={n < TURNS ? n : 0} open={open} hot={hot} onOpen={onOpen} onHot={onHot}
    />
  );
}
