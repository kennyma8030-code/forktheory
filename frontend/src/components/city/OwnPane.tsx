import { useRef } from "react";
import type { MyPlace } from "../../api/types";
import { useReveal } from "../../hooks/useReveal";
import { levelLabel } from "../../lib/mine";
import { Icon } from "../Icon";
import { Count } from "../ui/Count";
import { Food } from "../ui/Food";
import { Glide } from "../ui/Glide";
import { Pane } from "../ui/Pane";
import { Smile } from "../ui/Smile";
import { CardSkeletons, PlaceCard } from "./PlaceCard";

interface Props {
  /** Which of the reader's two lists this is. */
  view: "been" | "want";
  places: MyPlace[];
  /** Whether the reader's places have come yet. */
  loaded: boolean;
  /** Whether they could not be read. */
  failed: boolean;
  onRetry: () => void;
  hot: string | null;
  onHot: (key: string | null) => void;
  selected: string | null;
  onOpen: (key: string) => void;
}

export const LIST_NAME = { been: "Visited", want: "Wishlist" } as const;

/**
 * One of the reader's own two lists in this city, in the ranking's place and
 * drawn with its cards, the last one changed first. What the reader made of a
 * place stands under it, in their own words where they left some.
 *
 * A place the board no longer holds is still listed, by the name it was kept
 * under, but opens nothing: there is no page left for it.
 */
export function OwnPane({ view, places, loaded, failed, onRetry, hot, onHot, selected, onOpen }: Props) {
  const title = LIST_NAME[view];
  const box = useRef<HTMLDivElement | null>(null);
  useReveal(box, selected);
  return (
    <Pane className="p-own" box={box} label={title} head={<div className="head-top"><h1 className="title">{title}</h1>{loaded && <Count n={places.length} />}</div>}>
      {failed ? (
        <div className="empty" role="alert">
          <h2>Your places could not be loaded</h2>
          <button type="button" className="btn" onClick={onRetry}><Icon name="refresh" />Try again</button>
        </div>
      ) : loaded && places.length === 0 ? (
        <div className="empty">
          <Food kind="plate" size={56} />
          <h2>Nothing here yet</h2>
        </div>
      ) : (
        <Glide by={places.map((p) => p.entity_key).join("|")} className="cards">
          {places.map((p, n) => {
            const said = levelLabel(p.ratings.overall);
            return (
              <PlaceCard
                key={p.entity_key} place={p} area={null} turn={Math.min(n, 6)} gone={!p.on_board}
                why={!p.on_board ? "No longer on the list" : view === "been" && (said || p.note) ? (
                  <span className="own-said">{p.ratings.overall != null && <><Smile level={p.ratings.overall} size={18} /><span>{said}</span></>}{p.note && <span className="own-note">{p.note}</span>}</span>
                ) : null}
                open={selected === p.entity_key} hot={hot === p.entity_key} onOpen={onOpen} onHot={onHot}
              />
            );
          })}
          {!loaded && <CardSkeletons n={4} />}
        </Glide>
      )}
    </Pane>
  );
}
