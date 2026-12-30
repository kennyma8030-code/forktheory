import type { MyPlace } from "../../api/types";
import { useLinger } from "../../hooks/useLinger";
import { PARTS, dayShort } from "../../lib/mine";
import { currentCity } from "../../state/city";
import { useMine } from "../../state/mine";
import { Icon } from "../Icon";
import { LevelWord } from "../ui/LevelWord";
import { openRate } from "../ui/RatePop";
import type { Keepable } from "../ui/Saves";

/** How long it takes to fold away (styles/ui.css .fold). */
const FOLD_MS = 360;

/**
 * What the reader made of a place they have been to, over what everybody
 * else did. It is theirs alone: it is never added to a score and nobody else
 * is shown it. It folds open as the place is marked visited, and shut again.
 */
export function Yours({ place }: { place: Keepable }) {
  const mine = useMine();
  const kept = mine.city === currentCity() ? mine.byKey.get(place.entity_key) : undefined;
  const been = kept?.status === "been" ? kept : null;
  const shown = useLinger(been, FOLD_MS);
  return (
    <div className={been ? "fold on" : "fold"}>
      <div>{shown && <Visit visit={shown} place={place} />}</div>
    </div>
  );
}

function Visit({ visit, place }: { visit: MyPlace; place: Keepable }) {
  const level = visit.ratings.overall;
  const day = dayShort(visit.visited_on, new Date().getFullYear());
  // The lesser ratings, for whichever of them the reader gave.
  const rest = PARTS.flatMap(({ key, label }) => {
    const said = visit.ratings[key];
    return said == null ? [] : [{ key, label, said }];
  });
  return (
    <section className="yours" aria-label="Your visit">
      <div className="yours-h">
        {level == null && <Icon name="visited" size={22} />}
        <h2>{level == null ? "Visited" : <LevelWord level={level} />}</h2>
        {day && <span className="meta">{day}</span>}
        <button type="button" className="icon-btn sm" aria-label="Edit your rating" data-tip="Edit" onClick={(e) => openRate(place, e.currentTarget)}>
          <Icon name="edit" size={16} />
        </button>
      </div>
      {rest.length > 0 && <p className="yours-rest">{rest.map((r) => <span key={r.key}>{r.label} <LevelWord level={r.said} lower /></span>)}</p>}
      {visit.note && <p className="yours-note">{visit.note}</p>}
    </section>
  );
}
