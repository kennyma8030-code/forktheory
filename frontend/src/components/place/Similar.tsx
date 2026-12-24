import { useId, useRef, useState, type CSSProperties } from "react";
import { api } from "../../api/client";
import type { SimilarPlace } from "../../api/types";
import { useEdges } from "../../hooks/useEdges";
import { useFetch } from "../../hooks/useFetch";
import { useLinger } from "../../hooks/useLinger";
import { cuisineKind, cuisineLabel } from "../../lib/cuisine";
import { whereLine } from "../../lib/format";
import { sharedWords, whyLabel, wordsOf } from "../../lib/similar";
import { currentCity } from "../../state/city";
import { Icon } from "../Icon";
import { Tile } from "../ui/Food";
import { Ring } from "../ui/Score";
import { CommentCard } from "./Comments";

/** How long it takes to fold away (styles/ui.css .fold). */
const FOLD_MS = 360;

interface Props {
  entityKey: string;
  name: string;
  /** What stands above it has come. It waits for that, or it would be pushed down as it did. */
  ready: boolean;
  onOpen: (key: string) => void;
}

/**
 * The places people describe the way they describe this one, in a row that
 * slides. Each says in the commenters' own words what the two share, and
 * those words unfold the comments they came from.
 *
 * It is the last thing in the tab and an extra: for a place with none, or
 * when they could not be read, there is nothing here, not even a heading.
 */
export function Similar({ entityKey, name, ready, onOpen }: Props) {
  const read = useFetch(`${currentCity()}|${entityKey}`, () => api.similar(entityKey));
  const places = read.current ? read.data : null;
  const [asked, setAsked] = useState<SimilarPlace | null>(null);
  const shown = useLinger(asked, FOLD_MS);
  const row = useRef<HTMLUListElement>(null);
  const { edge, slide } = useEdges(row, ready && places);
  const id = useId();
  if (!ready || !places?.length) return null;
  return (
    <section className="similar" aria-labelledby={`${id}h`}>
      <h2 id={`${id}h`}>Similar places</h2>
      <div className={`sim-in${edge.l ? " l" : ""}${edge.r ? " r" : ""}`}>
        <ul className="sims" ref={row}>
          {places.map((p, i) => {
            const open = asked?.entity_key === p.entity_key;
            return (
              <li key={p.entity_key} className={open ? "sim on" : "sim"} style={{ "--i": i } as CSSProperties}>
                <button type="button" className="card-go" aria-label={p.name} onClick={() => onOpen(p.entity_key)} />
                <div className="sim-h"><Tile kind={cuisineKind(p.cuisine)} size={34} /><Ring pct={p.pct} size={40} width={3.5} /></div>
                <h3 className="name">{p.name}</h3>
                <p className="meta">{whereLine(p.cuisine && cuisineLabel(p.cuisine), p.area) || " "}</p>
                <button type="button" className="sim-why" aria-expanded={open} aria-controls={id} aria-label={whyLabel(p)} data-tip="Comments that say this" onClick={() => setAsked(open ? null : p)}>
                  <span>{sharedWords(p.reasons)}</span><Icon name="down" size={14} />
                </button>
              </li>
            );
          })}
        </ul>
        <button type="button" className="rail-b left" tabIndex={-1} aria-label="Back" onClick={() => slide(-1)}><Icon name="left" /></button>
        <button type="button" className="rail-b right" tabIndex={-1} aria-label="More places" onClick={() => slide(1)}><Icon name="right" /></button>
      </div>
      <div className={asked ? "fold on" : "fold"} id={id}>
        <div>{shown && <Said key={shown.entity_key} entityKey={entityKey} name={name} match={shown} />}</div>
      </div>
    </section>
  );
}

/** What was said of each of the two, the match's first: this place's
 *  comments are a tab away, the match's are what the reader does not know. */
function Said({ entityKey, name, match }: { entityKey: string; name: string; match: SimilarPlace }) {
  const [tries, setTries] = useState(0);
  const read = useFetch(`${currentCity()}|${entityKey}|${match.entity_key}|${tries}`, () => api.similarSaid(entityKey, match.entity_key));
  const said = read.current ? read.data : null;
  if (read.error) {
    return (
      <p className="none" role="alert">
        The comments could not be loaded. <button type="button" className="textlink" onClick={() => setTries((n) => n + 1)}>Try again</button>
      </p>
    );
  }
  if (!said) return <ul className="cmts sim-said" aria-busy="true">{[0, 1].map((i) => <li key={i} className="cmt cmt-skel"><span className="skel" /><span className="skel" /></li>)}</ul>;
  const sides = [{ of: match.name, side: "there" as const }, { of: name, side: "here" as const }].filter(({ side }) => said[side].length);
  return (
    <div className="sim-said">
      {sides.map(({ of, side }) => (
        <section key={side}>
          <h3>{of}</h3>
          <ul className="cmts">{said[side].map((m, i) => <CommentCard key={m.mention_id} mention={m} name={of} terms={wordsOf(match.reasons, side)} turn={i} />)}</ul>
        </section>
      ))}
      {/* Every one of them has gone since this was worked out: deleted from Reddit,
          read again and found to say something else, or its place merged into another. */}
      {!sides.length && <p className="none">These comments are no longer available.</p>}
    </div>
  );
}
