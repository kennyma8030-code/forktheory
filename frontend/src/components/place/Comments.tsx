import { Fragment, memo, useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { api } from "../../api/client";
import type { CategoryVoice, CommentQuery, CommentSort, LevelSort, Mention, RatingCategory, SearchItem, SearchMatched, SortOrder, Voice } from "../../api/types";
import { usePaged } from "../../hooks/usePaged";
import { LEVEL_SORTS, isLevelSort } from "../../lib/extraction";
import { findTerms, foldStart, marked } from "../../lib/find";
import { ago, plural, redditUrl } from "../../lib/format";
import { afterIds, afterPage, loaded, moreLabel, nextRequest, resultId, seenCount, type Loaded } from "../../lib/results";
import { currentCity } from "../../state/city";
import { Icon } from "../Icon";
import { ExtractionFieldList, ExtractionView } from "./ExtractionView";

/** Which comments a number in the rating opens. */
export type VoiceView = { title: string } & (
  | { voice: Voice; category: null }
  | { voice: CategoryVoice; category: RatingCategory }
);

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

const SORTS: { value: CommentSort; label: string; title: string }[] = [
  { value: "score", label: "Top", title: "Most upvoted first" },
  { value: "recent", label: "Newest", title: "Most recent first" },
  { value: "oldest", label: "Oldest", title: "Oldest first" },
];

// Past this a comment is folded, so one long story does not bury the rest.
const FOLD = 420;

interface CardProps {
  mention: Mention;
  /** Show the extractor's reading of the comment: a debugging aid, behind ?dev=1. */
  dev?: boolean;
  /** List every field of the extraction schema, not only the ones filled
   *  in, until the card's own button says otherwise. */
  full?: boolean;
  /** The words the list was searched for, marked where the comment has them. */
  terms?: string[];
}

const NO_TERMS: string[] = [];

/** Text with the searched words marked. */
function Marked({ text, terms }: { text: string; terms: string[] }) {
  if (!terms.length) return <>{text}</>;
  return <>{marked(text, terms).map((p, i) => (p.hit ? <mark key={i} className="cmt-hit">{p.text}</mark> : <Fragment key={i}>{p.text}</Fragment>))}</>;
}

/** One Reddit comment as evidence. It links to Reddit only while the comment
 *  is still there: one deleted since has no link, and says so. */
export const CommentCard = memo(function CommentCard({ mention: m, dev, full: listFull = false, terms = NO_TERMS }: CardProps) {
  const [whole, setWhole] = useState(false);
  const [extraction, setExtraction] = useState(false);
  // The card's own choice of all fields or only the filled ones, once its
  // button is pressed; until then it follows the list's.
  const [ownFull, setOwnFull] = useState<{ under: boolean; full: boolean } | null>(null);
  const full = ownFull && ownFull.under === listFull ? ownFull.full : listFull;
  // A list asked for with its extractions carries each row's own (null for
  // a row an older prompt wrote); a search's evidence does not.
  const inline = dev && m.extraction !== undefined;
  const author = m.author && m.author !== "[deleted]" ? `u/${m.author}` : "[deleted]";
  const url = m.was_deleted_later ? null : redditUrl(m.permalink);
  const body = (m.body ?? "").trim();
  const long = body.length > FOLD;
  // A long comment is folded to its start, unless what was searched for is
  // further in: then it is folded to there, so the match is what shows.
  const from = long && !whole ? foldStart(body, terms, FOLD) : 0;
  const folded = `${from ? "…" : ""}${body.slice(from, from + FOLD).trimEnd()}${from + FOLD < body.length ? "… " : " "}`;

  return (
    <li className="cmt">
      <p className="cmt-head">
        <b>{author}</b>
        {m.created_utc && <time dateTime={m.created_utc}>{ago(m.created_utc)}</time>}
        {m.is_negated && <span className="cmt-avoid">says avoid</span>}
      </p>
      {extraction ? (
        <ExtractionView itemId={m.comment_id} full={full} />
      ) : (
        <p className="cmt-body">
          <Marked text={long && !whole ? folded : body} terms={terms} />
          {long && !whole && (
            <button type="button" className="textlink" onClick={() => setWhole(true)}>Read all</button>
          )}
        </p>
      )}
      {inline && !extraction && (
        <div className="ex ex-own">
          <p className="ex-label">
            Extracted for this place{m.restaurant_raw && <span className="ex-raw"> typed “{m.restaurant_raw}”</span>}
          </p>
          {m.extraction ? (
            <ExtractionFieldList m={m.extraction} full={full} />
          ) : (
            <p className="ex-note">Written by an older prompt, which has none of these fields.</p>
          )}
        </div>
      )}
      <p className="cmt-act">
        {m.score != null && (
          <span className="cmt-score" aria-label={plural(m.score, "upvote", "upvotes")}>
            <Icon name="up" size={14} stroke={2.8} />
            {m.score.toLocaleString()}
          </span>
        )}
        {url ? (
          <a href={url} target="_blank" rel="noopener noreferrer">Open on Reddit</a>
        ) : (
          <span>Deleted from Reddit</span>
        )}
        {dev && (
          <span className="cmt-dev">
            {(inline || extraction) && (
              <button
                type="button" className="cmt-ex" aria-pressed={full} title="Every field of the extraction schema, filled in or not"
                onClick={() => setOwnFull({ under: listFull, full: !full })}
              >
                Full schema
              </button>
            )}
            <button
              type="button" className="cmt-ex" aria-pressed={extraction} title="Every place the extractor read in this comment"
              onClick={() => setExtraction((v) => !v)}
            >
              {inline ? "Whole comment" : "Extraction"}
            </button>
          </span>
        )}
      </p>
      {m.thread_title && <p className="cmt-thread">In “{m.thread_title}”</p>}
    </li>
  );
});

function SortTabs({ sorts, value, onChange }: { sorts: typeof SORTS; value: CommentSort; onChange: (s: CommentSort) => void }) {
  return (
    <div className="minitabs" role="group" aria-label="Sort comments">
      {sorts.map((s) => (
        <button key={s.value} type="button" title={s.title} aria-pressed={s.value === value} onClick={() => onChange(s.value)}>
          {s.label}
        </button>
      ))}
    </div>
  );
}

/** How a list of comments is ordered, and for the dev view how much of each
 *  extraction it shows. */
function useCommentOrder(dev: boolean) {
  const [sort, setSort] = useState<CommentSort>("score");
  const [order, setOrder] = useState<SortOrder>("desc");
  const [full, setFull] = useState(false);
  // What the request sends, and the same as text to key the list by. The
  // order only means something to a level sort.
  const query: CommentQuery = { sort, ...(isLevelSort(sort) && { order }), ...(dev && { extraction: true }) };
  return { sort, setSort, order, setOrder, full, setFull, query, key: `${sort}|${query.order ?? ""}|${dev ? "x" : ""}` };
}

/** The dev view's controls over a list of comments: order it by one of the
 *  extraction's levels, and show every field of the schema on every card. */
function DevBar({ by }: { by: ReturnType<typeof useCommentOrder> }) {
  const level = isLevelSort(by.sort) ? by.sort : "";
  return (
    <div className="devbar" role="group" aria-label="Extraction">
      <b>Dev</b>
      <label>
        Sort by
        <select value={level} onChange={(e) => by.setSort((e.target.value as LevelSort) || "score")}>
          <option value="">Extraction field…</option>
          {LEVEL_SORTS.map((l) => <option key={l.value} value={l.value}>{l.label}</option>)}
        </select>
      </label>
      <button
        type="button" disabled={!level} title="Comments that said nothing about it come last either way"
        onClick={() => by.setOrder(by.order === "desc" ? "asc" : "desc")}
      >
        {by.order === "desc" ? "Highest first" : "Lowest first"}
      </button>
      <label className="devbar-check">
        <input type="checkbox" checked={by.full} onChange={(e) => by.setFull(e.target.checked)} />
        Full schema
      </label>
    </div>
  );
}

interface ListProps<T> {
  paged: ReturnType<typeof usePaged<T>>;
  empty: string;
  children: (item: T) => React.ReactNode;
}

function PagedList<T>({ paged, empty, children }: ListProps<T>) {
  const { items, loading, error, hasMore, loadMore, total } = paged;
  return (
    <>
      <ol className="cmts">
        {items.map(children)}
        {loading && items.length === 0 && [0, 1, 2].map((i) => <li key={i} className="cmt-skel skel" aria-hidden="true" />)}
      </ol>
      {error && <p className="place-quiet" role="alert">The comments could not be loaded: {error}</p>}
      {!loading && !error && items.length === 0 && <p className="place-quiet">{empty}</p>}
      {hasMore && (
        <button type="button" className="redpill cmts-more" onClick={loadMore} disabled={loading}>
          {loading ? "Loading…" : `Show more (${(total - items.length).toLocaleString()} left)`}
        </button>
      )}
    </>
  );
}

interface PaneProps {
  entityKey: string;
  /** The comments behind one number; null lists every comment. */
  view: VoiceView | null;
  /** The comments a search counted for the place, shown in place of both. */
  match?: MatchView | null;
  dev: boolean;
  /** Back from one number's comments to all of them. */
  onAll: () => void;
  /** The pane's heading, which takes the focus when a number opens it. */
  title: RefObject<HTMLHeadingElement>;
}

/** A restaurant's comments, as a panel of their own or a tab of the
 *  restaurant's: all of them, or the ones behind the number that was
 *  clicked. */
export function CommentsPane({ entityKey, view, match, dev, onAll, title }: PaneProps) {
  return (
    <section className="cpane" aria-label="Comments">
      {match ? (
        <MatchedComments key={match.answer} match={match} dev={dev} onAll={onAll} title={title} />
      ) : view ? (
        <VoiceComments key={`${view.voice}|${view.category}`} entityKey={entityKey} view={view} dev={dev} onAll={onAll} title={title} />
      ) : (
        <AllComments entityKey={entityKey} dev={dev} title={title} />
      )}
    </section>
  );
}

// How long the box is left alone before what is in it is searched for: long
// enough that a word being typed is one request, not one a letter.
const FIND_WAIT = 250;

/** Every comment that mentions the place, a few at a time, in the order
 *  chosen, or only those containing the words typed into the box. */
function AllComments({ entityKey, dev, title }: Pick<PaneProps, "entityKey" | "dev" | "title">) {
  const by = useCommentOrder(dev);
  const [typed, setTyped] = useState("");
  const [find, setFind] = useState("");
  useEffect(() => {
    const t = window.setTimeout(() => setFind(typed), FIND_WAIT);
    return () => window.clearTimeout(t);
  }, [typed]);
  // The terms, not the text, are what the list depends on: a trailing space
  // or a lone letter asks for nothing new.
  const terms = useMemo(() => findTerms(find), [find]);
  const q = terms.map((t) => (t.includes(" ") ? `"${t}"` : t)).join(" ");
  const paged = usePaged(
    `${currentCity()}|${entityKey}|${by.key}|${q}`,
    (offset, limit, signal) => api.mentions(entityKey, q ? { ...by.query, q } : by.query, offset, limit, signal),
    10,
  );
  const found = paged.total ? plural(paged.total, "comment", "comments") : "Comments";
  return (
    <>
      <div className="cpane-head">
        <h3 className="cpane-title" tabIndex={-1} ref={title}>
          {q && paged.total ? `${found} found` : found}
        </h3>
        <SortTabs sorts={SORTS} value={by.sort} onChange={by.setSort} />
      </div>
      <div className="cfind" role="search">
        <Icon name="search" size={16} stroke={2.4} />
        <input
          type="search" value={typed} placeholder="Search these comments" aria-label="Search these comments"
          maxLength={200} enterKeyHint="search" autoComplete="off" spellCheck={false}
          onChange={(e) => setTyped(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape" && typed) {
              e.stopPropagation();
              setTyped("");
            }
          }}
        />
        {typed && (
          <button type="button" className="cfind-clear" aria-label="Clear the search" onClick={() => setTyped("")}>
            <Icon name="close" size={14} stroke={2.6} />
          </button>
        )}
      </div>
      {dev && <DevBar by={by} />}
      <PagedList paged={paged} empty={q ? `No comment here has ${terms.length > 1 ? "all of " : ""}${terms.map((t) => `“${t}”`).join(", ")}.` : "No comments yet."}>
        {(m: Mention) => <CommentCard key={m.mention_id} mention={m} dev={dev} full={by.full} terms={terms} />}
      </PagedList>
    </>
  );
}

/** The exact comments behind one number of the rating, one per person, so
 *  the list is as long as the number that opened it. */
function VoiceComments({ entityKey, view, dev, onAll, title }: PaneProps & { view: VoiceView }) {
  const by = useCommentOrder(dev);
  const paged = usePaged(
    `${currentCity()}|${entityKey}|${view.voice}|${view.category ?? ""}|${by.key}`,
    (offset, limit, signal) => api.voices(entityKey, view.voice, view.category, by.query, offset, limit, signal),
    20,
  );
  return (
    <>
      <button type="button" className="back cpane-back" onClick={onAll}>
        <Icon name="left" />
        All comments
      </button>
      <div className="cpane-head">
        <div>
          <h3 className="cpane-title" tabIndex={-1} ref={title}>{view.title}</h3>
          <p className="place-quiet">
            {paged.total ? plural(paged.total, "person", "people") : " "}
          </p>
        </div>
        <SortTabs sorts={SORTS.slice(0, 2)} value={by.sort} onChange={by.setSort} />
      </div>
      {dev && <DevBar by={by} />}
      <PagedList paged={paged} empty="No comments to show.">
        {(m: Mention) => <CommentCard key={m.mention_id} mention={m} dev={dev} full={by.full} />}
      </PagedList>
    </>
  );
}

/**
 * The comments a search counted for the place, in the answer's order: the
 * number beside it in the search's list, opened in full. The answer brings
 * the first few; the button reads the rest a page at a time until every
 * comment behind the number is on screen.
 *
 * What has been read is kept in lib/results (loaded), not only here: this is
 * taken down whenever the comments are closed, and opening them again must
 * not ask for the same comments a second time.
 */
function MatchedComments({ match, dev, onAll, title }: { match: MatchView } & Pick<PaneProps, "dev" | "onAll" | "title">) {
  const { answer, item, matched } = match;
  const id = resultId(item);
  const [read, setRead] = useState(() => loaded.get(answer, id));
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ctl = useRef<AbortController | null>(null);
  useEffect(() => () => ctl.current?.abort(), []);
  // After the render, so the store is never written while React is drawing.
  useEffect(() => {
    if (read !== loaded.get(answer, id)) loaded.set(answer, id, read);
  }, [answer, id, read]);

  const shown = [...item.comments, ...read.extra];
  const next = nextRequest(item, read, matched !== null);
  const more = next && moreLabel(item, seenCount(item, read));
  const load = () => {
    if (!next || loading) return;
    const c = new AbortController();
    ctl.current = c;
    setLoading(true);
    setError(null);
    // The ids the answer named first; past them, a text match's comments
    // by their place in its order.
    const asked: Promise<(l: Loaded) => Loaded> = "ids" in next
      ? api.searchComments(next.ids, c.signal).then((rows) => (l) => afterIds(l, next.ids, rows))
      : api.searchMatched(item.entity_key, matched!, next.offset, next.limit, c.signal)
        .then((rows) => (l) => afterPage(item, l, next.limit, rows));
    asked.then(
      (apply) => {
        if (c.signal.aborted) return;
        setRead(apply);
        setLoading(false);
      },
      (e: unknown) => {
        if (c.signal.aborted) return;
        setError(e instanceof Error ? e.message : String(e));
        setLoading(false);
      },
    );
  };

  return (
    <>
      <button type="button" className="back cpane-back" onClick={onAll}>
        <Icon name="left" />
        All comments
      </button>
      <div className="cpane-head">
        <div>
          <h3 className="cpane-title" tabIndex={-1} ref={title}>“{match.query}”</h3>
          <p className="place-quiet">{plural(item.people, "person", "people")}</p>
        </div>
      </div>
      <ol className="cmts">
        {shown.map((c) => <CommentCard key={c.mention_id} mention={c} dev={dev} />)}
      </ol>
      {error && <p className="place-quiet" role="alert">The comments could not be loaded: {error}</p>}
      {more && (
        <button type="button" className="redpill cmts-more" onClick={load} disabled={loading}>
          {loading ? "Loading…" : more}
        </button>
      )}
    </>
  );
}
