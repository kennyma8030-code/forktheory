import type { MyPlace } from "../../api/types";
import { keptLine, levelLabel } from "../../lib/mine";
import { quality } from "../../lib/rating";

interface Props {
  /** Which of the reader's two lists this is. */
  view: "been" | "want";
  places: MyPlace[];
  /** Whether the reader's places have come yet. */
  loaded: boolean;
  /** Beside an open restaurant: only the names. */
  compact: boolean;
  hot: string | null;
  onHot: (key: string | null) => void;
  selected: string | null;
  onOpen: (key: string) => void;
  /** Back to the city's own list. */
  onClose: () => void;
}

const TITLE = { been: "Where you have been", want: "Where you want to go" };

/**
 * One of the reader's own two lists, in the city's panel where its ranking
 * would be and drawn as its rows are, newest change first. The number beside
 * a place they have been to is their own word on it; beside one they want
 * to go to it is the subreddit's, which is what they have to go on.
 *
 * A place the board no longer holds is still listed, by the name it was
 * kept under, but opens nothing: there is no page left for it.
 */
export function MyPlaces({ view, places, loaded, compact, hot, onHot, selected, onOpen, onClose }: Props) {
  return (
    <div className="mine-panel">
      {!compact && (
        <div className="mine-head">
          <h2>{TITLE[view]}</h2>
          <button type="button" className="textlink" onClick={onClose}>Back to the list</button>
        </div>
      )}
      {loaded && places.length === 0 ? (
        <div className="board-msg">
          <p>{view === "been" ? "Nowhere yet." : "Nothing yet."}</p>
          <p className="board-msg-sub">
            Open a place and choose {view === "been" ? "Been here" : "Want to go"}, and it is kept here.
          </p>
        </div>
      ) : (
        <ol className="rows" aria-busy={!loaded}>
          {places.map((p, n) => {
            const key = p.entity_key;
            const own = levelLabel(p.ratings.overall);
            const body = (
              <>
                <span className="row-rank">{n + 1}</span>
                <span className="row-main">
                  <span className="row-name">{p.name}</span>
                  <span className="row-meta">
                    {p.cuisine && <span className="row-cuisine">{p.cuisine}</span>}
                    <span>{p.on_board ? keptLine(p) : "No longer on the list"}</span>
                  </span>
                </span>
                {view === "been" ? own && (
                  <span className="row-num"><b>{own}</b><small>you</small></span>
                ) : p.pct != null && (
                  <span className="row-num"><b className="q" style={quality(p.pct)}>{p.pct}%</b><small>Reddit</small></span>
                )}
              </>
            );
            return (
              <li key={key}>
                {p.on_board ? (
                  <button
                    type="button" className={hot === key || selected === key ? "row on" : "row"} data-key={key}
                    aria-current={selected === key ? "true" : undefined} title={compact ? p.name : undefined}
                    onClick={() => onOpen(key)}
                    onPointerEnter={(e) => e.pointerType === "mouse" && onHot(key)}
                    onPointerLeave={(e) => e.pointerType === "mouse" && onHot(null)}
                    onFocus={() => onHot(key)} onBlur={() => onHot(null)}
                  >
                    {body}
                  </button>
                ) : (
                  <div className="row gone">{body}</div>
                )}
              </li>
            );
          })}
          {!loaded && Array.from({ length: 4 }, (_, i) => <li key={i} className="row-skel skel" aria-hidden="true" />)}
        </ol>
      )}
    </div>
  );
}
