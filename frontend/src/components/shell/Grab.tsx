import type { KeyboardEvent } from "react";
import type { Rest } from "../../lib/layout";

const UP: Record<Rest, Rest> = { peek: "half", half: "full", full: "full" };
const DOWN: Record<Rest, Rest> = { peek: "peek", half: "peek", full: "half" };

/**
 * The handle on a phone's sheet. A tap puts the list away, or brings it back,
 * and the arrow keys go through all three heights. Dragging it is the whole
 * sheet's doing (hooks/useSheet.ts).
 */
export function Grab({ rest, onRest }: { rest: Rest; onRest: (rest: Rest) => void }) {
  const key = (e: KeyboardEvent) => {
    if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
    e.preventDefault();
    onRest((e.key === "ArrowUp" ? UP : DOWN)[rest]);
  };
  return (
    <button
      type="button" className="grab" aria-expanded={rest !== "peek"} aria-label={rest === "peek" ? "Show the list" : rest === "full" ? "Lower the list" : "Hide the list"}
      onClick={() => onRest(rest === "peek" ? "half" : DOWN[rest])} onKeyDown={key}
    />
  );
}
