import { useCallback, useState } from "react";
import { api } from "../api/client";
import type { SearchResponse } from "../api/types";
import { useFetch } from "./useFetch";

/**
 * The answer to a typed query in one city; a null query asks for nothing.
 *
 * Two requests, so nothing waits on a model: the fast answer is read from
 * the site's own vocabulary and shows at once. Only when it says the query
 * held words it could not explain is the full one asked for, and it replaces
 * the fast one when it lands. If the full one fails, the fast one stays,
 * with the server's own note that its words were matched as typed.
 *
 * Asked for once, in App, because two things draw it: the list in the panel
 * and the pins on the map.
 */
export function useSearch(city: string, query: string | null) {
  const [tries, setTries] = useState(0);
  const retry = useCallback(() => setTries((n) => n + 1), []);
  const fast = useFetch<SearchResponse>(query ? `${city}|fast|${query}|${tries}` : null, (signal, show) => api.search(query as string, "fast", signal, show));
  // useFetch keeps the last answer while the next loads; only the answer to
  // this query may be shown under it.
  const quick = fast.current ? fast.data : null;
  const wantFull = quick?.needs_model === true;
  const full = useFetch<SearchResponse>(wantFull ? `${city}|full|${query}` : null, (signal, show) => api.search(query as string, "full", signal, show));
  return {
    data: (full.current ? full.data : null) ?? quick,
    loading: fast.loading,
    /** The fast answer is showing and the full one is on its way. */
    reading: wantFull && full.loading,
    error: fast.error,
    /** Asks the same thing again, after it failed. */
    retry,
  };
}

export type SearchState = ReturnType<typeof useSearch>;
