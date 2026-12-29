// What the one search bar does with a line of text (search/SearchBar.tsx):
// look for places, write an answer, or open the restaurant it names. Pure, so
// the rules can be tested on their own (frontend/tests/line.test.ts).
import { fold } from "./terms.ts";

/** How a question, or somebody asking for help, starts. */
const OPENS = new Set(("what whats where wheres which who whos how hows why when is are was were has have does do did should can could would will " +
  "any anyone anybody recommend suggest help need looking tell explain give plan settle rank compare pick find got im i my we our").split(" "));
/** Words of somebody talking about themselves, or wanting an opinion. */
const TALKS = new Set("i im ive id me my we were weve us our should shouldnt worth tell explain".split(" "));
const VERBS = new Set("is isnt are arent was wasnt did didnt does doesnt dont do can cant could would wont will has have had want wants needs hate hates love loves think heard told".split(" "));
const HELLO = new Set("hey hi hello ok so yo pls please".split(" "));

/**
 * Whether a line is put as a question, or as somebody talking, and so wants a
 * written answer. Everything else is looked for: a list is free and there at
 * once, and an answer takes ten seconds and costs money. Only what Enter does
 * first; the reader can always have the other.
 */
export function isQuestion(line: string): boolean {
  const said = line.trim().toLowerCase().replace(/[’']/g, "");
  const words = said.split(/[^\p{L}\p{N}$]+/u).filter(Boolean);
  if (words.length < 2) return false;
  if (/[?？¿]/.test(said)) return true;
  if (HELLO.has(words[0])) words.shift();
  if (/\b(vs|versus)\b/.test(said)) return true;
  if (words.length >= 3 && OPENS.has(words[0])) return true;
  if (words.length >= 4 && words.some((w) => TALKS.has(w))) return true;
  if (words.length >= 7 && words.some((w) => VERBS.has(w))) return true;
  if (words.length >= 8 && /[.!,;:]\s+\S/.test(said)) return true;
  return words.length >= 13;
}

/** The fewest letters that can stand for a restaurant whose name goes on. */
const ENOUGH = 4;

/**
 * Whether the line names this restaurant, so that Enter opens it: the whole
 * name, or a good start of it. A dish, a cuisine or a neighborhood is looked
 * for even where a restaurant is called the same ("ramen").
 */
export function namesPlace(line: string, hit: { name: string; exact: boolean }, isTerm: boolean): boolean {
  if (isTerm) return false;
  const typed = fold(line);
  return hit.exact || (typed.length >= ENOUGH && fold(hit.name).startsWith(typed));
}
