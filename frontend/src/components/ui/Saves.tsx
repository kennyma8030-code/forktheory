import { useEffect, useRef, useState } from "react";
import type { MyPlace, MyStatus } from "../../api/types";
import { currentCity } from "../../state/city";
import { signInHref, useMine } from "../../state/mine";
import { dayShort, levelLabel, type PlaceBase } from "../../lib/mine";
import type { IconName } from "../../lib/icons";
import { Icon } from "../Icon";
import { setKept } from "./RatePop";

/** What has to be known of a place to keep it before the API has answered. */
export type Keepable = Pick<MyPlace, "entity_key"> & PlaceBase;

const MARKS: { status: MyStatus; icon: IconName; label: string; on: string }[] = [
  { status: "want", icon: "wishlist", label: "Wishlist", on: "On your wishlist" },
  { status: "been", icon: "check", label: "Visited", on: "Visited" },
];

/** "Great, Nov 2": what the reader made of a visit, as far as they said. */
const visit = (p: MyPlace): string =>
  [levelLabel(p.ratings.overall) ?? "Visited", dayShort(p.visited_on, new Date().getFullYear())].filter(Boolean).join(", ");

/**
 * The reader's two marks on a place, beside its name wherever it is listed:
 * a bookmark for the wishlist and a check for visited. Pressing the check
 * asks how it was (RatePop). For a reader who is not signed in either one
 * goes to sign in, and where the site has no sign-in there is nothing.
 */
export function Saves({ place }: { place: Keepable }) {
  const city = currentCity();
  const mine = useMine();
  const kept = mine.city === city ? mine.byKey.get(place.entity_key) ?? null : null;
  // Only a mark the reader has just made bounces, not every one on a page that loads.
  const [popped, setPopped] = useState<MyStatus | null>(null);
  const was = useRef<{ key: string; status: MyStatus | null; ready: boolean }>({ key: place.entity_key, status: kept?.status ?? null, ready: mine.loaded });
  const status = kept?.status ?? null;
  useEffect(() => {
    const before = was.current;
    was.current = { key: place.entity_key, status, ready: mine.loaded };
    setPopped(before.key === place.entity_key && before.ready && mine.loaded && status && before.status !== status ? status : null);
  }, [place.entity_key, status, mine.loaded]);

  if (!mine.me?.sign_in) return null;
  const known = !mine.me.email || (mine.city === city && mine.loaded);
  return (
    <span className="saves">
      {MARKS.map((m) => {
        const on = status === m.status;
        // One the board no longer holds can be let go of, and not kept any other way.
        if (!on && kept && !kept.on_board) return null;
        return (
          <button
            key={m.status} type="button" className={`save ${m.status}${popped === m.status ? " pop" : ""}`} aria-pressed={on} disabled={!known}
            aria-label={`${m.label}: ${place.name}`} data-tip={on ? (m.status === "been" && kept ? visit(kept) : m.on) : m.label}
            onClick={(e) => {
              e.stopPropagation();
              if (!mine.me?.email) window.location.assign(signInHref());
              else setKept(place, on ? null : m.status, e.currentTarget);
            }}
          >
            <span className="save-i"><Icon name={m.icon} size={16} /></span>
          </button>
        );
      })}
    </span>
  );
}
