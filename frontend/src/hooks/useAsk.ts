import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import type { AskEvent, AskStatus } from "../api/types";
import { arrival, failureOf, messagesFor, NO_PROGRESS, progressWith, saveTurns, storeKey, trimHistory, turnFor, type Turn } from "../lib/ask";
import { useFetch } from "./useFetch";

export const sessionStore = (): Storage | null => {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
};

/** Whether Ask is switched on (GET /api/ask/status): true or false once the
 *  server has said, null until then. A status that fails is off: the switch
 *  and the offer are shown only when the server says it will answer. */
export function useAskEnabled(): boolean | null {
  const s = useFetch<AskStatus>("ask-status", () => api.askStatus());
  if (s.data) return s.data.enabled === true;
  return s.error ? false : null;
}

interface Conversation {
  /** lib/ask.ts storeKey: the city and the opening question. */
  id: string | null;
  turns: Turn[];
}

const NONE: Conversation = { id: null, turns: [] };

/**
 * An Ask conversation in one city, opened by `question` (route.ask); a null
 * question is no conversation.
 *
 * Asked for once, in App, as the search is: the panel that draws it is taken
 * down on a phone while a restaurant is open, and the follow-ups, which live
 * only here, must still be there when it comes back.
 *
 * Every request costs money, so one is made only from something the reader
 * did in this tab: asking from the box (`ask`, which App calls before it
 * puts the question in the URL), a follow-up, or asking again. Arriving at a
 * question any other way (a link, a reload, Back, a crawler) shows its
 * answered turns if this tab has them (lib/ask.ts saveTurns) and otherwise
 * the question alone, waiting for the reader's Ask. Nothing is asked from
 * an effect, so React's double mount in development cannot ask twice.
 *
 * One request at a time. Each sends the whole conversation answered so far
 * (lib/ask.ts messagesFor), because the server keeps nothing between them.
 * Stopping aborts it; so does leaving the question for another, or Ask.
 * While it runs the turn's `progress` follows the server's events: the
 * lookups made, and the answer's words as they are written.
 *
 * `dev` (?dev=1) asks each request for its whole flow too (AskResponse.trace).
 */
export function useAsk(city: string, question: string | null, dev = false) {
  const id = question ? storeKey(city, question) : null;
  const [conv, setConv] = useState<Conversation>(NONE);
  // The conversation as last set, read by the handlers and the effect
  // without waiting for a render, and written only through `put`.
  const now = useRef<Conversation>(NONE);
  const ctl = useRef<AbortController | null>(null);
  // Read when a request starts, so the handlers need not change with it.
  const traced = useRef(dev);
  traced.current = dev;

  const put = useCallback((c: Conversation) => {
    now.current = c;
    setConv(c);
  }, []);

  const run = useCallback((key: string, where: string, turns: Turn[]) => {
    ctl.current?.abort();
    const c = new AbortController();
    ctl.current = c;
    const index = turns.length - 1;
    const q = turns[index].question;
    put({ id: key, turns });
    const settle = (t: Turn) => {
      if (c.signal.aborted || now.current.id !== key) return;
      const next = now.current.turns.map((x, i) => (i === index ? t : x));
      put({ id: key, turns: next });
      if (t.state === "done") saveTurns(sessionStore(), key, next);
    };
    // Trimmed as the server would trim it, and the reader told when it was.
    const { messages, dropped } = trimHistory(messagesFor(turns, index));
    const progress = (e: AskEvent) => {
      if (c.signal.aborted || now.current.id !== key) return;
      const t = now.current.turns[index];
      if (t?.state !== "waiting") return;
      const next = now.current.turns.map((x, i) => (i === index ? { ...t, progress: progressWith(t.progress ?? NO_PROGRESS, e) } : x));
      put({ id: key, turns: next });
    };
    api.askStream({ messages }, progress, c.signal, where, traced.current).then(
      (reply) => settle(turnFor(q, reply, dropped)),
      (e: unknown) => {
        if (c.signal.aborted) return;
        // A TypeError from fetch is the network; anything else that is not
        // the API's own error is an answer that came but made no sense.
        const failure = e instanceof ApiError
          ? failureOf(e.status, e.message, e.unreadable)
          : e instanceof TypeError ? failureOf(0, null) : failureOf(200, null, true);
        settle({ question: q, state: "failed", failure });
      },
    );
  }, [put]);

  // The question on screen changed without a reader asking it here: show
  // what this tab already has for it, or the question alone. A question the
  // reader just asked is already the current one, so this leaves it be.
  useEffect(() => {
    if (now.current.id === id) return;
    ctl.current?.abort();
    if (!id || !question) return put(NONE);
    put({ id, turns: arrival(sessionStore(), city, question) });
  }, [id, city, question, put]);

  // Leaving the app altogether stops the wait. Requests start only after the
  // first mount, so the development double mount has nothing to abort yet.
  useEffect(() => () => ctl.current?.abort(), []);

  const turns = conv.id === id ? conv.turns : [];
  const last = turns[turns.length - 1];
  const waiting = last?.state === "waiting";

  /** The reader asked `text` from the box in `where`: always a fresh
   *  request, even for the question already on screen, which starts over. */
  const ask = useCallback((where: string, text: string) => {
    const q = text.trim();
    if (!q) return;
    run(storeKey(where, q), where, [{ question: q, state: "waiting", started: Date.now() }]);
  }, [run]);

  /** A follow-up, after the last answer. Ignored while one is on its way. */
  const follow = useCallback((text: string) => {
    const q = text.trim();
    if (!id || !q || waiting) return;
    run(id, city, [...turns, { question: q, state: "waiting", started: Date.now() }]);
  }, [id, city, turns, waiting, run]);

  /** The last question asked afresh: one that was never asked, failed or
   *  stopped, or one already answered that the reader wants answered again. */
  const again = useCallback(() => {
    if (!id || !last || last.state === "waiting") return;
    run(id, city, [...turns.slice(0, -1), { question: last.question, state: "waiting", started: Date.now() }]);
  }, [id, city, turns, last, run]);

  /** Stops waiting: the request is aborted and the turn says it was stopped.
   *  It stays stopped until the reader asks again. */
  const stop = useCallback(() => {
    if (!waiting) return;
    ctl.current?.abort();
    const c = now.current;
    put({ ...c, turns: c.turns.map((t, i) => (i === c.turns.length - 1 && t.state === "waiting" ? { question: t.question, state: "stopped" } : t)) });
  }, [waiting, put]);

  return { turns, waiting, ask, follow, again, stop };
}

export type AskState = ReturnType<typeof useAsk>;
