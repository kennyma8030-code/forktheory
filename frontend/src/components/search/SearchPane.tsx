import { useMemo, useRef } from "react";
import type { SearchItem, SearchResponse } from "../../api/types";
import { useNames } from "../../hooks/useNames";
import { useReveal } from "../../hooks/useReveal";
import type { SearchState } from "../../hooks/useSearch";
import { askNudge } from "../../lib/ask";
import { capitalize, plural } from "../../lib/format";
import { countedBy } from "../../lib/results";
import { excerpt, whyTerms } from "../../lib/why";
import { currentCity } from "../../state/city";
import { CardSkeletons, PlaceCard } from "../city/PlaceCard";
import { Icon } from "../Icon";
import { Count } from "../ui/Count";
import { Food } from "../ui/Food";
import { Glide } from "../ui/Glide";
import { Pane } from "../ui/Pane";
import "./SearchPane.css";

interface Props {
  query: string;
  search: SearchState;
  hot: string | null;
  onHot: (key: string | null) => void;
  selected: string | null;
  onOpen: (key: string) => void;
  onClose: () => void;
  /** Asks the same words as a question; absent while Ask is off. */
  onAsk?: () => void;
}

/** How the query was read, when that is more than its own words: "quiet,
 *  Thai, not Midtown". Nothing where it came down to one thing, which the
 *  title already says. */
function reading(data: SearchResponse): string {
  const { search_text, include, exclude } = data.parse;
  const parts = [search_text, ...include.map((f) => f.value), ...exclude.map((f) => `not ${f.value}`)].filter(Boolean);
  return parts.length > 1 || exclude.length ? parts.join(", ") : "";
}

/** One line on why a place is here: how many people the answer counts, and
 *  the closest thing one of them said, or what is said of it as a whole. */
function Why({ item, terms, counted }: { item: SearchItem; terms: string[]; counted: string }) {
  const said = item.brief ? null : excerpt(item.comments.map((c) => c.body), terms);
  return (
    <>
      <span className="people found" data-tip={`${plural(item.people, "person", "people")} ${counted}`}>
        <Icon name="users" size={14} /><span>{item.people.toLocaleString()}</span><span className="sr"> {item.people === 1 ? "person" : "people"} {counted}</span>
      </span>
      {item.brief}
      {said && <>“{said.map((p, i) => (p.hit ? <mark key={i} className="hit-w">{p.text}</mark> : p.text))}”</>}
    </>
  );
}

/**
 * The restaurants for what was searched for, in the city's column where its
 * ranking would be and on the same cards, ranked by how many people back
 * each. The comments the count counts open with the restaurant.
 */
export function SearchPane({ query, search, hot, onHot, selected, onOpen, onClose, onAsk }: Props) {
  const { data, loading, reading: closer, error, retry } = search;
  const names = useNames(currentCity());
  const box = useRef<HTMLDivElement | null>(null);
  useReveal(box, selected);

  // Made once for each answer, so that the cards' memo holds.
  const cards = useMemo(() => {
    if (!data) return [];
    const terms = whyTerms(query, data), counted = countedBy(data);
    return data.items.map((item) => {
      const known = names?.get(item.entity_key);
      return {
        place: { entity_key: item.entity_key, name: item.name, cuisine: item.cuisine, location: item.location, pct: known?.pct ?? null },
        area: known?.hood ?? item.neighborhood ?? item.borough,
        why: <Why item={item} terms={terms} counted={counted} />,
      };
    });
  }, [data, names, query]);

  const read = data ? reading(data) : "";
  // The words alone decide it until the answer is final (lib/ask.ts askNudge).
  const nudge = onAsk ? askNudge(query, loading || closer ? null : data) : null;
  const none = data !== null && data.items.length === 0 && !closer;

  const head = (
    <>
      <div className="head-top sought">
        <h1 className="title">{capitalize(query)}</h1>
        <div className="sought-end">
          {data && !error && !none && <Count n={data.total} />}
          <button type="button" className="icon-btn" aria-label="Clear search" data-tip="Clear search" onClick={onClose}><Icon name="close" size={18} /></button>
        </div>
      </div>
      {(read || onAsk) && !none && !error && (
        <div className="tools sought-tools">
          {onAsk && <button type="button" className={nudge ? "chip on" : "chip"} onClick={onAsk}><Icon name="ask" size={15} /><span>Ask this</span></button>}
          {read && <p className="meta">{capitalize(read)}</p>}
        </div>
      )}
    </>
  );

  return (
    <Pane className="p-sought" label={`Search: ${query}`} head={head} box={box}>
      {error ? (
        <div className="empty" role="alert">
          <h2>This search could not be run</h2>
          <p>{capitalize(error)}</p>
          <button type="button" className="btn" onClick={retry}>Try again</button>
        </div>
      ) : none ? (
        <div className="empty">
          <Food kind="plate" size={56} />
          <h2>No match</h2>
          {data.notes.map((n) => <p key={n}>{n}</p>)}
          {onAsk
            ? <button type="button" className="btn accent" onClick={onAsk}>Ask this</button>
            : <button type="button" className="btn" onClick={onClose}>Clear search</button>}
        </div>
      ) : (
        <>
          {data?.notes.map((n) => <p key={n} className="sought-note">{n}</p>)}
          <Glide by={cards.map((c) => c.place.entity_key).join("|")} className="cards" busy={closer && cards.length > 0}>
            {cards.map((c, n) => (
              <PlaceCard
                key={c.place.entity_key} place={c.place} rank={n + 1} area={c.area} why={c.why} turn={n < 6 ? n : 0}
                open={selected === c.place.entity_key} hot={hot === c.place.entity_key} onOpen={onOpen} onHot={onHot}
              />
            ))}
            {cards.length === 0 && <CardSkeletons />}
          </Glide>
        </>
      )}
    </Pane>
  );
}
