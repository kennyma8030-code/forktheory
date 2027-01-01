import { Icon } from "../Icon";

/** The handle on the list's side edge, which puts the whole list away for the
 *  map's sake and, left standing at the side bar, brings it back. A phone's
 *  sheet has a handle of its own (Grab.tsx). */
export function Fold({ shut, onFlip }: { shut: boolean; onFlip: () => void }) {
  const says = shut ? "Show the list" : "Hide the list";
  return (
    <button type="button" className="tuck" aria-expanded={!shut} aria-label={says} data-tip={says} onClick={onFlip}>
      <Icon name="left" size={16} stroke={2.4} />
    </button>
  );
}
