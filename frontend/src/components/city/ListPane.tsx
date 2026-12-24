import { useEffect, useRef } from "react";
import type { Facets, HoodGroup, LedgerItem, Need } from "../../api/types";
import type { Ranking } from "../../hooks/useRanking";
import { useReveal } from "../../hooks/useReveal";
import { cuisineKind } from "../../lib/cuisine";
import type { IconName } from "../../lib/icons";
import type { MineView } from "../../lib/mine";
import { SORTS, WHOLE_SORTS, shareOf, sortOf } from "../../lib/sorts";
import { NEEDS } from "../../state/filters";
import { filterCount, flawLabel, needLabel, toggle, type Route } from "../../state/route";
import { Icon } from "../Icon";
import { Count } from "../ui/Count";
import { Dropdown, Option } from "../ui/Dropdown";
import { Food } from "../ui/Food";
import { Glide } from "../ui/Glide";
import { Pane } from "../ui/Pane";
import { CuisineRail } from "./CuisineRail";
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

const NEED_ICON: Record<Need, IconName> = { value: "wallet", atmosphere: "sunrise", service: "heart", wait: "clock" };
const NOTHING: Partial<Route> = { topic: "", cuisine: "", borough: "", hood: "", needs: [], flaws: [] };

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

  const filtered = filterCount(route) > 0;
  const area = route.hood || route.borough;
  const areaWord = hoods.length ? "Neighborhood" : "Area";
  const boroughs = facets?.boroughs ?? [];
  // Every borough is offered, under its neighborhoods' heading or by itself.
  const loose = boroughs.filter((b) => !hoods.some((g) => g.area === b.name));
  const good = route.needs.length > 1 ? `Good for ${route.needs.length}` : route.needs.length ? needLabel(route.needs[0]) : "";

  const head = (
    <>
      <div className="head-top">
        <Dropdown
          label={`Ranking: ${sort.label}`} className="title ranks" menuClass="sorts tall"
          button={<><h1>{sort.label}</h1><Icon name="down" size={20} /></>}
        >
          {() => SORTS.flatMap((s, i) => [
            i === WHOLE_SORTS ? <span key="sep" className="dd-sep" /> : null,
            <Option key={s.id} icon={s.icon} chosen={s.id === route.sort} onPick={() => go({ sort: s.id })}>{s.label}</Option>,
          ])}
        </Dropdown>
        {(items.length > 0 || current) && !error && <Count n={total} />}
      </div>
      <CuisineRail cuisines={facets?.cuisines ?? null} value={route.cuisine} onPick={(cuisine) => go({ cuisine })} />
      <div className="tools">
        <Dropdown
          label={areaWord} className={area ? "chip on" : "chip"} find={hoods.length ? "Find a neighborhood" : undefined}
          button={<><span>{area || areaWord}</span><Icon name="down" size={14} /></>}
        >
          {(typed) => {
            const has = (name: string) => name.toLowerCase().includes(typed);
            const groups = hoods.map((g) => ({ ...g, hoods: g.hoods.filter((h) => has(h.name) || has(g.area)) })).filter((g) => g.hoods.length);
            const wide = loose.filter((b) => has(b.name));
            return (
              <>
                {!typed && <Option chosen={!area} onPick={() => go({ hood: "", borough: "" })}>Any</Option>}
                {groups.map((g) => (
                  <div key={g.area} className="dd-group">
                    {g.area && <Option className="head" chosen={route.borough === g.area} onPick={() => go({ borough: g.area })}>{g.area}</Option>}
                    {g.hoods.map((h) => <Option key={h.name} chosen={route.hood === h.name} onPick={() => go({ hood: h.name })}>{h.name}</Option>)}
                  </div>
                ))}
                {wide.map((b) => <Option key={b.name} chosen={route.borough === b.name} onPick={() => go({ borough: b.name })}>{b.name}</Option>)}
                {!groups.length && !wide.length && <p className="dd-none">{typed || facets ? "No match" : "Loading"}</p>}
              </>
            );
          }}
        </Dropdown>
        <Dropdown label="Good for" className={good ? "chip on" : "chip"} button={<><span>{good || "Good for"}</span><Icon name="down" size={14} /></>}>
          {() => NEEDS.map((n) => (
            <Option key={n.k} many icon={NEED_ICON[n.k]} chosen={route.needs.includes(n.k)} onPick={() => go({ needs: toggle<Need>(route.needs, n.k) })}>{n.label}</Option>
          ))}
        </Dropdown>
        {/* A link can still name a topic or a complaint. It is said, so that it can be taken off. */}
        {route.topic && <Told label={route.topic} onDrop={() => go({ topic: "" })} />}
        {route.flaws.map((f) => <Told key={f} label={flawLabel(f)} onDrop={() => go({ flaws: route.flaws.filter((x) => x !== f) })} />)}
        {signedIn && <HideVisited view={route.mine} onChange={(mine) => go({ mine })} />}
        <button
          type="button" className={filtered ? "reset on" : "reset"} aria-label="Clear filters" data-tip="Clear filters" tabIndex={filtered ? 0 : -1}
          onClick={() => go(NOTHING)}
        >
          <Icon name="close" size={15} />
        </button>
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
          {/* A place left out keeps its number: the rank is the city's, and
              the gap says something was passed over. */}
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
      place={keepable(item)} rank={n + 1} area={item.neighborhood ?? item.borough} score={score} price={item.price_tier} why={item.brief}
      turn={n < TURNS ? n : 0} open={open} hot={hot} onOpen={onOpen} onHot={onHot}
    />
  );
}

function Told({ label, onDrop }: { label: string; onDrop: () => void }) {
  return (
    <button type="button" className="chip on told-chip" aria-label={`Remove ${label}`} onClick={onDrop}><span>{label}</span><Icon name="close" size={13} /></button>
  );
}

function HideVisited({ view, onChange }: { view: MineView; onChange: (v: MineView) => void }) {
  const on = view === "hide", word = on ? "Show visited" : "Hide visited";
  return (
    <button type="button" className="chip eye" aria-pressed={on} aria-label="Hide visited" data-tip={word} onClick={() => onChange(on ? "" : "hide")}>
      <Icon name="eyeoff" size={16} />
    </button>
  );
}
