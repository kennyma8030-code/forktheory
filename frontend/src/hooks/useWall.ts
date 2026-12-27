import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { LedgerItem } from "../api/types";
import { NO_BOARD_FILTERS } from "../lib/paths";
import { sortOf } from "../lib/sorts";
import { wallPlaces, wallPool, wallQuotes, type WallCard } from "../lib/wall";
import { HOME } from "../state/city";
import { DEFAULT_FILTERS } from "../state/filters";

// The most the feed gives at once: of these, a couple of dozen read well as one line.
const FEED = 200;

const quiet = <T,>(p: Promise<T>, fallback: T): Promise<T> => p.catch(() => fallback);

/**
 * The cards for the landing page's wall: New York's recent comments that
 * name a place, and the top of two of its rankings. Read once per visit and
 * dealt out when everything has answered, because cards arriving one source
 * at a time would make the columns jump. A source that fails is left out;
 * if they all do the wall is simply empty behind the title.
 * `settled` says they have all answered, well or not, because an empty pool
 * cannot tell a wall that failed from one still being fetched.
 */
export function useWall(enabled: boolean): { pool: WallCard[]; settled: boolean } {
  const [pool, setPool] = useState<WallCard[]>([]);
  const [settled, setSettled] = useState(false);

  useEffect(() => {
    if (!enabled || pool.length) return;
    const ctl = new AbortController();
    const talkedAbout: Promise<LedgerItem[]> = quiet(
      api.ledger({ ...DEFAULT_FILTERS, category: "top", window: sortOf("talked").window }, ctl.signal, 12, HOME)
        .then((d) => d.items),
      [],
    );
    Promise.all([
      quiet(api.feed({ placesOnly: true, limit: FEED }, ctl.signal, HOME).then((d) => d.items), []),
      quiet(api.boards("top", 30, NO_BOARD_FILTERS, ctl.signal, 12, HOME).then((d) => d.items), []),
      talkedAbout,
    ]).then(([feed, loved, talked]) => {
      if (ctl.signal.aborted) return;
      setSettled(true);
      setPool(wallPool(wallQuotes(feed, HOME), [wallPlaces("loved", loved), wallPlaces("talked", talked)]));
    });
    return () => ctl.abort();
  }, [enabled, pool.length]);

  return { pool, settled };
}
