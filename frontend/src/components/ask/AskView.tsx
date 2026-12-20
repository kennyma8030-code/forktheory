import { Component, Fragment, lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { AskResponse, Mention } from "../../api/types";
import type { AskState } from "../../hooks/useAsk";
import { citationMention, draftText, placeLabel, type AskProgress, type Turn } from "../../lib/ask";
import { citationOrder, glue, parseAnswer, resolve, type Glued, type Inline } from "../../lib/askMarkup";
import { Icon } from "../Icon";
import { CommentCard } from "../place/Comments";
import "./Ask.css";

interface Props {
  /** The city's subreddit, said over the conversation. */
  subreddit: string;
  ask: AskState;
  /** Whether Ask is switched on (hooks/useAsk.ts useAskEnabled); null until known. */
  enabled: boolean | null;
  /** ?dev=1: the request's whole flow under "How this was found" (AskFlow). */
  dev: boolean;
  /** A place's own link, for a [p:] marker to point at. */
  placeHref: (key: string) => string;
  onOpen: (key: string) => void;
  /** Leaves Ask for the city's list. */
  onClose: () => void;
}

/** The element that scrolls `el`: the conversation on a desk, the whole
 *  sheet on a phone (city/City.css). */
function scrollerOf(el: HTMLElement): HTMLElement | null {
  for (let p = el.parentElement; p; p = p.parentElement) {
    const y = getComputedStyle(p).overflowY;
    if ((y === "auto" || y === "scroll") && p.scrollHeight > p.clientHeight) return p;
  }
  return null;
}

/**
 * An Ask conversation, in the panel where the ranking or a search's answer
 * would be: each question as a heading and its answer under it, the next
 * question appended below, and a box for a follow-up at the end. It is the
 * page's own type and boxes, not a chat window: no bubbles, no avatars, no
 * name for whatever is answering.
 */
export function AskView({ subreddit, ask, enabled, dev, placeHref, onOpen, onClose }: Props) {
  const { turns, waiting, follow, again, stop } = ask;
  const [draft, setDraft] = useState("");
  const scroller = useRef<HTMLDivElement>(null);
  const answered = turns.some((t) => t.state === "done");

  // Only a follow-up the reader has just sent is scrolled to, so it is seen
  // asked and its answer arrives under it. Coming back to a conversation (a
  // restaurant closed on a phone, a reload) leaves the reader's place alone.
  const sent = useRef(false);
  const count = turns.length;
  useEffect(() => {
    if (!sent.current) return;
    sent.current = false;
    const all = scroller.current?.querySelectorAll<HTMLElement>(".ask-turn");
    const turn = all?.[all.length - 1];
    const box = turn && scrollerOf(turn);
    if (!turn || !box) return;
    const top = turn.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop - 8;
    const smooth = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    box.scrollTo({ top, behavior: smooth ? "smooth" : "auto" });
  }, [count]);

  const send = (e: React.FormEvent) => {
    e.preventDefault();
    if (waiting || !draft.trim()) return;
    sent.current = true;
    follow(draft);
    setDraft("");
  };

  return (
    <div className="ask-panel">
      <div className="sr-head ask-head">
        <div className="sr-title">
          <p className="eyebrow">Asked of r/{subreddit}</p>
          <button type="button" className="textlink" onClick={onClose}>Back to the list</button>
        </div>
      </div>
      <div className="ask-scroll" ref={scroller}>
        {turns.map((t, i) => (
          <TurnView
            key={i} turn={t} first={i === 0} last={i === turns.length - 1} enabled={enabled} dev={dev}
            placeHref={placeHref} onOpen={onOpen} onAgain={again} onStop={stop}
          />
        ))}
        {answered && enabled && (
          // There once something has been answered, and kept there while
          // the next answer is on its way, so the focus is not thrown out of
          // the box; only sending waits. After a failure it is another way
          // on: a failed turn is not sent as part of the conversation.
          <form className="ask-follow" onSubmit={send}>
            <label className="sr" htmlFor="ask-follow">Ask a follow-up question</label>
            <input
              id="ask-follow" type="text" autoComplete="off" enterKeyHint="send" placeholder="Ask a follow-up"
              value={draft} onChange={(e) => setDraft(e.target.value)}
            />
            <button type="submit" className="ask-send" aria-label="Ask" disabled={waiting || !draft.trim()}>
              <Icon name="arrow" size={18} stroke={2.4} />
            </button>
          </form>
        )}
        {waiting && turns.length > 1 && <p className="sr" aria-live="polite">Asking the follow-up.</p>}
      </div>
    </div>
  );
}

interface TurnProps {
  turn: Turn;
  first: boolean;
  /** Only the last question can be asked again. */
  last: boolean;
  enabled: boolean | null;
  dev: boolean;
  placeHref: (key: string) => string;
  onOpen: (key: string) => void;
  onAgain: () => void;
  onStop: () => void;
}

function TurnView({ turn, first, last, enabled, dev, placeHref, onOpen, onAgain, onStop }: TurnProps) {
  const Q = first ? "h2" : "h3";
  const can = enabled === true && last;
  return (
    <section className="ask-turn" aria-label={turn.question}>
      <Q className="ask-q">{turn.question}</Q>
      {turn.state === "idle" ? (
        // A question arrived at by a link, a reload or Back is not asked by
        // itself: every answer costs, so the reader asks for it.
        <div className="ask-msg">
          {enabled === false ? (
            <p>Ask is not switched on yet.</p>
          ) : enabled === null ? (
            <p className="board-msg-sub">Checking whether Ask is on…</p>
          ) : (
            <>
              <p className="board-msg-sub">Not asked yet. An answer reads what people said and takes several seconds.</p>
              {can && <button type="button" className="pill solid" onClick={onAgain}>Ask</button>}
            </>
          )}
        </div>
      ) : turn.state === "waiting" ? (
        <Waiting started={turn.started} progress={turn.progress} onStop={onStop} />
      ) : turn.state === "done" ? (
        <Answer reply={turn.reply} dev={dev} placeHref={placeHref} onOpen={onOpen} onAgain={can ? onAgain : undefined} />
      ) : turn.state === "failed" ? (
        <>
          <div className="ask-msg" role="alert">
            <p>{turn.failure.message}</p>
            {turn.failure.detail && <p className="board-msg-sub">{turn.failure.detail}</p>}
            {can && turn.failure.retry && <button type="button" className="pill" onClick={onAgain}>Try again</button>}
          </div>
          {dev && (turn.failure.trace != null || turn.failure.trace_error) && (
            <StoppedFlow trace={turn.failure.trace} error={turn.failure.trace_error} />
          )}
        </>
      ) : (
        <div className="ask-msg">
          <p>Stopped before an answer came.</p>
          {can && <button type="button" className="pill" onClick={onAgain}>Ask again</button>}
        </div>
      )}
    </section>
  );
}

const TOOL_DOING: Record<string, string> = {
  search: "searching the comments", place: "looking up places", read: "reading comments in full",
  sql: "counting across the city", scan: "checking each place's comments",
};

/** What is happening now, in a sentence. */
function doing(p: AskProgress | undefined, secs: number): string {
  if (p?.text) return "Writing the answer.";
  if (p?.looking.length) {
    const what = [...new Set(p.looking.map((t) => TOOL_DOING[t] ?? t))];
    return `${what.join(", ").replace(/^./, (c) => c.toUpperCase())}.`;
  }
  if (p && p.steps.length > 0) return "Reading what came back.";
  return `Searching what people said and reading the comments that answer it. ${secs < 20 ? "An answer usually takes several seconds." : "Still reading: a question that needs more searches takes longer."}`;
}

/** The wait, said plainly: what is happening, how long it has been, and
 *  the way to stop it. Nothing else on the page waits for it. As the server
 *  says what it is doing the lookups are listed, and the answer is drawn as
 *  it is written. */
function Waiting({ started, progress, onStop }: { started: number; progress?: AskProgress; onStop: () => void }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, []);
  const secs = Math.max(0, Math.floor((now - started) / 1000));
  const steps = progress?.steps ?? [];
  const draft = progress?.text ? draftText(progress.text) : "";
  return (
    <div className="ask-wait">
      {steps.length > 0 && (
        <ol className="ask-steps ask-steps-live">
          {steps.map((s, i) => (
            <li key={i} className={s.error ? "ask-step failed" : "ask-step"}>
              <span className="ask-tool">{s.tool}</span>
              <span className="ask-sum">
                {s.error && <b>Failed: </b>}
                {s.summary}
              </span>
            </li>
          ))}
        </ol>
      )}
      {draft && <Draft text={draft} />}
      <div className="ask-wait-row">
        <span className="ask-secs" aria-hidden="true">{secs}s</span>
        <p role="status" className="ask-doing">{doing(progress, secs)}</p>
        <button type="button" className="pill" onClick={onStop}>Stop</button>
      </div>
      {!draft && (
        <div className="ask-skel" aria-hidden="true">
          <span className="skel" /><span className="skel" /><span className="skel" />
        </div>
      )}
    </div>
  );
}

/** An answer while it is being written: its paragraphs, lists and bold, the
 *  places by name, and no citations, since none has been checked yet. The
 *  finished answer replaces it. Hidden from screen readers, who are told
 *  once that it is being written and then read the answer whole. */
function Draft({ text }: { text: string }) {
  const blocks = useMemo(() => parseAnswer(text), [text]);
  const none = () => false;
  const draw = (xs: Inline[], path: string): ReactNode[] => resolve(xs, none).map((x, i) => {
    const k = `${path}.${i}`;
    if (x.t === "text") return <Fragment key={k}>{x.s}</Fragment>;
    if (x.t === "bold") return <b key={k}>{draw(x.kids, k)}</b>;
    if (x.t === "place") return <Fragment key={k}>{placeLabel(x.key)}</Fragment>;
    return null;
  });
  return (
    <div className="ask-answer ask-draft" aria-hidden="true">
      {blocks.map((b, i) => (b.t === "p" ? (
        <p key={i} className="ask-p">{draw(b.kids, `${i}`)}</p>
      ) : (
        <ul key={i} className="ask-list">
          {b.items.map((it, j) => <li key={j}><span className="ask-li">{draw(it, `${i}.${j}`)}</span></li>)}
        </ul>
      )))}
    </div>
  );
}

/** Which citation is open, and where: the block it was clicked in, and the
 *  list item within it, so its comment opens under the words that cite it. */
interface Opened { id: string; block: number; item: number }

const has = (o: object, k: string) => Object.prototype.hasOwnProperty.call(o, k);

interface AnswerProps {
  reply: AskResponse;
  dev: boolean;
  placeHref: (key: string) => string;
  onOpen: (key: string) => void;
  /** Asks the same question afresh; absent when it cannot be. */
  onAgain?: () => void;
}

function Answer({ reply, dev, placeHref, onOpen, onAgain }: AnswerProps) {
  // Everything drawn is derived from the reply, and again if it changes.
  const { blocks, order, mentions } = useMemo(() => {
    const citations = reply.citations ?? {};
    const known = (id: string) => has(citations, id);
    const blocks = parseAnswer(reply.answer).map((b) => (b.t === "p"
      ? { ...b, kids: resolve(b.kids, known) }
      : { ...b, items: b.items.map((it) => resolve(it, known)) }));
    const order = citationOrder(blocks, known);
    // One card's worth of comment per citation, made once, so the card's memo holds.
    const mentions = new Map<string, Mention>(order.map((id, n) => [id, citationMention(citations[id], n + 1)]));
    return { blocks, order, mentions };
  }, [reply]);
  const places = reply.places ?? {};
  const [open, setOpen] = useState<Opened | null>(null);
  const [how, setHow] = useState(false);

  const draw = (xs: Inline[], block: number, item: number, path: string, held = false): ReactNode[] => (held ? xs as Glued[] : glue(xs)).map((x, i) => {
    const k = `${path}.${i}`;
    if (x.t === "text") return <Fragment key={k}>{x.s}</Fragment>;
    if (x.t === "glue") return <span key={k} className="ask-glue">{draw(x.kids, block, item, k, true)}</span>;
    if (x.t === "bold") return <b key={k}>{draw(x.kids, block, item, k)}</b>;
    if (x.t === "place") {
      const p = has(places, x.key) ? places[x.key] : null;
      // A place the reply has no entry for keeps its words, unlinked.
      if (!p) return <Fragment key={k}>{placeLabel(x.key)}</Fragment>;
      return (
        <a
          key={k} className="ask-place" href={placeHref(p.entity_key)}
          onClick={(e) => {
            // A modified click opens the place's link elsewhere, as any link does.
            if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
            e.preventDefault();
            onOpen(p.entity_key);
          }}
        >
          {p.name}
        </a>
      );
    }
    const m = mentions.get(x.id);
    if (!m) return null;
    const n = order.indexOf(x.id) + 1;
    const on = open?.id === x.id && open.block === block && open.item === item;
    const by = m.author && m.author !== "[deleted]" ? ` by u/${m.author}` : "";
    return (
      <button
        key={k} type="button" className="ask-cite" aria-expanded={on} aria-label={`Comment ${n}${by}`}
        onClick={() => setOpen(on ? null : { id: x.id, block, item })}
      >
        {n}
      </button>
    );
  });

  const card = (block: number, item: number) => {
    if (!open || open.block !== block || open.item !== item) return null;
    const m = mentions.get(open.id);
    if (!m) return null;
    // Keyed by the comment, so one comment's unfolded text or extraction
    // view is not carried over to the next one opened in its place.
    return (
      <ol className="cmts ask-cmts">
        <CommentCard key={open.id} mention={m} dev={dev} />
      </ol>
    );
  };

  const steps = reply.steps ?? [];
  // ?dev=1 shows the request's whole flow in place of the list, when the
  // reply carries it (a turn kept across a reload does not).
  const flow = dev && reply.trace != null;
  return (
    <div className="ask-answer">
      {blocks.map((b, i) => (b.t === "p" ? (
        <Fragment key={i}>
          <p className="ask-p">{draw(b.kids, i, -1, `${i}`)}</p>
          {card(i, -1)}
        </Fragment>
      ) : (
        <ul key={i} className="ask-list">
          {b.items.map((it, j) => (
            <li key={j}>
              <span className="ask-li">{draw(it, i, j, `${i}.${j}`)}</span>
              {card(i, j)}
            </li>
          ))}
        </ul>
      )))}
      {blocks.length === 0 && <p className="ask-p">No answer came back.</p>}
      {(reply.notes ?? []).map((n, i) => <p key={i} className="sr-note">{n}</p>)}
      {(steps.length > 0 || flow || onAgain) && (
        <div className="ask-how">
          <div className="ask-how-row">
            {(steps.length > 0 || flow) && (
              <button type="button" className="ask-how-btn" aria-expanded={how} onClick={() => setHow((v) => !v)}>
                How this was found
                <Icon name="right" size={12} stroke={2.4} className="chip-go" />
              </button>
            )}
            {onAgain && <button type="button" className="ask-how-btn" onClick={onAgain}>Ask again</button>}
          </div>
          {how && (flow ? (
            <FlowPanel trace={reply.trace} />
          ) : (
            <>
              <ol className="ask-steps">
                {steps.map((s, i) => (
                  <li key={i} className={s.error ? "ask-step failed" : "ask-step"}>
                    <span className="ask-tool">{s.tool}</span>
                    <span className="ask-sum">
                      {s.error && <b>Failed: </b>}
                      {s.summary}
                    </span>
                  </li>
                ))}
              </ol>
              {dev && (
                <p className="sr-note">
                  {reply.trace_error ?? "This answer has no flow to show: ask it again to see one."}
                </p>
              )}
            </>
          ))}
        </div>
      )}
    </div>
  );
}

/** ?dev=1 under a question that ended without an answer but with a flow
 *  (search unavailable): where it stopped and why, folded as the answer's
 *  own flow is. The reader's sentence above it stays generic. */
function StoppedFlow({ trace, error }: { trace: unknown; error?: string }) {
  const [how, setHow] = useState(false);
  return (
    <div className="ask-how">
      <div className="ask-how-row">
        <button type="button" className="ask-how-btn" aria-expanded={how} onClick={() => setHow((v) => !v)}>
          Where it stopped
          <Icon name="right" size={12} stroke={2.4} className="chip-go" />
        </button>
      </div>
      {how && (trace != null ? <FlowPanel trace={trace} /> : <p className="sr-note">{error}</p>)}
    </div>
  );
}

const loadFlow = () => import("./AskFlow");

/** The flow view, loaded on demand and fenced off: a chunk that will not
 *  load (a tab open across a deploy) or anything the view throws while
 *  drawing is one line with a way to try again, and the answer above it
 *  stays as it is. Trying again loads the chunk afresh, since React keeps a
 *  lazy component's failure. */
function FlowPanel({ trace }: { trace: unknown }) {
  const [attempt, setAttempt] = useState(0);
  const Flow = useMemo(() => lazy(loadFlow), [attempt]);
  return (
    <FlowBoundary key={attempt} onRetry={() => setAttempt((n) => n + 1)}>
      <Suspense fallback={<p className="sr-note">Loading the flow…</p>}>
        <Flow trace={trace} />
      </Suspense>
    </FlowBoundary>
  );
}

class FlowBoundary extends Component<{ children: ReactNode; onRetry: () => void }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: unknown) {
    console.error("ask: the flow view failed", error);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <p className="sr-note" role="alert">
        The flow could not be shown.{" "}
        <button type="button" className="textlink" onClick={this.props.onRetry}>Try again</button>
      </p>
    );
  }
}
