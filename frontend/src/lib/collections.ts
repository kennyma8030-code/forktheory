// Collections: what one holds and how it is found and changed. Pure, so the
// rules can be tested on their own (frontend/tests); state/collections.ts is
// the part that talks to the API.
import type { Collection, CollectionIn, CollectionPlace } from "../api/types";

/** What the API takes (app/models.py CollectionIn). */
export const NAME_MAX = 60;
export const ABOUT_MAX = 200;
export const PLACES_MAX = 200;

/** A new collection's id, from 16 random bytes: 22 characters that go in a
 *  link as they are. The id is all that keeps a collection to those who were
 *  sent it, so the bytes have to come from the browser's own generator. */
export function idFrom(bytes: Uint8Array): string {
  const abc = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
  let out = "", held = 0, bits = 0;
  for (const b of bytes) {
    held = (held << 8) | b;
    bits += 8;
    while (bits >= 6) {
      bits -= 6;
      out += abc[(held >> bits) & 63];
    }
    held &= (1 << bits) - 1;
  }
  return bits ? out + abc[(held << (6 - bits)) & 63] : out;
}

export const draft = (id: string, subreddit: string, now: string): Collection =>
  ({ id, subreddit, name: "", about: "", places: [], own: true, saved: false, created_at: now });

/** One that says nothing yet, and is not worth keeping. */
export const isBlank = (c: Collection): boolean => !c.name.trim() && !c.about.trim() && c.places.length === 0;

/** What is sent of it: the rest the API knows better. */
export const asSent = (c: Collection): CollectionIn =>
  ({ name: c.name, about: c.about, places: c.places.map(({ entity_key, note }) => ({ entity_key, note })) });

/** What the API answered, under whatever the reader typed in the meantime:
 *  the words on the page are theirs and only the facts are taken from it. */
export function answered(now: Collection, said: Collection): Collection {
  const facts = new Map(said.places.map((p) => [p.entity_key, p]));
  return { ...now, places: now.places.map((p) => ({ ...(facts.get(p.entity_key) ?? p), note: p.note })) };
}

const fold = (words: string): string =>
  words.normalize("NFD").replace(/[\u0300-\u036f'\u2019.]/g, "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
/** Whether `words` has what was typed somewhere in it, accents, capitals and
 *  apostrophes aside. */
export const has = (words: string, typed: string): boolean => fold(words).includes(fold(typed));

/** Whether a search finds it: by its name, by what it is for, or by a
 *  restaurant in it. */
export const finds = (c: Collection, typed: string): boolean =>
  !fold(typed) || has(c.name, typed) || has(c.about, typed) || c.places.some((p) => has(p.name, typed));

/** Its restaurants as its card lists them: the ones a search found come first,
 *  so that the card shows why it is there. */
export function onCard(c: Collection, typed: string): { place: CollectionPlace; hit: boolean }[] {
  const all = c.places.map((place) => ({ place, hit: fold(typed) !== "" && has(place.name, typed) }));
  return [...all.filter((p) => p.hit), ...all.filter((p) => !p.hit)];
}
