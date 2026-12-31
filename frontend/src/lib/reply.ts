import type { ReplyTo } from "../api/types";

/** What a comment answers, in words: "Replying to original post". */
export function replying({ kind, gone, author }: ReplyTo, before = "Replying to "): string {
  if (gone) return `${before}deleted ${kind}`;
  if (kind === "post") return `${before}original post`;
  // The account is gone and what it wrote is not (components/ui/Comment.tsx).
  return before + (author && author !== "[deleted]" ? author : before ? "deleted account" : "Deleted account");
}
