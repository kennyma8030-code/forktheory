import { useId, useState } from "react";
import type { ReplyTo } from "../../api/types";
import { ago, plain } from "../../lib/format";
import { replying } from "../../lib/reply";
import { Icon } from "../Icon";
import { CommentText } from "../ui/Comment";

/** What a comment answers, as a line under who said it. It opens on the post
 *  or the comment itself, over the answer, so that the two read in the order
 *  they were written. One deleted since has nothing to open on. */
export function ReplyLine({ to }: { to: ReplyTo }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const post = to.kind === "post";
  const says = <><Icon name={post ? "post" : "reply"} size={14} stroke={1.8} /><span>{replying(to)}</span></>;
  const body = plain(to.body ?? "");
  if (to.gone || (!body && !to.title)) return <p className="re">{says}</p>;
  return (
    <>
      <button type="button" className="re" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>{says}<Icon name="down" size={12} /></button>
      {/* Shut, it is still laid out, for its height to grow from nothing, so it is kept from the keyboard and from being read out. */}
      <div className={open ? "re-fold on" : "re-fold"} id={id} {...(open ? {} : { inert: "" })}>
        <div>
          <blockquote>
            <p className="re-h"><span>{post ? "Original post" : replying(to, "")}</span>{to.created_utc && <time dateTime={to.created_utc}>{ago(to.created_utc)}</time>}</p>
            {to.title && <p className="re-t">{to.title}</p>}
            {body && <CommentText of={body}>{() => body}</CommentText>}
          </blockquote>
        </div>
      </div>
    </>
  );
}
