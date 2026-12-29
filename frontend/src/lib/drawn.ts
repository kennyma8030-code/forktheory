// Whether the map has been drawn once, for what must not compete with it.
//
// On a slow connection the map's worker and tiles are still on their way long
// after the list is up, and a city's names (220 KB) asked for beside them
// put the first pins back by a second or more (hooks/useAhead.ts).

/** Where there is no map to wait for: a browser without WebGL, tiles that never come. */
const LONGEST_MS = 8_000;

let tell: () => void;
const drawn = new Promise<void>((resolve) => void (tell = resolve));

/** Said by the map, once its tiles are on the screen. */
export const mapIsDrawn = (): void => tell();

/** Resolves when it has been, or after `longest` ms without it. */
export function whenDrawn(longest = LONGEST_MS): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, longest);
    // Cleared, because Node stays up for a timer nobody waits for any more:
    // the tests took a minute longer for it.
    void drawn.then(() => {
      clearTimeout(timer);
      resolve();
    });
  });
}
