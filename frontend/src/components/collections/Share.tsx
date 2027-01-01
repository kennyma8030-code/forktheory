import { useEffect, useRef, useState } from "react";
import type { Collection } from "../../api/types";
import { formatRoute, HOME_ROUTE } from "../../state/route";
import { Icon } from "../Icon";
import { toast } from "../ui/Toast";

const linkOf = (c: Collection): string =>
  `${window.location.origin}/${formatRoute({ ...HOME_ROUTE, screen: "city", city: c.subreddit, page: "collections", collection: c.id })}`;

const SAYS_MS = 1800;

/** Copies the collection's link, which is all that sharing one is, and says
 *  so for a moment where it was pressed. */
export function Share({ c, className }: { c: Collection; className: string }) {
  const [copied, setCopied] = useState(false), off = useRef(0);
  useEffect(() => () => window.clearTimeout(off.current), []);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(linkOf(c));
    } catch {
      return toast("close", "The link could not be copied here");
    }
    setCopied(true);
    window.clearTimeout(off.current);
    off.current = window.setTimeout(() => setCopied(false), SAYS_MS);
  };
  return (
    <button type="button" className={`share ${className}`} aria-label={`Copy the link to ${c.name || "this collection"}`} onClick={() => void copy()}>
      <span className="says" key={String(copied)}>{copied ? "Copied" : "Share"}<Icon name={copied ? "check" : "copy"} size={16} /></span>
      <span className="sr" role="status">{copied ? "Link copied" : ""}</span>
    </button>
  );
}
