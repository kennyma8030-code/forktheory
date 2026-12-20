import type { SearchFilter } from "../../api/types";
import type { RowHover } from "../../hooks/useHoverPreview";
import type { SearchState } from "../../hooks/useSearch";
import { askNudge } from "../../lib/ask";
import { plural } from "../../lib/format";
import { countedBy } from "../../lib/results";
import "./SearchResults.css";

interface Props {
  query: string;
  /** The query's answer (hooks/useSearch.ts), asked for in App: the map
   *  pins the same places. */
  search: SearchState;
  /** Beside an open restaurant: only the names, still in the answer's order. */
  compact?: boolean;
  /** The row to light: the pointer is on it or on its pin. */
  hot: string | null;
  onHot: (key: string | null) => void;
  /** The open restaurant, lit and marked as the current one. */
  selected: string | null;
  /** Opens a preview beside a row the pointer rests on. */
  hover: RowHover;
  onOpen: (key: string) => void;
  onClose: () => void;
  /** Asks the same words as a question instead (components/ask). */
  onAsk?: () => void;
}

function Part({ f, out }: { f: SearchFilter; out?: boolean }) {
  return (
    <span className={out ? "sr-part out" : "sr-part"}>
      <i>{out ? "not" : f.type}</i>
      {f.value}
    </span>
  );
}

/**
 * Places for a typed query, in the city's panel where its ranking would be
 * and drawn as its rows are: a name, what and where it is, and the count it
 * is ranked by. Nothing else sits between two places, so the list reads as
 * a list.
 *
 * The number beside a place is a count of comments' authors. Its comments
 * are not under the row: the row opens the restaurant, and the comments the
 * search counted for it are a button away there (MatchedComments).
 */
export function SearchResults({ query, search, compact = false, hot, onHot, selected, hover, onOpen, onClose, onAsk }: Props) {
  const { data, loading, reading, error } = search;
  const parse = data?.parse;
  const byMeaning = data?.ranked_by === "matching_people";
  // A query that reads as a question, or that found next to nothing, is
  // offered to Ask. Only offered: the reader decides (lib/ask.ts askNudge).
  // The words alone decide it until the answer is final: a fast answer
  // about to be replaced by the full reading says nothing yet about its size.
  const nudge = onAsk ? askNudge(query, loading || reading ? null : data) : null;

  return (
    <div className="sr-panel">
      {!compact && <div className="sr-head">
        <div className="sr-title">
          <h2>“{query}”</h2>
          <button type="button" className="textlink" onClick={onClose}>Clear search</button>
        </div>
        <p className="sr-sum">
          {loading && !data
            ? "Searching…"
            : data
              ? `${plural(data.total, "place", "places")}, by how many people ${countedBy(data)}.`
              : ""}
          {reading && " Reading the query more closely…"}
        </p>
        {parse && (parse.search_text || parse.include.length > 0 || parse.exclude.length > 0) && (
          <p className="sr-parts">
            {parse.search_text && (
              <span className="sr-part">
                <i>about</i>
                {parse.search_text}
              </span>
            )}
            {parse.include.map((f) => <Part key={`in:${f.type}:${f.value}`} f={f} />)}
            {parse.exclude.map((f) => <Part key={`out:${f.type}:${f.value}`} f={f} out />)}
          </p>
        )}
        {data?.notes.map((n) => <p key={n} className="sr-note">{n}</p>)}
        {nudge && (
          <p className="sr-ask">
            <span>{nudge === "few" ? "Few places match these words. A question can read what people said instead." : "This reads like a question. Ask can answer it from what people said."}</span>
            <button type="button" className="pill" onClick={onAsk}>Ask this instead</button>
          </p>
        )}
      </div>}

      {error ? (
        <div className="board-msg" role="alert">
          <p>This search could not be run.</p>
          <p className="board-msg-sub">{error}</p>
        </div>
      ) : data && data.items.length === 0 ? (
        <div className="board-msg">
          <p>Nothing matches this search.</p>
          <button type="button" className="pill" onClick={onClose}>Back to the list</button>
        </div>
      ) : (
        <ol className={reading ? "rows busy" : "rows"} aria-busy={loading || reading} onScroll={hover.follow}>
          {/* Placeholders only while the answer is on its way; a failure or an empty answer is said above. */}
          {!data && Array.from({ length: 6 }, (_, i) => <li key={i} className="row-skel skel" aria-hidden="true" />)}
          {data?.items.map((it, n) => {
            const area = it.neighborhood ?? it.borough;
            const key = it.entity_key;
            return (
              <li key={key}>
                {/* Lit, marked and previewed exactly as a row of the ranking
                    is (Row in Leaderboard.tsx): a finger has no hover, and
                    only focus that came from the keyboard opens a preview. */}
                <button
                  type="button" className={hot === key || selected === key ? "row on" : "row"} data-key={key}
                  aria-current={selected === key ? "true" : undefined} title={compact ? it.name : undefined}
                  onClick={() => onOpen(key)}
                  onPointerEnter={(e) => {
                    if (e.pointerType !== "mouse") return;
                    onHot(key);
                    hover.enter(key);
                  }}
                  onPointerLeave={(e) => {
                    if (e.pointerType !== "mouse") return;
                    onHot(null);
                    hover.leave();
                  }}
                  onFocus={(e) => {
                    onHot(key);
                    if (e.currentTarget.matches(":focus-visible")) hover.focus(key);
                  }}
                  onBlur={() => {
                    onHot(null);
                    hover.leave();
                  }}
                >
                  <span className="row-rank">{n + 1}</span>
                  <span className="row-main">
                    <span className="row-name">{it.name}</span>
                    {(it.cuisine || area) && (
                      <span className="row-meta">
                        {it.cuisine && <span className="row-cuisine">{it.cuisine}</span>}
                        {area && <span className="row-area">{area}</span>}
                      </span>
                    )}
                  </span>
                  <span className="row-num">
                    <b>{it.people.toLocaleString()}</b>
                    <small>
                      {byMeaning && it.total_people != null
                        ? `of ${plural(it.total_people, "person", "people")}`
                        : it.people === 1 ? "person" : "people"}
                    </small>
                  </span>
                </button>
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}
