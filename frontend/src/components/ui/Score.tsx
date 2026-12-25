import type { CSSProperties } from "react";
import type { RatedKey } from "../../api/types";
import { outOfTen, quality } from "../../lib/rating";

interface Props {
  /** The whole percent who were positive; null with too few voices to say. */
  pct: number | null;
  /** What is scored, when it is not the place as a whole: its colour is read
   *  against the city's average for that thing (App.tsx --avg-*). */
  of?: RatedKey;
}

const shade = ({ pct, of = "overall" }: Props) =>
  (pct == null ? {} : { ...quality(pct), ...(of === "overall" ? {} : { "--q-avg": `var(--avg-${of}, 70)` }) }) as CSSProperties;

const said = (pct: number | null) => (pct == null ? "Too few ratings for a score" : `${outOfTen(pct)} out of 10`);

/** A score as a number out of ten, coloured by how good it is. A big one
 *  stands alone on a card, so it says what it is out of. */
export function Score({ pct, of, big }: Props & { big?: boolean }) {
  return (
    <b className={`score ${big ? "big " : ""}${pct == null ? "none" : "q"}`} style={shade({ pct, of })} {...(big && { role: "img", "aria-label": said(pct) })}>
      {pct == null ? "–" : outOfTen(pct)}
    </b>
  );
}

/** A score in a ring filled as far as it goes. */
export function Ring({ pct, of, size = 50, width = 4 }: Props & { size?: number; width?: number }) {
  const r = (size - width) / 2, full = 2 * Math.PI * r;
  const style = { ...shade({ pct, of }), "--size": `${size}px`, "--full": full.toFixed(1), "--off-at": (full * (1 - (pct ?? 0) / 100)).toFixed(1) } as CSSProperties;
  return (
    <span className={pct == null ? "ring none" : "ring q-ring"} role="img" aria-label={said(pct)} style={style}>
      <svg aria-hidden="true" viewBox={`0 0 ${size} ${size}`}>
        <circle className="ring-t" cx={size / 2} cy={size / 2} r={r} strokeWidth={width} />
        {pct != null && pct > 0 && <circle className="ring-v" cx={size / 2} cy={size / 2} r={r} strokeWidth={width} />}
      </svg>
      <b>{pct == null ? "–" : outOfTen(pct)}</b>
    </span>
  );
}
