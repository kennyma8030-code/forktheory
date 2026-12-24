import { memo, type CSSProperties, type ReactNode } from "react";
import type { RatedKey } from "../../api/types";
import { cuisineKind, cuisineLabel } from "../../lib/cuisine";
import { whereLine } from "../../lib/format";
import { Tile } from "../ui/Food";
import { Price } from "../ui/Price";
import { Saves, type Keepable } from "../ui/Saves";
import { Ring } from "../ui/Score";

interface Props {
  place: Keepable;
  /** Its place in the list; absent where the list is in no order of merit. */
  rank?: number;
  /** Where it is: its neighborhood, or the wider area when that is all there is. */
  area: string | null | undefined;
  /** The score in the ring, when it is not the place's own as a whole. */
  score?: { pct: number | null; of: RatedKey };
  /** Its price tier, on a ranked list. */
  price?: string | null;
  /** One line under the name. */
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
 * A restaurant as a list shows it: what it is, one line on why, and its
 * score. Memoised because a list runs to hundreds of cards and the pointer
 * moving over them changes only two.
 *
 * The whole card opens the place. It holds buttons of its own, and a button
 * cannot hold another, so what opens it is a button laid under them.
 */
export const PlaceCard = memo(function PlaceCard({ place, rank, area, score, price, why, turn = 0, open, hot, gone, onOpen, onHot }: Props) {
  const key = place.entity_key;
  return (
    <li
      className={`card${open ? " open" : ""}${hot ? " hot" : ""}${gone ? " gone" : ""}${rank == null ? " bare" : ""}`} data-key={key} style={{ "--i": turn } as CSSProperties}
      onPointerEnter={(e) => e.pointerType === "mouse" && onHot(key)} onPointerLeave={(e) => e.pointerType === "mouse" && onHot(null)}
    >
      {!gone && (
        <button
          type="button" className="card-go" aria-label={place.name} aria-current={open || undefined} onClick={() => onOpen(key)}
          onFocus={(e) => e.currentTarget.matches(":focus-visible") && onHot(key)} onBlur={() => onHot(null)}
        />
      )}
      <div className="card-head">
        {rank != null && <span className="rank">{rank}</span>}
        <Tile kind={cuisineKind(place.cuisine)} />
        <div className="who">
          <div className="name-l"><h2 className="name">{place.name}</h2><Saves place={place} /></div>
          <div className="meta-l"><p className="meta">{whereLine(place.cuisine && cuisineLabel(place.cuisine), area) || " "}</p><Price tier={price} /></div>
        </div>
        <Ring pct={score ? score.pct : place.pct} of={score?.of} />
      </div>
      {why && <p className="why">{why}</p>}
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
