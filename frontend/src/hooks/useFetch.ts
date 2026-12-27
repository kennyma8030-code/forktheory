import { useEffect, useRef, useState } from "react";
import { fetchView, type FetchInner, type FetchState } from "../lib/fresh";

export type { FetchState } from "../lib/fresh";

/**
 * Loads whenever `key` changes and aborts the request it replaces.
 * The previous data stays in place while the next request is in flight,
 * so a list can fade instead of blanking -- but it is labelled with its own
 * key, and a failure clears it: after an error there is nothing from an
 * earlier key left to render under the new one. A null key means "nothing
 * to load".
 *
 * `load` is handed `show`, for an answer from an earlier visit to draw while
 * it gets today's (api/client.ts reread). That is an answer like any other,
 * marked `refreshing` until the promise settles.
 *
 * `peek` is for an answer that may already be in hand: if it returns one for
 * the key, the hook starts from it, in the same render, with no request and
 * no loading state. Without it a promise that is already settled still
 * resolves a tick late, and the screen would show one frame of loading.
 * `peek` must be cheap and must not return undefined for a real answer.
 */
export function useFetch<T>(
  key: string | null, load: (signal: AbortSignal, show: (kept: T) => void) => Promise<T>, peek?: () => T | undefined,
): FetchState<T> {
  const [state, setState] = useState<FetchInner<T>>({ key: null, data: null, dataKey: null, error: null, loading: false });
  const loadRef = useRef(load);
  loadRef.current = load;
  const peekRef = useRef(peek);
  peekRef.current = peek;

  useEffect(() => {
    if (key === null) {
      setState({ key: null, data: null, dataKey: null, error: null, loading: false });
      return;
    }
    const have = peekRef.current?.();
    if (have !== undefined) {
      setState({ key, data: have, dataKey: key, error: null, loading: false });
      return;
    }
    const ctl = new AbortController();
    setState((s) => ({ ...s, key, error: null, loading: true }));
    const show = (data: T) => {
      if (!ctl.signal.aborted) setState({ key, data, dataKey: key, error: null, loading: false, refreshing: true });
    };
    loadRef.current(ctl.signal, show).then(
      (data) => {
        if (!ctl.signal.aborted) setState({ key, data, dataKey: key, error: null, loading: false });
      },
      (e: unknown) => {
        if (ctl.signal.aborted) return;
        setState({ key, data: null, dataKey: null, error: e instanceof Error ? e.message : String(e), loading: false });
      },
    );
    return () => ctl.abort();
  }, [key]);

  const have = key !== null && state.dataKey !== key ? peek?.() : undefined;
  if (key !== null && have !== undefined) return fetchView({ key, data: have, dataKey: key, error: null, loading: false }, key);
  return fetchView(state, key);
}
