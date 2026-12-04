import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import { failureOf, loadTurns, messagesFor, saveTurns, storeKey, type Turn } from "../lib/ask";

const sessionStore = (): Storage | null => {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
};

/**
 * An Ask conversation in one city, opened by `question` (route.ask); a null
 * question is no conversation.
 *
 * Asked for once, in App, as the search is: the panel that draws it is taken
 * down on a phone while a restaurant is open, and the follow-ups, which live
 * only here, must still be there when it comes back.
 *
 * One request at a time. Each sends the whole conversation answered so far
 * (lib/ask.ts messagesFor), because the server keeps nothing between them.
 * Stopping aborts the request; a new opening question, another city or
 * leaving Ask aborts it too. Answered turns are kept for the tab's session
 * (lib/ask.ts saveTurns), so a reload shows them again without asking.
 */
export function useAsk(city: string, question: string | null) {
  const id = question ? storeKey(city, question) : null;
  const [conv, setConv] = useState<{ id: string | null; turns: Turn[] }>({ id: null, turns: [] });
  const ctl = useRef<AbortController | null>(null);
  // The conversation now on screen, so an answer for one left behind is dropped.
  const live = useRef<string | null>(null);

  const run = useCallback((key: string, turns: Turn[]) => {
    ctl.current?.abort();
    const c = new AbortController();
    ctl.current = c;
    const index = turns.length - 1;
    setConv({ id: key, turns });
    const settle = (t: Turn) => {
      if (c.signal.aborted || live.current !== key) return;
      setConv((s) => {
        if (s.id !== key) return s;
        const next = s.turns.map((x, i) => (i === index ? t : x));
        if (t.state === "done") saveTurns(sessionStore(), key, next);
        return { id: key, turns: next };
      });
    };
    const q = turns[index].question;
    api.ask({ messages: messagesFor(turns, index) }, c.signal, city).then(
      (reply) => settle({ question: q, state: "done", reply }),
      (e: unknown) => {
        if (c.signal.aborted) return;
        const status = e instanceof ApiError ? e.status : 0;
        settle({ question: q, state: "failed", failure: failureOf(status, e instanceof Error ? e.message : null) });
      },
    );
  }, [city]);

  useEffect(() => {
    live.current = id;
    if (!id || !question) {
      ctl.current?.abort();
      setConv({ id: null, turns: [] });
      return;
    }
    const kept = loadTurns(sessionStore(), id);
    if (kept) {
      ctl.current?.abort();
      setConv({ id, turns: kept });
    } else {
      run(id, [{ question, state: "waiting", started: Date.now() }]);
    }
    return () => ctl.current?.abort();
  }, [id, question, run]);

  const turns = conv.id === id ? conv.turns : [];
  const last = turns[turns.length - 1];
  const waiting = last?.state === "waiting";

  /** A follow-up, after the last answer. Ignored while one is on its way. */
  const follow = useCallback((text: string) => {
    const q = text.trim();
    if (!id || !q || waiting) return;
    run(id, [...turns, { question: q, state: "waiting", started: Date.now() }]);
  }, [id, turns, waiting, run]);

  /** The last question again, after it failed or was stopped. */
  const retry = useCallback(() => {
    if (!id || !last || (last.state !== "failed" && last.state !== "stopped")) return;
    run(id, [...turns.slice(0, -1), { question: last.question, state: "waiting", started: Date.now() }]);
  }, [id, turns, last, run]);

  /** Stops waiting: the request is aborted and the turn says it was stopped. */
  const stop = useCallback(() => {
    if (!waiting) return;
    ctl.current?.abort();
    setConv((s) => ({ ...s, turns: s.turns.map((t, i) => (i === s.turns.length - 1 && t.state === "waiting" ? { question: t.question, state: "stopped" } : t)) }));
  }, [waiting]);

  return { turns, waiting, follow, retry, stop };
}

export type AskState = ReturnType<typeof useAsk>;
