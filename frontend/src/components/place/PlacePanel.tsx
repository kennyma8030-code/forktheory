import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from "react";
import { api, readAhead } from "../../api/client";
import type { LedgerItem, RatedKey, RestaurantDetail } from "../../api/types";
import { allowed } from "../../hooks/useAhead";
import { useFetch } from "../../hooks/useFetch";
import { plural } from "../../lib/format";
import { EASE, calm } from "../../lib/motion";
import { people } from "../../lib/rating";
import { shareOf } from "../../lib/sorts";
import { currentCity } from "../../state/city";
import { Icon } from "../Icon";
import { Saves, type Keepable } from "../ui/Saves";
import { Score } from "../ui/Score";
import { Scroller } from "../ui/Scroller";
import { Tabs } from "../ui/Tabs";
import { About } from "./About";
import { Comments, commentsPath, type Look, type MatchView, type OrderId } from "./Comments";
import { Similar } from "./Similar";
import { Yours } from "./Yours";
import "./Place.css";

interface Props {
  entityKey: string;
  /** Its row of the list; null until it has come. */
  item: LedgerItem | null;
  /** Everything else about it; null until it has come. */
  detail: RestaurantDetail | null;
  error: string | null;
  /** Asks for the row again after an error. */
  onRetry?: () => void;
  /** The open restaurant as a search found it: the comments its count counted. */
  match: MatchView | null;
  /** The next or the one before in the list it was opened from; absent where there is none. */
  onStep?: (by: 1 | -1) => void;
  onClose: () => void;
  /** Opens another restaurant in its place. */
  onOpen: (key: string) => void;
  /** ?dev=1: each comment can show what was extracted from it. */
  dev: boolean;
}

type Tab = "about" | "comments";
const TABS = [{ id: "about", label: "About" }, { id: "comments", label: "Comments" }] as const;
/** Scrolled this far, the name has left the panel and the bar says it instead. */
const PAST = 56;

/**
 * One restaurant, docked beside the list it was opened from. The bar along
 * its top stays: the way to the next one, the reader's marks, and the way
 * out. Which tab is open, and the order of the comments, are the panel's and
 * not the restaurant's, so that stepping down a list compares like with like.
 */
export function PlacePanel({ entityKey, item, detail, error, onRetry, match, onStep, onClose, onOpen, dev }: Props) {
  // Opened from a search it starts at the comments that search counted, until the reader chooses.
  const [chosen, setTab] = useState<Tab | null>(null);
  const [order, setOrder] = useState<OrderId>("top");
  const [past, setPast] = useState(false);
  useEffect(() => setPast(false), [entityKey]);

  // The keyboard and a screen reader start at the name, unless what they are
  // on is in here already: the button that steps to the next one keeps them.
  const root = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const ready = item !== null;
  useEffect(() => {
    if (ready && !root.current?.contains(document.activeElement)) heading.current?.focus({ preventScroll: true });
  }, [ready, entityKey]);

  const place: Keepable | null = useMemo(
    () => item && { entity_key: item.entity_key, name: item.name, cuisine: item.cuisine, location: item.location ?? null, pct: shareOf(item) },
    [item],
  );
  return (
    <div className={past ? "place-in past" : "place-in"} ref={root}>
      <div className="place-bar">
        <button type="button" className="place-back" onClick={onClose}><Icon name="left" size={18} /><span>Back</span></button>
        {onStep && (
          <div className="place-nav stepper">
            <button type="button" className="icon-btn sm" aria-label="Previous" data-tip="Previous" onClick={() => onStep(-1)}><Icon name="up" size={16} /></button>
            <button type="button" className="icon-btn sm" aria-label="Next" data-tip="Next" onClick={() => onStep(1)}><Icon name="arrowdown" size={16} /></button>
          </div>
        )}
        {place && <span className="bar-name" aria-hidden="true"><span>{place.name}</span>{place.pct != null && <Score pct={place.pct} />}</span>}
        <div className="place-nav ends">
          {place && <Saves place={place} />}
          <button type="button" className="icon-btn sm place-close" aria-label="Close" data-tip="Close" onClick={onClose}><Icon name="close" size={17} /></button>
        </div>
      </div>
      {item && place ? (
        <Body
          key={entityKey} item={item} place={place} detail={detail} match={match} dev={dev} heading={heading}
          onOpen={onOpen} tab={chosen ?? (match ? "comments" : "about")} onTab={setTab} order={order} onOrder={setOrder} onPast={setPast}
        />
      ) : error ? (
        <div className="empty" role="alert">
          <h2>This restaurant could not be loaded</h2>
          <p>{error}</p>
          {onRetry && <button type="button" className="btn" onClick={onRetry}>Try again</button>}
        </div>
      ) : <Waiting />}
    </div>
  );
}

interface BodyProps extends Pick<Props, "detail" | "match" | "onOpen" | "dev"> {
  item: LedgerItem;
  place: Keepable;
  heading: RefObject<HTMLHeadingElement>;
  tab: Tab;
  onTab: (tab: Tab) => void;
  order: OrderId;
  onOrder: (by: OrderId) => void;
  onPast: (past: boolean) => void;
}

/** Longer than a reader stepping through the list spends on a restaurant. */
const STAYED_MS = 600;

/** What scrolls under the bar. It belongs to one restaurant: the next one
 *  starts from its top, with nothing looked for. */
function Body({ item, place, detail, match, onOpen, dev, heading, tab, onTab, order, onOrder, onPast }: BodyProps) {
  const [look, setLook] = useState<Look>({ find: "", topic: null, by: order, matched: true });
  const patch = useCallback((p: Partial<Look>) => {
    // A score's comments come best first. Out of them the reader is back in the order they chose.
    setLook((was) => ({ ...was, ...(p.topic === null && { by: order }), ...p }));
    if (p.by) onOrder(p.by);
  }, [order, onOrder]);

  // App reads the details too, and says nothing when that fails. The answer
  // is shared (api/client.ts), so this is one request, and a failed one can
  // be asked again from here.
  const [tries, setTries] = useState(0);
  const read = useFetch<RestaurantDetail>(detail ? null : `${currentCity()}|${item.entity_key}|${tries}`, (_, show) => api.restaurant(item.entity_key, show));
  const known = detail ?? (read.current ? read.data : null);

  // Its comments are the next thing asked for, once the reader has stayed a moment.
  const ahead = known !== null && tab === "about" && !match && !dev && allowed();
  useEffect(() => {
    if (!ahead) return;
    const t = window.setTimeout(() => void readAhead([commentsPath(item.entity_key, order)]), STAYED_MS);
    return () => window.clearTimeout(t);
  }, [ahead, item.entity_key, order]);

  const box = useRef<HTMLDivElement | null>(null);
  const main = useRef<HTMLDivElement>(null);
  const panes = { about: useRef<HTMLDivElement>(null), comments: useRef<HTMLDivElement>(null) };
  // The comments are read once they are first asked for, and then stay as
  // they were left while the reader looks at the other tab.
  const opened = useRef(false);
  if (tab === "comments") opened.current = true;

  const was = useRef(tab);
  useLayoutEffect(() => {
    if (was.current === tab) return;
    was.current = tab;
    // The tabs stay where they were, or come back to the top of the panel.
    const el = box.current, top = main.current?.offsetHeight ?? 0;
    if (el && el.scrollTop > top) el.scrollTop = top;
    if (!calm()) panes[tab].current?.animate([{ opacity: 0, transform: `translateX(${tab === "comments" ? 18 : -18}px)` }, { opacity: 1, transform: "none" }], { duration: 280, easing: EASE });
  }, [tab]);

  /** To the comments behind something on the other tab. */
  const show = (p: Partial<Look>) => {
    setLook((l) => ({ ...l, topic: null, find: "", matched: false, ...p }));
    onTab("comments");
    // What was pressed is out of sight now.
    requestAnimationFrame(() => panes.comments.current?.focus({ preventScroll: true }));
  };
  const onTopic = (topic: RatedKey) => show({ topic, by: "high" });

  const rated = item.rating ? people(item.rating) : 0;
  const score = <Score big pct={place.pct} />;
  return (
    <Scroller className="scroll place-scroll" box={box} onScroll={(e) => onPast(e.currentTarget.scrollTop > PAST)}>
      <div className="place-main" ref={main}>
        <div className="place-head">
          <div className="who">
            <h1 className="name" tabIndex={-1} ref={heading}>{item.name}</h1>
            {known?.summary.closed && <p className="place-shut">Closed</p>}
          </div>
          {rated > 0 ? (
            <button type="button" className="place-score" data-tip={`${plural(rated, "person", "people")} rated it`} onClick={() => onTopic("overall")}>{score}</button>
          ) : score}
        </div>
      </div>
      <Tabs tabs={TABS} value={tab} onChange={onTab} label={item.name} />
      <div className="tab-body" role="tabpanel" aria-label="About" ref={panes.about} hidden={tab !== "about"}>
        <Yours place={place} />
        <About
          item={item} detail={known} failed={!known && read.error !== null} onRetry={() => setTries((n) => n + 1)}
          onTopic={onTopic} onFind={(find) => show({ find, by: "top" })}
        />
        <Similar entityKey={item.entity_key} name={item.name} ready={known !== null || read.error !== null} onOpen={onOpen} />
      </div>
      <div className="tab-body" role="tabpanel" aria-label="Comments" tabIndex={-1} ref={panes.comments} hidden={tab !== "comments"}>
        {opened.current && <Comments entityKey={item.entity_key} name={item.name} match={match} look={look} onLook={patch} dev={dev} box={box} />}
      </div>
    </Scroller>
  );
}

/** Where a restaurant will be, while it is on its way. */
function Waiting() {
  return (
    <div className="place-wait" aria-busy="true">
      <div className="place-head">
        <div className="who"><span className="skel" /></div>
        <span className="skel" />
      </div>
      {[0, 1, 2, 3, 4].map((i) => <span key={i} className="skel" />)}
    </div>
  );
}
