// How much snow a window gets, and when to let up. Pure, so it can be tested
// (frontend/tests); what draws it is components/snow/fall.ts.

/** One flake for about this much window, in px²: most of them far off and
 *  a pixel or two across, as in a real fall. */
const AREA = 1150;
const MOST = 1700;

export const flakesFor = (width: number, height: number): number => Math.min(MOST, Math.round((width * height) / AREA));

/** The share of the flakes drawn, and the most pixels to a CSS pixel, from
 *  the whole fall down to what any machine can draw beside its other work. */
export const LEVELS = [{ share: 1, sharp: 1.5 }, { share: 0.6, sharp: 1 }, { share: 0.3, sharp: 1 }];

/** A frame this late, in ms, is one the reader could have seen dropped. */
const LATE = 24;
/** So many are looked at together: one slow moment (a list arriving, the map
 *  setting off) is not the snow's doing. */
const LOOKED_AT = 90;

/** Counts the gaps between frames, and says when enough of the last lot came
 *  late that the fall should thin. A gap over a quarter of a second is the
 *  page having been away, and says nothing. */
export function frameWatch(): (gap: number) => boolean {
  let seen = 0;
  let late = 0;
  return (gap) => {
    if (gap > 250) return false;
    seen++;
    if (gap > LATE) late++;
    if (seen < LOOKED_AT) return false;
    const heavy = late > LOOKED_AT / 3;
    seen = late = 0;
    return heavy;
  };
}
