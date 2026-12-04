import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import type { AskResponse } from "../../api/types";
import type { AskState } from "../../hooks/useAsk";
import { citationMention, usageLine, type Turn } from "../../lib/ask";
import { citationOrder, glue, parseAnswer, type Block, type Glued, type Inline } from "../../lib/askMarkup";
import { Icon } from "../Icon";
import { CommentCard } from "../place/Comments";
import "./Ask.css";

interface Props {
  /** The city's subreddit, said over the conversation. */
  subreddit: string;
  ask: AskState;
  /** ?dev=1: each step's arguments and timing, and what the request cost. */
  dev: boolean;
  /** A place's own link, for a [p:] marker to point at. */
  placeHref: (key: string) => string;
  onOpen: (key: string) => void;
  /** Leaves Ask for the city's list. */
  onClose: () => void;
}

/**
 * An Ask conversation, in the panel where the ranking or a search's answer
 * would be: each question as a heading and its answer under it, the next
 * question appended below, and a box for a follow-up at the end. It is the
 * page's own type and boxes, not a chat window: no bubbles, no avatars, no
 * name for whatever is answering.
 */
export function AskView({ subreddit, ask, dev, placeHref, onOpen, onClose }: Props) {
  const { turns, waiting, follow, retry, stop } = ask;
  const [draft, setDraft] = useState("");
  const scroller = useRef<HTMLDivElement>(null);
  const answered = turns.some((t) => t.state === "done");

  // A new question is scrolled to its top, so the reader sees it asked and
  // then its answer arrive under it. The first one already is at the top.
  const count = turns.length;
  useEffect(() => {
    if (count < 2) return;
    const all = scroller.current?.querySelectorAll<HTMLElement>(".ask-turn");
    const smooth = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    all?.[all.length - 1]?.scrollIntoView({ block: "start", behavior: smooth ? "smooth" : "auto" });
  }, [count]);

  const send = (e: React.FormEvent) => {
    e.preventDefault();
    if (waiting || !draft.trim()) return;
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
            key={i} turn={t} first={i === 0} dev={dev} placeHref={placeHref} onOpen={onOpen}
            onRetry={retry} onStop={stop}
          />
        ))}
        {answered && (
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
  dev: boolean;
  placeHref: (key: string) => string;
  onOpen: (key: string) => void;
  onRetry: () => void;
  onStop: () => void;
}

function TurnView({ turn, first, dev, placeHref, onOpen, onRetry, onStop }: TurnProps) {
  const Q = first ? "h2" : "h3";
  return (
    <section className="ask-turn" aria-label={turn.question}>
      <Q className="ask-q">{turn.question}</Q>
      {turn.state === "waiting" ? (
        <Waiting started={turn.started} onStop={onStop} />
      ) : turn.state === "done" ? (
        <Answer reply={turn.reply} dev={dev} placeHref={placeHref} onOpen={onOpen} />
      ) : turn.state === "failed" ? (
        <div className="ask-msg" role="alert">
          <p>{turn.failure.message}</p>
          {turn.failure.detail && <p className="board-msg-sub">{turn.failure.detail}</p>}
          {turn.failure.retry && <button type="button" className="pill" onClick={onRetry}>Try again</button>}
        </div>
      ) : (
        <div className="ask-msg">
          <p>Stopped before an answer came.</p>
          <button type="button" className="pill" onClick={onRetry}>Ask again</button>
        </div>
      )}
    </section>
  );
}

/** The wait, said plainly: what is happening, how long it has been, and
 *  the way to stop it. Nothing else on the page waits for it. */
function Waiting({ started, onStop }: { started: number; onStop: () => void }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, []);
  const secs = Math.max(0, Math.floor((now - started) / 1000));
  return (
    <div className="ask-wait">
      <p role="status">
        Searching what people said and reading the comments that answer it.
        {" "}{secs < 20 ? "An answer usually takes several seconds." : "Still reading: a question that needs more searches takes longer."}
      </p>
      <div className="ask-wait-row">
        <span className="ask-secs" aria-hidden="true">{secs}s</span>
        <button type="button" className="pill" onClick={onStop}>Stop</button>
      </div>
      <div className="ask-skel" aria-hidden="true">
        <span className="skel" /><span className="skel" /><span className="skel" />
      </div>
    </div>
  );
}

/** Which citation is open, and where: the block it was clicked in, and the
 *  list item within it, so its comment opens under the words that cite it. */
interface Opened { id: string; block: number; item: number }

function Answer({ reply, dev, placeHref, onOpen }: { reply: AskResponse; dev: boolean; placeHref: (key: string) => string; onOpen: (key: string) => void }) {
  const [blocks] = useState<Block[]>(() => parseAnswer(reply.answer));
  const citations = reply.citations ?? {};
  const places = reply.places ?? {};
  const known = (id: string) => Object.prototype.hasOwnProperty.call(citations, id);
  const [order] = useState(() => citationOrder(blocks, known));
  const [open, setOpen] = useState<Opened | null>(null);
  const [how, setHow] = useState(false);

  const draw = (xs: Inline[], block: number, item: number, path: string, held = false): ReactNode[] => (held ? xs as Glued[] : glue(xs)).map((x, i) => {
    const k = `${path}.${i}`;
    if (x.t === "text") return <Fragment key={k}>{x.s}</Fragment>;
    if (x.t === "glue") return <span key={k} className="ask-glue">{draw(x.kids, block, item, k, true)}</span>;
    if (x.t === "bold") return <b key={k}>{draw(x.kids, block, item, k)}</b>;
    if (x.t === "place") {
      const p = Object.prototype.hasOwnProperty.call(places, x.key) ? places[x.key] : null;
      if (!p) return null;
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
    const n = order.indexOf(x.id) + 1;
    if (!n) return null;
    const c = citations[x.id];
    const on = open?.id === x.id && open.block === block && open.item === item;
    const by = c.author && c.author !== "[deleted]" ? ` by u/${c.author}` : "";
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
    return (
      <ol className="cmts ask-cmts">
        <CommentCard mention={citationMention(citations[open.id], order.indexOf(open.id) + 1)} dev={dev} />
      </ol>
    );
  };

  const steps = reply.steps ?? [];
  const usage = dev ? usageLine(reply) : "";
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
      {(steps.length > 0 || usage) && (
        <div className="ask-how">
          <button type="button" className="ask-how-btn" aria-expanded={how} onClick={() => setHow((v) => !v)}>
            How this was found
            <Icon name="right" size={12} stroke={2.4} className="chip-go" />
          </button>
          {how && (
            <>
              <ol className="ask-steps">
                {steps.map((s, i) => (
                  <li key={i} className={s.error ? "ask-step failed" : "ask-step"}>
                    <span className="ask-tool">{s.tool}</span>
                    <span className="ask-sum">
                      {s.error && <b>Failed: </b>}
                      {s.summary}
                    </span>
                    {dev && (
                      <>
                        {typeof s.ms === "number" && <span className="ask-ms">{s.ms.toLocaleString()} ms</span>}
                        <pre className="ask-args">{JSON.stringify(s.args, null, 2)}</pre>
                      </>
                    )}
                  </li>
                ))}
              </ol>
              {usage && <p className="sr-note">{usage}</p>}
            </>
          )}
        </div>
      )}
    </div>
  );
}
