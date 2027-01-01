import { useId } from "react";

import drawn from "../../plate.svg?raw";

/** The loading screen's ft on its plate (index.html has its styles), standing
 *  still: what a page with nothing on it, or one to sign in for, has over its
 *  words. The drawing's shades are found by id, so each copy has its own: one
 *  on a page that is hidden would take the colour out of the rest. */
export function Plate({ size = 128 }: { size?: number }) {
  const own = `pg${useId().replace(/\W/g, "")}-`;
  return <span className="plate still" aria-hidden="true" style={{ width: size, height: size }} dangerouslySetInnerHTML={{ __html: drawn.replace(/pg-/g, own) }} />;
}
