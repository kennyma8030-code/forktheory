import { memo, type CSSProperties, type ReactNode } from "react";
import type { RatedKey } from "../../api/types";
import { cuisineLabel } from "../../lib/cuisine";
import { Price } from "../ui/Price";
import { Saves, type Keepable } from "../ui/Saves";
import { Score } from "../ui/Score";

interface Props {
  place: Keepable;
  /** Where it is: its neighborhood, or the wider area when that is all there is. */
  area: string | null | undefined;
  /** The score it shows, when it is not the place's own as a whole. */
  score?: { pct: number | null; of: RatedKey };
  /** Its price tier, on a ranked list. */
  price?: string | null;
  /** A line or two under the name. */
  why?: ReactNode;
  /** Its place among the ones that arrive together, which it waits its turn by. */
  turn?: number;
  open: boolean;
  /** The pointer is on it or on its pin. */
  hot: boolean;
  /** For a place the board no longer holds, which has no page to open. */
  gone?: boolean;
  onOpen: (key: string) => void;
  onHot: (key: string | null) => void;
}

/**
 * A restaurant as a list shows it: its name, price and score, a line or two
 * on why, and at its foot what it is, where it is and the reader's two marks.
 * Without a why there is no line to stand under, so the foot moves up to the
 * name, and with nothing to put in a foot the marks join the name or the why.
 * Memoised because a list runs to hundreds of cards and the pointer moving
 * over them changes only two.
 *
 * The whole card opens the place. It holds buttons of its own, and a button
 * cannot hold another, so what opens it is a button laid under them.
 */
export const PlaceCard = memo(function PlaceCard({ place, area, score, price, why, turn = 0, open, hot, gone, onOpen, onHot }: Props) {
  const key = place.entity_key, cuisine = place.cuisine && cuisineLabel(place.cuisine), foot = !!(cuisine || area);
  return (
    <li
      className={`card${open ? " open" : ""}${hot ? " hot" : ""}${gone ? " gone" : ""}${why ? "" : foot ? " brief" : " only"}`} data-key={key} style={{ "--i": turn } as CSSProperties}
      onPointerEnter={(e) => e.pointerType === "mouse" && onHot(key)} onPointerLeave={(e) => e.pointerType === "mouse" && onHot(null)}
    >
      {!gone && (
        <button
          type="button" className="card-go" aria-label={place.name} aria-current={open || undefined} onClick={() => onOpen(key)}
          onFocus={(e) => e.currentTarget.matches(":focus-visible") && onHot(key)} onBlur={() => onHot(null)}
        />
      )}
      <div className="card-head">
        <div className="name-l"><h2 className="name">{place.name}</h2><Price tier={price} /></div>
        {!why && !foot && <Saves place={place} />}
        <Score big pct={score ? score.pct : place.pct} of={score?.of} />
      </div>
      {why && (foot ? <p className="why">{why}</p> : <div className="why-l"><p className="why">{why}</p><Saves place={place} /></div>)}
      {foot && (
        <div className="card-foot">
          {/* Where both do not fit, a long cuisine gives way before the neighborhood. */}
          {cuisine && <span className={cuisine.length > 9 ? "cui long" : "cui"}>{cuisine}</span>}
          {area && <span className="area">{area}</span>}
          <Saves place={place} />
        </div>
      )}
    </li>
  );
});

/** Where cards will be, while a list is on its way. */
export function CardSkeletons({ n = 6 }: { n?: number }) {
  return (
    <>
      {Array.from({ length: n }, (_, i) => (
        <li key={i} className="card ghost-card" aria-hidden="true" style={{ "--i": i } as CSSProperties}>
          <span className="skel" /><span className="skel" /><span className="skel" />
        </li>
      ))}
    </>
  );
}
