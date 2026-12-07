import { BRAND } from "../brand";

/** The name as it is drawn everywhere: "for", a k whose upright is a fork
 *  (handle at the foot, three tines where the ascender would be), then
 *  "theory" in the accent. The drawn k is a picture, so the letter itself is
 *  kept beside it for a screen reader and for copying. Sized in em and
 *  filled with the text's colour, so it follows whatever sets the type. */
export function Brand() {
  return (
    <>
      {BRAND.first.slice(0, -1)}
      <svg className="fork-k" viewBox="0 0 76 100" aria-hidden="true">
        <path d="M1 3a3 3 0 0 1 6 0V30h6V3a3 3 0 0 1 6 0V30h6V3a3 3 0 0 1 6 0V40c0 9-6 12-6 18V97a3 3 0 0 1-3 3H10a3 3 0 0 1-3-3V58c0-6-6-9-6-18Z" />
        <path d="M25 60L48 32H72L44 64L76 100H50L32 78L25 86Z" />
      </svg>
      <span className="sr">{BRAND.first.slice(-1)}</span>
      <span>{BRAND.second}</span>
    </>
  );
}
