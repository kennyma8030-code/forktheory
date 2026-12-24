import { memo, useEffect, useMemo, useRef, useState, type CSSProperties, type PointerEvent, type ReactNode } from "react";
import type { FeedItem, LedgerItem } from "../../api/types";
import { RISE_DAYS, type TrendTab, type Trending } from "../../hooks/useTrending";
import { cuisineKind, cuisineLabel } from "../../lib/cuisine";
import { marked } from "../../lib/find";
import { plural, redditUrl, whereLine } from "../../lib/format";
import { EASE, calm } from "../../lib/motion";
import { agoWords, barsOf, riseOf, riseTip } from "../../lib/trending";
import { Icon } from "../Icon";
import { Food, Tile } from "../ui/Food";
import { Pane } from "../ui/Pane";
import { Price } from "../ui/Price";
import { Tabs } from "../ui/Tabs";
import "./Trending.css";

interface Props {
  trending: Trending;
  hot: string | null;
  onHot: (key: string | null) => void;
  selected: string | null;
  onOpen: (key: string) => void;
}

const TABS = [{ id: "rising", label: "On the rise" }, { id: "said", label: "Just said" }] as const;
/** A page's worth of cards arrives one after another; the rest are below the fold. */
const TURNS = 8;
const turnOf = (n: number) => (n < TURNS ? n : 0);

/**
 * Who is talked about more than a month ago, and what was just said, in the
 * list's place and on its cards. Both are read by hooks/useTrending.ts, which
 * outlives this pane, so coming back shows them at once.
 */
export function TrendingPane({ trending, hot, onHot, selected, onOpen }: Props) {
  const { tab, setTab, rising, said, load } = trending;
  const list = tab === "rising" ? rising : said;
  const box = useRef<HTMLDivElement | null>(null);
  // A comment can name a place the board has since dropped, and then names none.
  const comments = useMemo(() => (said.items ?? []).filter((c) => c.places.length > 0), [said.items]);
  const shown = tab === "rising" ? rising.items?.length ?? 0 : comments.length;
  const show = (next: TrendTab) => {
    if (next === tab) return;
    box.current?.scrollTo({ top: 0, behavior: "instant" });
    onHot(null);
    setTab(next);
  };

  // More comments are asked for as the reader nears the end, as the ranking's
  // rows are (city/ListPane.tsx). A failed page waits to be asked again.
  const mark = useRef<HTMLLIElement>(null);
  const more = useRef(load);
  more.current = load;
  const onward = tab === "said" && said.items !== null && !said.ended;
  const waiting = onward && !said.loading && !said.error;
  useEffect(() => {
    const el = mark.current;
    if (!el || !waiting) return;
    const seen = new IntersectionObserver((es) => es.some((e) => e.isIntersecting) && more.current(), { root: box.current, rootMargin: "1200px 0px" });
    seen.observe(el);
    return () => seen.disconnect();
  }, [waiting, said.items?.length]);

  // A place opened from the map, or stepped to, is brought into sight. More
  // than one comment can name it, and any of them in sight will do.
  useEffect(() => {
    const el = box.current;
    if (!selected || !el) return;
    const b = el.getBoundingClientRect();
    const cards = [...el.querySelectorAll<HTMLElement>(".card.open")].map((c) => c.getBoundingClientRect());
    if (!cards.length || cards.some((a) => a.bottom > b.top + 40 && a.top < b.bottom - 40)) return;
    el.scrollTo({ top: el.scrollTop + cards[0].top - b.top - 14, behavior: calm() ? "instant" : "smooth" });
  }, [selected]);

  return (
    <Pane
      className="p-trend" label="Trending" box={box}
      head={(
        <>
          <div className="head-top"><h1 className="title">Trending</h1></div>
          <Tabs tabs={TABS} value={tab} onChange={show} label="Trending" />
        </>
      )}
    >
      {list.items === null && list.error ? (
        <div className="empty" role="alert">
          <h2>This list could not be loaded</h2>
          <p>{list.error}</p>
          <button type="button" className="btn" onClick={load}>Try again</button>
        </div>
      ) : list.items !== null && shown === 0 && !onward ? (
        <div className="empty">
          <Food kind="plate" size={56} />
          <h2>{tab === "rising" ? "Nothing on the rise" : "Nothing said yet"}</h2>
        </div>
      ) : (
        <ol key={tab} className="cards" aria-busy={list.items === null || undefined}>
          {list.items === null && <Skeletons tab={tab} />}
          {tab === "rising" && rising.items?.map((item, n) => (
            <RiseCard key={item.entity_key} item={item} turn={turnOf(n)} open={selected === item.entity_key} hot={hot === item.entity_key} onOpen={onOpen} onHot={onHot} />
          ))}
          {tab === "said" && comments.map((c, n) => (
            <SaidCard
              key={c.id} comment={c} turn={turnOf(n)} open={c.places.some((p) => p.key === selected)} hot={c.places.some((p) => p.key === hot)}
              onOpen={onOpen} onHot={onHot}
            />
          ))}
          {onward && !said.error && <li ref={mark} className="list-end" aria-hidden="true"><span className="skel" /></li>}
          {onward && said.error && (
            <li className="none">
              The rest could not be loaded. <button type="button" className="textlink" onClick={load}>Try again</button>
            </li>
          )}
        </ol>
      )}
    </Pane>
  );
}

interface CardProps {
  turn: number;
  open: boolean;
  /** The pointer is on it or on its pin. */
  hot: boolean;
  onOpen: (key: string) => void;
  onHot: (key: string | null) => void;
}

/** A card that opens a place, as the list's does (city/PlaceCard.tsx): what
 *  opens it is a button laid under whatever else it holds. */
function Card({ className, place, label, turn, open, hot, onOpen, onHot, children }: CardProps & {
  className: string; place: string; label: string; children: ReactNode;
}) {
  const mouse = (key: string | null) => (e: PointerEvent) => e.pointerType === "mouse" && onHot(key);
  return (
    <li
      className={`card bare ${className}${open ? " open" : ""}${hot ? " hot" : ""}`} data-key={place} style={{ "--i": turn } as CSSProperties}
      onPointerEnter={mouse(place)} onPointerLeave={mouse(null)}
    >
      <button
        type="button" className="card-go" aria-label={label} aria-current={open || undefined} onClick={() => onOpen(place)}
        onFocus={(e) => e.currentTarget.matches(":focus-visible") && onHot(place)} onBlur={() => onHot(null)}
      />
      {children}
    </li>
  );
}

/** A place talked about more than before: its last two months, and how much more. */
const RiseCard = memo(function RiseCard({ item, onOpen, ...card }: CardProps & { item: LedgerItem }) {
  const tip = riseTip(item, RISE_DAYS);
  return (
    <Card className="trend" place={item.entity_key} label={`${item.name}, ${tip}`} onOpen={onOpen} {...card}>
      <div className="card-head">
        <Tile kind={cuisineKind(item.cuisine)} />
        <div className="who">
          <h2 className="name">{item.name}</h2>
          <div className="meta-l"><p className="meta">{whereLine(item.cuisine && cuisineLabel(item.cuisine), item.neighborhood ?? item.borough) || " "}</p><Price tier={item.price_tier} /></div>
        </div>
        {/* Lifted over the card's button so that it can have a tip, and so
            it opens the place itself. The button is the one for the keyboard. */}
        <div className="rise" data-tip={tip} onClick={() => onOpen(item.entity_key)}>
          <span className="spark" aria-hidden="true">
            {barsOf(item).map((b, i) => <i key={i} className={b.now ? "new" : undefined} style={{ "--h": `${b.h}%`, "--n": i } as CSSProperties} />)}
          </span>
          <span className="up-n"><Icon name="trend" size={15} />{riseOf(item)}</span>
        </div>
      </div>
    </Card>
  );
});

/** A comment and the restaurant it names, or the first of several: the others
 *  are named under it, each opening its own. */
const SaidCard = memo(function SaidCard({ comment: c, onOpen, ...card }: CardProps & { comment: FeedItem }) {
  const [place, ...others] = c.places;
  const body = c.body.trim().replace(/\n\s*\n+/g, "\n");
  const names = useMemo(() => c.places.map((p) => p.name).filter((n) => n.length > 3), [c.places]);
  const url = c.was_deleted_later ? null : redditUrl(c.permalink);
  const [whole, setWhole] = useState(false);
  const [long, setLong] = useState(false);
  const text = useRef<HTMLParagraphElement>(null);
  const was = useRef(0);

  // Whether it runs past the fold depends on the panel's width, so it is
  // measured, and again when that changes.
  useEffect(() => {
    const el = text.current;
    if (!el || whole) return;
    const size = new ResizeObserver(() => setLong(el.scrollHeight > el.clientHeight + 4));
    size.observe(el);
    return () => size.disconnect();
  }, [whole, body]);
  useEffect(() => {
    const el = text.current, from = was.current;
    was.current = 0;
    if (el && from && !calm()) el.animate([{ height: `${from}px` }, { height: `${el.offsetHeight}px` }], { duration: 300, easing: EASE });
  }, [whole]);
  const unfold = () => {
    was.current = text.current?.offsetHeight ?? 0;
    setWhole((w) => !w);
  };

  return (
    <Card className="said" place={place.key} label={place.name} onOpen={onOpen} {...card}>
      <div className="said-h">
        <Tile kind={cuisineKind(place.cuisine)} size={36} />
        <div className="who">
          <h2 className="name">{place.name}</h2>
          {(place.cuisine || place.neighborhood) && <p className="meta">{whereLine(place.cuisine && cuisineLabel(place.cuisine), place.neighborhood)}</p>}
        </div>
      </div>
      <article className="cmt">
        <p ref={text} className={whole ? "cmt-b" : "cmt-b cut"}>
          {marked(body, names).map((p, i) => (p.hit ? <mark key={i}>{p.text}</mark> : p.text))}
        </p>
        {others.length > 0 && (
          <p className="said-also">
            {others.map((p) => <button key={p.key} type="button" className="textlink" onClick={() => onOpen(p.key)}>{p.name}</button>)}
          </p>
        )}
        <div className="cmt-f">
          {c.score != null && <span className="up" aria-label={plural(c.score, "upvote", "upvotes")}><Icon name="up" size={13} stroke={2.4} />{c.score.toLocaleString()}</span>}
          <time dateTime={c.created_utc}>{agoWords(c.created_utc)}</time>
          {long && <button type="button" className="cmt-more" aria-expanded={whole} onClick={unfold}>{whole ? "Less" : "More"}</button>}
          {url && <a className="src" href={url} target="_blank" rel="noopener noreferrer" aria-label="Original post" data-tip="Original post"><Icon name="snoo" size={18} stroke={1.8} /></a>}
        </div>
      </article>
    </Card>
  );
});

/** Where the cards will be. The rising list can be most of a minute coming,
 *  so each stands exactly where the card that takes its place will. */
function Skeletons({ tab }: { tab: TrendTab }) {
  return (
    <>
      {Array.from({ length: tab === "rising" ? 9 : 5 }, (_, i) => (
        <li key={i} className={`card bare soon ${tab === "rising" ? "trend" : "said"}`} aria-hidden="true" style={{ "--i": i } as CSSProperties}>
          <div className={tab === "rising" ? "card-head" : "said-h"}>
            <span className="skel soon-t" />
            <div className="who"><span className="skel" /><span className="skel" /></div>
            {tab === "rising" && <span className="skel soon-n" />}
          </div>
          {tab === "said" && <div className="soon-b"><span className="skel" /><span className="skel" /><span className="skel" /></div>}
        </li>
      ))}
    </>
  );
}
