// The small markup an Ask answer is written in, read into plain data that
// components/ask turns into elements. There is no markdown library on
// purpose: the answer is untrusted text, and the only things it can make are
// the ones listed here. Nothing in it is ever handed to the page as HTML.
//
//   paragraphs     separated by a blank line
//   - item         a line starting with "- " is a list item
//   **bold**       closed on the same paragraph or item; an unclosed ** is text
//   [c:<id>]       a citation of one comment
//   [p:<key>]      a place, shown as its name
//
// Any other marker of the same shape ([x:...]) is dropped, as the server
// drops a citation it cannot resolve. Pure, so it is tested on its own.

export type Inline =
  | { t: "text"; s: string }
  | { t: "bold"; kids: Inline[] }
  | { t: "cite"; id: string }
  | { t: "place"; key: string };

export type Block =
  | { t: "p"; kids: Inline[] }
  | { t: "ul"; items: Inline[][] };

// A marker is one lowercase letter, a colon and an id on one line with no
// brackets in it. Place keys hold spaces ("katzs delicatessen"), so an id
// may too. "[sic]" or "[note: x]" are not markers and stay as written.
const MARKER = /\[([a-z]):([^[\]\n]{1,300})\]/g;
// Read after the line's end is trimmed, so a bare "-" is an empty item.
const ITEM = /^\s{0,3}-(?: |$)/;

/** Reads an answer into blocks. Never throws, whatever it is given. */
export function parseAnswer(text: unknown): Block[] {
  if (typeof text !== "string") return [];
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const blocks: Block[] = [];
  // The lines of the paragraph being gathered, and the list being gathered.
  let para: string[] = [];
  let list: string[] | null = null;

  const endPara = () => {
    if (para.length) {
      const kids = inline(para.join(" "));
      if (kids.length) blocks.push({ t: "p", kids });
    }
    para = [];
  };
  const endList = () => {
    if (list) {
      const items = list.map(inline).filter((k) => k.length > 0);
      if (items.length) blocks.push({ t: "ul", items });
    }
    list = null;
  };

  for (const raw of lines) {
    const line = raw.trimEnd();
    if (line.trim() === "") {
      endPara();
      endList();
    } else if (ITEM.test(line)) {
      endPara();
      (list ??= []).push(line.replace(ITEM, ""));
    } else if (list && /^\s/.test(line)) {
      // An indented line under an item carries the item on.
      list[list.length - 1] += " " + line.trim();
    } else {
      endList();
      para.push(line.trim());
    }
  }
  endPara();
  endList();
  return blocks;
}

/** One paragraph or item: bold first, so a marker inside bold stays a marker. */
export function inline(s: string): Inline[] {
  const out: Inline[] = [];
  let at = 0;
  while (at < s.length) {
    const open = s.indexOf("**", at);
    const close = open < 0 ? -1 : s.indexOf("**", open + 2);
    if (open < 0 || close < 0) {
      markers(s.slice(at), out);
      break;
    }
    markers(s.slice(at, open), out);
    const kids: Inline[] = [];
    markers(s.slice(open + 2, close), kids);
    if (kids.length) out.push({ t: "bold", kids });
    at = close + 2;
  }
  return merge(out);
}

// A comment id never holds a space or a comma, so a citation marker naming
// several ([c:t1_a, t1_b], [c:t1_a,c:t1_b]) is read as one citation each.
// A place key does hold spaces, and is taken whole.
const citeIds = (raw: string) => raw.split(/[\s,;]+/).map((x) => x.replace(/^c:/, "")).filter(Boolean);

function markers(s: string, out: Inline[]): void {
  let at = 0;
  for (const m of s.matchAll(MARKER)) {
    const i = m.index ?? 0;
    if (i > at) out.push({ t: "text", s: s.slice(at, i) });
    const id = m[2].trim();
    const before = out.length;
    if (m[1] === "c") citeIds(id).forEach((c) => out.push({ t: "cite", id: c }));
    else if (m[1] === "p" && id) out.push({ t: "place", key: id });
    at = i + m[0].length;
    if (out.length === before) closeGap(out, s.slice(at));
  }
  if (at < s.length) out.push({ t: "text", s: s.slice(at) });
}

/** A marker was dropped: the space before it goes too when what follows is
 *  punctuation, a space or the end, so "a marker [x:y], then" reads
 *  "a marker, then" and not "a marker , then". */
function closeGap(out: Inline[], after: string): void {
  const prev = out[out.length - 1];
  if (prev?.t !== "text" || !/\s$/.test(prev.s) || !/^(?:$|[\s.,;:!?)])/.test(after)) return;
  const s = prev.s.replace(/\s+$/, "");
  if (s) out[out.length - 1] = { t: "text", s };
  else out.pop();
}

/**
 * The inlines as they will be drawn: citations the reply has no comment for
 * are dropped, as the server drops ones it cannot resolve, and the space
 * they leave is closed the same way. A place the reply does not know stays,
 * to be shown as plain text (lib/ask.ts placeLabel).
 */
export function resolve(xs: Inline[], known: (id: string) => boolean): Inline[] {
  const out: Inline[] = [];
  for (let i = 0; i < xs.length; i++) {
    const x = xs[i];
    if (x.t === "cite" && !known(x.id)) {
      const next = xs[i + 1];
      closeGap(out, next === undefined ? "" : next.t === "text" ? next.s : "x");
    } else if (x.t === "bold") {
      out.push({ t: "bold", kids: resolve(x.kids, known) });
    } else {
      out.push(x);
    }
  }
  return merge(out);
}

// Neighbouring text runs as one, and none that is empty.
function merge(xs: Inline[]): Inline[] {
  const out: Inline[] = [];
  for (const x of xs) {
    const last = out[out.length - 1];
    if (x.t === "text") {
      if (!x.s) continue;
      if (last?.t === "text") out[out.length - 1] = { t: "text", s: last.s + x.s };
      else out.push(x);
    } else {
      out.push(x);
    }
  }
  return out;
}

/** A run of citations held together with the word before it and the
 *  punctuation after it (drawn unbreakable), so a number never starts a line
 *  on its own or leaves its full stop behind on the next one. */
export type Glued = Inline | { t: "glue"; kids: Inline[] };

export function glue(xs: Inline[]): Glued[] {
  const out: Glued[] = [];
  for (let i = 0; i < xs.length; i++) {
    const x = xs[i];
    if (x.t !== "cite") {
      out.push(x);
      continue;
    }
    const kids: Inline[] = [];
    // The last word before the run, taken off the text it ended, its space
    // made one that does not break.
    const prev = out[out.length - 1];
    if (prev?.t === "text") {
      const word = /\S*\s*$/.exec(prev.s)?.[0] ?? "";
      if (word) {
        const rest = prev.s.slice(0, prev.s.length - word.length);
        if (rest) out[out.length - 1] = { t: "text", s: rest };
        else out.pop();
        kids.push({ t: "text", s: word.replace(/\s+$/, " ") });
      }
    }
    while (i < xs.length && xs[i].t === "cite") kids.push(xs[i++]);
    const next = xs[i];
    if (next?.t === "text") {
      const punct = /^[^\s\w]*/.exec(next.s)?.[0] ?? "";
      if (punct) kids.push({ t: "text", s: punct });
      out.push({ t: "glue", kids });
      if (next.s.length > punct.length) out.push({ t: "text", s: next.s.slice(punct.length) });
    } else {
      out.push({ t: "glue", kids });
      i--; // the loop's step lands on what followed the run
    }
  }
  return out;
}

/** The comment ids an answer cites, in the order a reader meets them, each
 *  once: a citation's number is its place in this list, so the same comment
 *  cited twice carries the same number. Only ids the reply can show count. */
export function citationOrder(blocks: Block[], known: (id: string) => boolean): string[] {
  const seen: string[] = [];
  const walk = (xs: Inline[]) => {
    for (const x of xs) {
      if (x.t === "cite" && known(x.id) && !seen.includes(x.id)) seen.push(x.id);
      else if (x.t === "bold") walk(x.kids);
    }
  };
  for (const b of blocks) {
    if (b.t === "p") walk(b.kids);
    else b.items.forEach(walk);
  }
  return seen;
}
