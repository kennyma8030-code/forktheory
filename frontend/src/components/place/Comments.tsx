import { Fragment, memo, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type MutableRefObject } from "react";
import { api } from "../../api/client";
import type { CommentQuery, LevelSort, Mention, Page, RatedKey, SearchItem, SearchMatched } from "../../api/types";
import { usePaged } from "../../hooks/usePaged";
import { LEVEL_SORTS } from "../../lib/extraction";
import { findTerms, foldStart, marked, type Piece } from "../../lib/find";
import { ago, plural, redditUrl } from "../../lib/format";
import type { IconName } from "../../lib/icons";
import { RATED } from "../../lib/mine";
import { EASE, calm } from "../../lib/motion";
import { whyTerms } from "../../lib/why";
import { afterIds, afterPage, commentTotal, loaded, nextRequest, resultId, seenCount, type Loaded } from "../../lib/results";
import { currentCity } from "../../state/city";
import { Icon } from "../Icon";
import { Dropdown, Option } from "../ui/Dropdown";
import { Glide } from "../ui/Glide";
import { Switch } from "../ui/Tabs";
import { ExtractionFieldList, ExtractionView } from "./ExtractionView";

/** The open restaurant as a search found it: the comments its count in the
 *  search's list counts (lib/results.ts). */
export interface MatchView {
  query: string;
  /** Names the answer the result came from, so comments read for one
   *  reading of the query are not shown under another. */
  answer: string;
  item: SearchItem;
  matched: SearchMatched | null;
}

export type OrderId = "top" | "new" | "old" | "high" | "low";
const ORDERS: { id: OrderId; label: string }[] = [
  { id: "top", label: "Relevant" },
  { id: "new", label: "Newest" },
  { id: "old", label: "Oldest" },
  { id: "high", label: "Highest" },
  { id: "low", label: "Lowest" },
];

/** What narrows a restaurant's comments, and their order. */
export interface Look {
  find: string;
  /** Only the comments one of its scores was counted from. */
  topic: RatedKey | null;
  by: OrderId;
  /** Only the comments the search it was opened from counted, where there is one. */
  matched: boolean;
}

const orderQuery = (by: OrderId, level: LevelSort): CommentQuery =>
  by === "top" ? { sort: "score" } : by === "new" ? { sort: "recent" } : by === "old" ? { sort: "oldest" } : { sort: level, order: by === "high" ? "desc" : "asc" };

/**
 * A page of the comments a search counted for the place, in the answer's own
 * order. The answer brings the first few, and names or numbers the rest
 * (lib/results.ts). What has been read is kept there and not only on screen:
 * opening the place again must not ask for the same comments twice.
 */
async function matchedPage({ answer, item, matched }: MatchView, offset: number, signal: AbortSignal): Promise<Page<Mention>> {
  const id = resultId(item), was = loaded.get(answer, id);
  const page = (items: Mention[], now: Loaded): Page<Mention> => {
    const left = nextRequest(item, now, matched !== null) ? Math.max(1, commentTotal(item) - seenCount(item, now)) : 0;
    return { items, total: offset + items.length + left, limit: items.length, offset };
  };
  if (offset === 0) return page([...item.comments, ...was.extra], was);
  const next = nextRequest(item, was, matched !== null);
  if (!next) return page([], was);
  const now = "ids" in next
    ? afterIds(was, next.ids, await api.searchComments(next.ids, signal))
    : afterPage(item, was, next.limit, await api.searchMatched(item.entity_key, matched!, next.offset, next.limit, signal));
  loaded.set(answer, id, now);
  return page(now.extra.slice(was.extra.length), now);
}

// How long the box is left alone before what is in it is searched for: long
// enough that a word being typed is one request, not one a letter.
const FIND_WAIT = 250;
const PAGE = 20;
/** As many cards as arrive one after another; the rest are below the fold. */
const TURNS = 6;

interface Props {
  entityKey: string;
  name: string;
  match: MatchView | null;
  look: Look;
  onLook: (patch: Partial<Look>) => void;
  dev: boolean;
  /** What the comments scroll in, watched for the reader nearing their end. */
  box: MutableRefObject<HTMLDivElement | null>;
}

/** Everything said of a restaurant, narrowed and put in order by the reader,
 *  a page at a time as they scroll. */
export function Comments({ entityKey, name, match, look, onLook, dev, box }: Props) {
  const matching = match !== null && look.matched;
  const [find, setFind] = useState(look.find);
  useEffect(() => {
    // An emptied box, or words that came from elsewhere on the page, are not being typed.
    const t = window.setTimeout(() => setFind(look.find), look.find ? FIND_WAIT : 0);
    return () => window.clearTimeout(t);
  }, [look.find]);
  // The terms, not the text, are what the list depends on: a trailing space
  // or a lone letter asks for nothing new.
  const terms = useMemo(() => findTerms(find), [find]);
  const q = terms.map((t) => (t.includes(" ") ? `"${t}"` : t)).join(" ");

  // What the search was for, to mark in what it found (lib/why.ts).
  const sought = useMemo(() => {
    if (!match) return NO_TERMS;
    return whyTerms(match.query, { matched: match.matched, parse: { search_text: match.query, include: [], exclude: [], ignored: [], no_data: [], hard: false } });
  }, [match]);

  // The dev view can order by any level the extraction has, and show every
  // field of its schema on every card.
  const [level, setLevel] = useState<LevelSort | null>(null);
  const [full, setFull] = useState(false);
  const by = matching ? "top" : look.by;
  const query: CommentQuery = { ...orderQuery(by, level ?? look.topic ?? "overall"), ...(q && { q }), ...(dev && { extraction: true }) };

  const id = matching
    ? `match|${match.answer}|${resultId(match.item)}`
    : [currentCity(), entityKey, look.topic ?? "all", query.sort, query.order ?? "", q].join("|");
  const paged = usePaged<Mention>(id, (offset, limit, signal) => (
    matching ? matchedPage(match, offset, signal)
      // The people whose word on it the score counts, one comment each.
      : look.topic ? api.voices(entityKey, "opinions", look.topic === "overall" ? null : look.topic, query, offset, limit, signal)
        : api.mentions(entityKey, query, offset, limit, signal)
  ), PAGE);

  // The last list stays up, faded, until the next one is here, so that what
  // is in both is seen to move to its new place.
  const { items, loading, error, hasMore, loadMore, total } = paged;
  const last = useRef<{ id: string; items: Mention[]; terms: string[]; whole: boolean }>({ id: "", items: [], terms: [], whole: false });
  const waiting = loading && items.length === 0;
  if (!waiting) last.current = { id, items, terms: matching ? sought : terms, whole: matching };
  const shown = last.current;

  const mark = useRef<HTMLDivElement>(null);
  const more = useRef(loadMore);
  more.current = loadMore;
  const ready = hasMore && !loading && !error;
  useEffect(() => {
    const el = mark.current;
    if (!el || !ready) return;
    const seen = new IntersectionObserver((es) => es.some((e) => e.isIntersecting) && more.current(), { root: box.current, rootMargin: "900px 0px" });
    seen.observe(el);
    return () => seen.disconnect();
  }, [ready, items.length, box]);

  const topic = RATED.find((r) => r.key === look.topic);
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <div className="cf" role="search">
        <label className={look.find ? "cs has" : "cs"}>
          <Icon name="search" size={16} />
          {topic && !matching && (
            <button type="button" className="tok on" aria-label={`${topic.label}: show every comment`} onClick={() => onLook({ topic: null })}>
              <span>{topic.label}</span><Icon name="close" size={12} />
            </button>
          )}
          {match && !topic && (
            <button
              type="button" className={matching ? "tok on" : "tok"} aria-pressed={matching} aria-label={`Only what matched ${match.query}`}
              onClick={() => onLook(matching ? { matched: false } : { matched: true, find: "" })}
            >
              <span>{match.query}</span>{matching && <Icon name="close" size={12} />}
            </button>
          )}
          <input
            ref={input} value={look.find} placeholder="Search comments" aria-label="Search comments" maxLength={200} enterKeyHint="search" autoComplete="off" spellCheck={false}
            onChange={(e) => onLook({ find: e.target.value, matched: false })}
            onKeyDown={(e) => {
              if (e.key !== "Escape" || !look.find) return;
              e.stopPropagation();
              onLook({ find: "" });
            }}
          />
          <button
            type="button" className="cs-x" aria-label="Clear" tabIndex={look.find ? 0 : -1}
            onClick={() => {
              onLook({ find: "" });
              input.current?.focus();
            }}
          >
            <Icon name="close" size={14} />
          </button>
        </label>
        <div className="bys" role="group" aria-label="Order">
          {ORDERS.map((o) => (
            <button key={o.id} type="button" className="by" aria-pressed={by === o.id} onClick={() => by !== o.id && onLook({ by: o.id, matched: false })}>{o.label}</button>
          ))}
        </div>
        {dev && <DevBar level={level} onLevel={setLevel} full={full} onFull={setFull} />}
        <p className="sr" role="status">{waiting ? "" : hasMore && matching ? "" : plural(total, "comment", "comments")}</p>
      </div>

      {error && items.length === 0 ? (
        <div className="empty" role="alert">
          <h2>The comments could not be loaded</h2>
          <button type="button" className="btn" onClick={loadMore}>Try again</button>
        </div>
      ) : !waiting && items.length === 0 ? (
        <p className="none">{q ? "No match" : "No comments yet"}</p>
      ) : (
        <Glide by={shown.id} className="cmts" busy={waiting && shown.items.length > 0}>
          {shown.items.map((m, i) => (
            <CommentCard key={m.mention_id} mention={m} name={name} terms={shown.terms} whole={shown.whole} turn={i < TURNS ? i : 0} dev={dev} full={full} />
          ))}
          {waiting && shown.items.length === 0 && [3, 5, 2, 4].map((lines, i) => (
            <li key={i} className="cmt cmt-skel" aria-hidden="true" style={{ "--i": i } as CSSProperties}>
              {Array.from({ length: lines }, (_, n) => <span key={n} className="skel" />)}
            </li>
          ))}
        </Glide>
      )}
      {hasMore && !error && <div className="list-end" ref={mark} aria-hidden="true"><span className="skel" /></div>}
      {error && items.length > 0 && (
        <p className="none" role="alert">
          The rest could not be loaded. <button type="button" className="textlink" onClick={loadMore}>Try again</button>
        </p>
      )}
    </>
  );
}

/** The dev view's own controls: which of the extraction's levels Highest and
 *  Lowest go by, and whether a card lists the fields nothing was put in. */
function DevBar({ level, onLevel, full, onFull }: { level: LevelSort | null; onLevel: (l: LevelSort | null) => void; full: boolean; onFull: (on: boolean) => void }) {
  return (
    <div className="devbar">
      <Dropdown
        label="Level to order by" className={level ? "chip on" : "chip"}
        button={<><span>{LEVEL_SORTS.find((l) => l.value === level)?.label ?? "Level"}</span><Icon name="down" size={14} /></>}
      >
        {() => [
          <Option key="" chosen={!level} onPick={() => onLevel(null)}>Any</Option>,
          ...LEVEL_SORTS.map((l) => <Option key={l.value} chosen={level === l.value} onPick={() => onLevel(l.value)}>{l.label}</Option>),
        ]}
      </Dropdown>
      <span>Full schema</span>
      <Switch on={full} onChange={onFull} label="Full schema" />
    </div>
  );
}

/** What a comment says of the place, as its mark: the word is the mark's tip. */
const SAID: Record<NonNullable<Mention["said"]>, { icon: IconName; tone: string; word: string }> = {
  positive: { icon: "thumb", tone: "pos", word: "Positive" },
  negative: { icon: "thumbdown", tone: "neg", word: "Negative" },
  neutral: { icon: "minus", tone: "", word: "Neutral" },
  recommendation: { icon: "thumb", tone: "", word: "Recommends it" },
};

/** Among the comments behind one score the mark is what each says of that,
 *  which the API names the rating's way: a place can be loved and the wait not. */
const VOICED: Record<string, Mention["said"]> = { pos: "positive", neg: "negative", neutral: "neutral", endorse: "recommendation" };

const NO_TERMS: string[] = [];
/** A match further in than this is past the lines a cut comment shows. */
const FOLD = 180;
const GROW_MS = 300;

/** A comment as it reads on the page it was written for: a link is its words
 *  and not its address, and a mark kept from being markup is only the mark. */
const plain = (body: string) =>
  body.trim().replace(/\n\s*\n/g, "\n").replace(/(?<!\\)\[([^\]\n]+)\]\(https?:[^)\s]+\)/g, "$1").replace(/\\([[\]()*_~`>#.!+-])/g, "$1");

const escaped = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/['’‘]/g, "['’‘]");

/** `text` in pieces, the terms apart: wherever they are, as the box looks for
 *  them, or as whole words, one or many, as a search does. */
function split(text: string, terms: string[], words: boolean): Piece[] {
  if (!words || !terms.length) return marked(text, terms);
  const stems = terms.map((t) => escaped(t.length > 3 ? t.replace(/([^s])s$/, "$1") : t));
  return text.split(new RegExp(`(?<![\\p{L}\\p{N}])((?:${stems.join("|")})(?:e?s|['’]s)?)(?![\\p{L}\\p{N}])`, "giu")).map((s, i) => ({ text: s, hit: i % 2 === 1 }));
}

/** A comment's text, with the words looked for marked and the place's own
 *  name, as the list or as the commenter writes it, standing out. */
function Said({ text, terms, words, names }: { text: string; terms: string[]; words: boolean; names: string[] }) {
  const known = names.filter((n) => n.length > 2).sort((a, b) => b.length - a.length).map(escaped);
  // Whole words only: "Russ" is not in "Russian".
  const own = known.length ? new RegExp(`(?<![\\p{L}\\p{N}])(${known.join("|")})(?![\\p{L}\\p{N}])`, "giu") : null;
  return (
    <>
      {split(text, terms, words).map((p, i) => (p.hit ? <mark key={i} className="hit-w">{p.text}</mark> : (
        <Fragment key={i}>{own ? p.text.split(own).map((s, n) => (n % 2 ? <mark key={n}>{s}</mark> : s)) : p.text}</Fragment>
      )))}
    </>
  );
}

interface CardProps {
  mention: Mention;
  /** The place's name, which stands out in what is said of it. */
  name?: string;
  /** The words the list was searched for, marked where the comment has them. */
  terms?: string[];
  /** Mark them only as whole words. */
  whole?: boolean;
  /** Its place among the ones that arrive together, which it waits its turn by. */
  turn?: number;
  /** Show the extractor's reading of the comment: a debugging aid, behind ?dev=1. */
  dev?: boolean;
  /** List every field of the extraction schema, not only the ones filled in. */
  full?: boolean;
}

/** One comment as evidence: what was said, whether it is for or against, how
 *  many agreed, who and when. A symbol links to the original post, only
 *  while that is still there. */
export const CommentCard = memo(function CommentCard({ mention: m, name, terms = NO_TERMS, whole: words = false, turn = 0, dev, full = false }: CardProps) {
  const [whole, setWhole] = useState(false);
  const [long, setLong] = useState(false);
  const [extraction, setExtraction] = useState(false);
  const text = useRef<HTMLParagraphElement>(null);
  // How tall the cut text was, for the whole of it to grow from and go back to.
  const short = useRef(0);

  const body = useMemo(() => plain(m.body ?? ""), [m.body]);
  // Cut to where the words looked for are, when they are past the first lines.
  const from = whole ? 0 : foldStart(body, terms, FOLD, 60);
  useEffect(() => {
    const el = text.current;
    if (!el || whole) return;
    const size = new ResizeObserver(() => el.clientHeight && setLong(from > 0 || el.scrollHeight > el.clientHeight + 4));
    size.observe(el);
    return () => size.disconnect();
  }, [whole, from, body, extraction]);

  const glide = (el: HTMLElement, a: number, b: number) =>
    el.animate([{ height: `${a}px`, overflow: "hidden" }, { height: `${b}px`, overflow: "hidden" }], { duration: GROW_MS, easing: EASE });
  useLayoutEffect(() => {
    const el = text.current;
    if (el && whole && short.current && !calm()) glide(el, short.current, el.offsetHeight);
  }, [whole]);
  const flip = () => {
    const el = text.current;
    if (!el) return;
    if (!whole) {
      short.current = el.offsetHeight;
      setWhole(true);
    } else if (calm()) setWhole(false);
    else glide(el, el.offsetHeight, short.current).onfinish = () => setWhole(false);
  };

  // A list asked for with its extractions carries each row's own (null for a
  // row an older prompt wrote); a search's evidence does not.
  const inline = dev && m.extraction !== undefined;
  const author = m.author && m.author !== "[deleted]" ? m.author : null;
  const url = m.was_deleted_later ? null : redditUrl(m.permalink);
  const told = m.voice ? VOICED[m.voice] : m.said;
  const said = told ? SAID[told] : null;
  return (
    <li className={["cmt", said?.tone].filter(Boolean).join(" ")} data-key={m.mention_id} style={{ "--i": turn } as CSSProperties}>
      {extraction ? <ExtractionView itemId={m.comment_id} full={full} /> : (
        <p className={whole ? "cmt-b" : "cmt-b cut"} ref={text}>
          {from > 0 && "…"}<Said text={from ? body.slice(from) : body} terms={terms} words={words} names={[name ?? "", m.restaurant_raw ?? ""]} />
        </p>
      )}
      <p className="cmt-f">
        {said && <span className="cmt-s" role="img" aria-label={said.word} data-tip={said.word}><Icon name={said.icon} size={15} /></span>}
        {m.score != null && (
          <span className="up" aria-label={plural(m.score, "upvote", "upvotes")}><Icon name="up" size={13} stroke={2.4} /><span>{m.score.toLocaleString()}</span></span>
        )}
        {m.created_utc && <time dateTime={m.created_utc}>{ago(m.created_utc)}</time>}
        {author && <span className="cmt-who">{author}</span>}
        {long && !extraction && <button type="button" className="cmt-more" aria-expanded={whole} onClick={flip}>{whole ? "Less" : "More"}</button>}
        {url ? (
          <a className="src" href={url} target="_blank" rel="noopener noreferrer" aria-label={m.thread_title ? `Original post, ${m.thread_title}` : "Original post"} data-tip="Original post">
            <Icon name="snoo" size={18} stroke={1.8} />
          </a>
        ) : <span className="cmt-gone">Deleted</span>}
      </p>
      {dev && (
        <div className="ex-own">
          {inline && !extraction && (m.extraction
            ? <ExtractionFieldList m={m.extraction} full={full} />
            : <p className="ex-note">Written by an older prompt, which has none of these fields.</p>)}
          <button type="button" className="textlink" aria-pressed={extraction} onClick={() => setExtraction((v) => !v)}>
            {extraction ? "The comment" : "Everything extracted from it"}
          </button>
        </div>
      )}
    </li>
  );
});
