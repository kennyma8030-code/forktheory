import { useMemo, useState, type CSSProperties, type MouseEvent } from "react";
import type { City, MyPlace } from "../../api/types";
import { cuisineLabel } from "../../lib/cuisine";
import { NO_RATINGS, PARTS, asKept, dayShort, inOrder, isoDay, keptDay, levelLabel, saysMore, withStatus, type KeptOrder } from "../../lib/mine";
import { calm } from "../../lib/motion";
import type { NameHit } from "../../lib/search";
import { HOME_ROUTE, formatRoute, type Route } from "../../state/route";
import { keep, unkeep, useEveryCity, useMine } from "../../state/mine";
import { Icon } from "../Icon";
import { Facts } from "../ui/Facts";
import { Food } from "../ui/Food";
import { Glide } from "../ui/Glide";
import { tellIfRefused, tellRated } from "../ui/RatePop";
import { Score } from "../ui/Score";
import { Smile } from "../ui/Smile";
import { toast } from "../ui/Toast";
import { AddPlace } from "./AddPlace";
import { Dots } from "./Levels";
import { RateDialog } from "./RateDialog";

interface Props {
  /** Where they have been; otherwise the wishlist. */
  been: boolean;
  cities: City[] | null;
  /** Asks for the cities again, where they could not be read. */
  onCities?: () => void;
  /** The city the side bar is on, which places are added from and Explore opens. */
  city: string;
  go: (patch: Partial<Route>) => void;
}

/** A kept place and the city it is in, which this page lists together. */
interface Row extends MyPlace {
  city: City;
}

const rowKey = (p: Row) => `${p.city.subreddit}|${p.entity_key}`;
const cityName = (p: Row) => p.city.name.replace(/ City$/, "");

/** How a row goes, and how long it is watched going before the list drops it:
 *  Profile.css times its animations to end inside these. */
type Leaving = "visit" | "remove";
const LEAVE_MS: Record<Leaving, number> = { visit: 520, remove: 220 };

interface Order {
  by: KeptOrder;
  down: boolean;
}
const GONE = "No longer on the list";
const NEWEST: Order = { by: "day", down: true };
/** Words start from A, and scores and days from the most. */
const FIRST_DOWN: Record<KeptOrder, boolean> = { name: false, city: false, cuisine: false, pct: true, level: true, day: true };

/**
 * One of the reader's two lists with every city in it, a place to a row and a
 * column for each thing worth comparing. The heading of a column puts the
 * list in its order, then the other way round, then back as it was. What else
 * was said of a visit unfolds under its row. Over them is the way to add one.
 */
export function Places({ been, cities, onCities, city: near, go }: Props) {
  const { kept, missed } = useMine();
  const again = useEveryCity(useMemo(() => cities?.map((c) => c.subreddit) ?? null, [cities]));
  const [order, setOrder] = useState(NEWEST);
  const [open, setOpen] = useState<string | null>(null);
  const [leaving, setLeaving] = useState<Record<string, { how: Leaving; row: Row }>>({});
  // The place being rated: one just ticked off the wishlist, or one visited before.
  const [rating, setRating] = useState<Row | null>(null);
  // One being added, asked about in the same way. It is on neither list yet,
  // so it is kept apart from the rows until it is saved.
  const [adding, setAdding] = useState<Row | null>(null);

  const rows = useMemo(() => {
    // All of them or none, so that the list is not put together before the reader's eyes.
    if (!cities?.every((c) => kept[c.subreddit] || missed.includes(c.subreddit))) return null;
    const all = cities.flatMap((city) => (kept[city.subreddit] ?? []).map((p): Row => ({ ...p, city })));
    // One on its way out, or under the dialog, stays as it was until it has been seen to go.
    const still = new Map([rating, ...Object.values(leaving).map((l) => l.row)].flatMap((p): [string, Row][] => (p ? [[rowKey(p), p]] : [])));
    const listed = all.filter((p) => p.status === (been ? "been" : "want") && !still.has(rowKey(p)));
    return inOrder([...listed, ...still.values()], order.by, order.down);
  }, [cities, kept, missed, been, order, rating, leaving]);

  // A row is seen to go (its tick fills, or it slides off) before the list
  // drops it and the ones below close up.
  const leave = (p: Row, how: Leaving, then: () => void) => {
    const key = rowKey(p);
    if (leaving[key]) return;
    if (calm()) return then();
    setLeaving((l) => ({ ...l, [key]: { how, row: p } }));
    window.setTimeout(() => {
      then();
      setLeaving(({ [key]: _gone, ...rest }) => rest);
    }, LEAVE_MS[how]);
  };
  const remove = (p: Row) => leave(p, "remove", () => {
    const city = p.city.subreddit;
    tellIfRefused(unkeep(p.entity_key, city));
    // One the board no longer holds cannot be kept again.
    toast(been ? "visited" : "wishlist", been ? "Removed from visited" : "Removed from wishlist", p.on_board ? () => tellIfRefused(keep(p.entity_key, asKept(p), p, city)) : undefined);
  });

  const add = (h: NameHit, city: City) => {
    const now = new Date().toISOString();
    const base = { name: h.name, cuisine: h.cuisine, location: null, pct: h.pct };
    // A visit is asked about first; a wish has nothing more to say.
    if (been) return setAdding({ ...base, entity_key: h.key, on_board: true, status: "been", visited_on: null, ratings: NO_RATINGS, note: null, created_at: now, updated_at: now, city });
    tellIfRefused(keep(h.key, withStatus(null, "want", ""), base, city.subreddit));
    toast("wishlist", "Added to your wishlist", () => tellIfRefused(unkeep(h.key, city.subreddit)));
  };

  const sortBy = (by: KeptOrder) => setOrder((o) => (o.by !== by ? { by, down: FIRST_DOWN[by] } : o.down === FIRST_DOWN[by] ? { by, down: !o.down } : NEWEST));
  const heading = (by: KeptOrder, words: string, className?: string) => (
    <button
      type="button" className={["th-b", className, order.by === by ? "on" : ""].filter(Boolean).join(" ")} aria-pressed={order.by === by}
      aria-label={`Sort by ${words.toLowerCase()}`} onClick={() => sortBy(by)}
    >
      <span>{words}</span><Icon name="arrowdown" size={13} className={order.by === by && !order.down ? "flip" : undefined} />
    </button>
  );

  if (!cities && onCities) {
    return <div className="tbl-miss" role="alert"><span>Your places could not be loaded</span><button type="button" className="btn" onClick={onCities}><Icon name="refresh" />Try again</button></div>;
  }
  const asked = rating ?? adding;
  const nearby = cities?.find((c) => c.subreddit === near);
  return (
    <>
      {cities && cities.length > 0 && <AddPlace been={been} cities={cities} start={near} onPick={add} />}
      {rows && rows.length === 0 && missed.length === 0 ? (
        <div className="empty">
          <Food kind="plate" size={56} />
          <h2>Nothing here yet</h2>
          <p>{been ? "Add a place above, or mark one as visited while you explore." : "Add a place above, or save one while you explore."}</p>
          <button type="button" className="btn" onClick={() => go({ screen: "city", city: near, page: "", q: "", ask: "", mine: "", place: null })}>
            <Icon name="compass" />{nearby ? `Explore ${nearby.name.replace(/ City$/, "")}` : "Explore"}
          </button>
        </div>
      ) : (
        <div className={been ? "tbl been" : "tbl want"}>
          <div className="tr th">
            {heading("name", "Restaurant")}
            {heading("city", "City", "td-city")}
            {heading("cuisine", "Cuisine", "td-cui")}
            {heading("pct", "Reddit")}
            {been && heading("level", "You")}
            {heading("day", been ? "Visited" : "Added", "td-day")}
          </div>
          <Glide by={rows?.map(rowKey).join("\n") ?? ""}>
            {rows?.map((p, i) => (
              <PlaceRow
                key={rowKey(p)} place={p} been={been} turn={Math.min(i, 9)} open={open === rowKey(p)} leaving={leaving[rowKey(p)]?.how}
                onGo={() => go({ city: p.city.subreddit, place: p.entity_key })} onOpen={() => setOpen((k) => (k === rowKey(p) ? null : rowKey(p)))}
                onRate={() => setRating(p)} onRemove={() => remove(p)}
              />
            ))}
            {!rows && Array.from({ length: 6 }, (_, i) => (
              <li key={i} className="tr-w" aria-hidden="true"><div className="tr tr-skel"><span className="td-n"><i className="skel" /></span></div></li>
            ))}
          </Glide>
          {rows && missed.length > 0 && (
            <div className="tbl-miss" role="alert"><span>Some cities could not be read</span><button type="button" className="btn" onClick={again}><Icon name="refresh" />Try again</button></div>
          )}
        </div>
      )}
      {asked && (
        <RateDialog
          key={rowKey(asked)} was={rating && been ? rating : { visited_on: isoDay(new Date()), ratings: NO_RATINGS, note: null }}
          onSave={(visit) => keep(asked.entity_key, visit, asked, asked.city.subreddit).then((refused) => {
            if (refused === null) tellRated(asked.name, visit.ratings.overall);
            return refused;
          })}
          onClose={(saved) => {
            setRating(null);
            setAdding(null);
            if (rating && saved && !been) leave(rating, "visit", () => undefined);
          }}
        />
      )}
    </>
  );
}

interface RowProps {
  place: Row;
  been: boolean;
  /** Its place among the ones that arrive together, which it waits its turn by. */
  turn: number;
  /** Whether what else was said of it is unfolded. */
  open: boolean;
  leaving: Leaving | undefined;
  onGo: () => void;
  onOpen: () => void;
  onRate: () => void;
  onRemove: () => void;
}

/** The place's name is the link, drawn out over the whole row, and the row's
 *  buttons lie over it. */
function PlaceRow({ place: p, been, turn, open, leaving, onGo, onOpen, onRate, onRemove }: RowProps) {
  const said = levelLabel(p.ratings.overall), more = been && saysMore(p);
  const where = p.on_board ? [p.cuisine && cuisineLabel(p.cuisine), cityName(p)] : [GONE];
  const day = dayShort(keptDay(p), new Date().getFullYear());
  const parts = PARTS.some(({ key }) => p.ratings[key] != null);
  const rate = been ? "Edit" : "Mark as visited";
  const follow = (e: MouseEvent) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    onGo();
  };
  // Its colours are read against its own city, not the one the side bar is on.
  const average = p.city.averages?.overall;
  const style = { "--i": turn, ...(average == null ? {} : { "--avg-overall": Math.max(5, Math.min(95, average)) }) } as CSSProperties;
  return (
    <li className={["tr-w", open && p.note ? "open" : "", leaving ? `going ${leaving}` : ""].filter(Boolean).join(" ")} data-key={rowKey(p)} style={style}>
      <div className="tr">
        <span className="td-n">
          <span className="td-w">
            {p.on_board
              ? <a className="td-go" href={formatRoute({ ...HOME_ROUTE, screen: "city", city: p.city.subreddit, place: p.entity_key })} onClick={follow}><b>{p.name}</b></a>
              : <b className="td-gone">{p.name}</b>}
            <Facts className="td-where" of={where} />
            {!p.on_board ? <span className="td-note">{GONE}</span> : p.note && <span className="td-note">{p.note}</span>}
          </span>
        </span>
        <span className="td-city">{cityName(p)}</span>
        <span className="td-cui">{p.cuisine && cuisineLabel(p.cuisine)}</span>
        <Score pct={p.pct} />
        {been && (
          <span className="td-l">
            {said && p.ratings.overall != null && <Smile level={p.ratings.overall} size={20} />}
            {said ? <span>{said}</span> : p.on_board && <button type="button" className="td-rate" onClick={onRate}>Rate</button>}
            {more && (
              <button type="button" className="icon-btn td-more" aria-expanded={open} aria-label={`What you said of ${p.name}`} onClick={onOpen}><Icon name="down" size={14} /></button>
            )}
          </span>
        )}
        <span className="td-end">
          <span className="td-day">{day}</span>
          <span className="td-acts">
            {p.on_board && <button type="button" className={been ? "icon-btn sm" : "icon-btn sm tick"} aria-label={`${rate}: ${p.name}`} data-tip={rate} onClick={onRate}><Icon name={been ? "edit" : "check"} size={16} /></button>}
            <button type="button" className="icon-btn sm" aria-label={`Remove: ${p.name}`} data-tip="Remove" onClick={onRemove}><Icon name="trash" size={16} /></button>
          </span>
        </span>
        <button type="button" className="icon-btn sm td-fold" aria-expanded={open} aria-label={`More about ${p.name}`} onClick={onOpen}><Icon name="down" size={16} /></button>
      </div>
      <div className={open ? "fold on" : "fold"}>
        <div>
          <div className="td-said">
            {parts && (
              <ul className="td-parts">
                {PARTS.map(({ key, label }) => (
                  <li key={key}><span>{label}</span><Dots level={p.ratings[key]} /><span className="sr">{levelLabel(p.ratings[key]) ?? "Not rated"}</span></li>
                ))}
              </ul>
            )}
            {p.note && <p>{p.note}</p>}
            <div className="td-foot">
              {day && <span>{been ? "Visited" : "Added"} {day}</span>}
              {p.on_board && <button type="button" className="btn" onClick={onRate}><Icon name={been ? "edit" : "check"} />{been ? "Edit" : "Visited"}</button>}
              <button type="button" className="btn" onClick={onRemove}><Icon name="trash" />Remove</button>
            </div>
          </div>
        </div>
      </div>
    </li>
  );
}
