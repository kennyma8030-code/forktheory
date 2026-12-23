import type { CSSProperties } from "react";
import { FOOD_ART, type FoodKind } from "../../lib/food";

/** A food's own coloured picture (lib/food.ts). */
export function Food({ kind, size = 30 }: { kind: FoodKind; size?: number }) {
  return (
    <svg
      className="food" aria-hidden="true" width={size} height={size} viewBox="0 0 16 16"
      dangerouslySetInnerHTML={{ __html: FOOD_ART[kind] }}
    />
  );
}

/** The same where a restaurant is listed: it lifts a little with its card. */
export function Tile({ kind, size = 42 }: { kind: FoodKind; size?: number }) {
  return <span className="tile" style={{ "--size": `${size}px` } as CSSProperties}><Food kind={kind} size={size} /></span>;
}
