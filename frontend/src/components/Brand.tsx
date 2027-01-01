import { BRAND } from "../brand";

/* The f and the t of the typeface's own bold, 1000 units to an em and up
   being minus, each with a fork's tines: the f stands on them and the t holds
   them up. Two of them, because three run together at the size the name is
   mostly read at, and three where it is set large enough to tell them apart
   (shell/Shell.css; src/plate.svg has the three as well). public/favicon.svg
   and public/pages.css have the two. */
const F = [
  "M99-245V-396H10V-493H100V-545Q100-609 121-644Q142-679 178-693Q213-707 254-707Q285-707 307-701Q330-696 351-686L311-591Q301-596 290-600Q279-603 268-603Q244-603 234-587Q224-571 224-544V-493H329V-396H224V-245Z",
  "M56.5-38A38 38 0 0 0 132.5-38V-156A29 29 0 0 1 190.5-156V-38A38 38 0 0 0 266.5-38V-195C266.5-275.6 224-249.6 224-325H99C99-249.6 56.5-275.6 56.5-195Z",
];
const F_THREE = "M21.5-30A30 30 0 0 0 81.5-30V-160A25 25 0 0 1 131.5-160V-30A30 30 0 0 0 191.5-30V-160A25 25 0 0 1 241.5-160V-30A30 30 0 0 0 301.5-30V-195C301.5-275.6 224-249.6 224-325H99C99-249.6 21.5-275.6 21.5-195Z";
const T = [
  "M249 10Q209 10 175-5Q141-20 121-54Q100-88 100-145V-470H226V-179Q226-136 237-114Q249-92 283-92Q293-92 305-94Q318-96 333-100V-5Q312 3 291 6Q270 10 249 10ZM10-396V-493H333V-396Z",
  "M58-669A38 38 0 0 1 134-669V-551A29 29 0 0 0 192-551V-669A38 38 0 0 1 268-669V-417H58Z",
];
const T_THREE = "M23-677A30 30 0 0 1 83-677V-547A25 25 0 0 0 133-547V-677A30 30 0 0 1 193-677V-547A25 25 0 0 0 243-547V-677A30 30 0 0 1 303-677V-417H23Z";
const drawn = (paths: string[]) => paths.map((d) => <path key={d} d={d} />);
/** A letter with both its forks, one of which the styles show. */
const either = ([letter, two]: string[], three: string) => <><path d={letter} /><path className="two" d={two} /><path className="three" d={three} /></>;

/** The name as it is drawn everywhere, "fork" in the text's colour and
 *  "theory" in the accent. The two drawn letters are pictures, so the word is
 *  kept beside them for a screen reader. Sized in em, so it follows whatever
 *  sets the type. */
export function Brand() {
  return (
    <>
      <span className="sr">{BRAND.first}{BRAND.second}</span>
      <span aria-hidden="true">
        <svg className="forked" viewBox="0 -720 348 740">{either(F, F_THREE)}</svg>{BRAND.first.slice(1)}
        <span className="brand-2"><svg className="forked" viewBox="0 -720 360 740">{either(T, T_THREE)}</svg>{BRAND.second.slice(1)}</span>
      </span>
    </>
  );
}

/** The two letters alone, for where the name has no room, their bars run
 *  together and each in its half of the name's colour. */
export function Mark({ size }: { size: number }) {
  return (
    <svg className="mark" height={size} width={(size * 678) / 727} viewBox="0 -712 678 727" aria-hidden="true">
      <g>{drawn(F)}<path d="M300-493H360V-396H300Z" /></g>
      <g className="brand-2" transform="translate(339 0)">{drawn(T)}</g>
    </svg>
  );
}
