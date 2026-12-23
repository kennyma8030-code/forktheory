import { levelDots } from "../../lib/mine";

const MOUTH: Record<number, string> = {
  [-2]: "M8.5 16.5c1-1.5 2.2-2.2 3.5-2.2s2.5.7 3.5 2.2",
  [-1]: "M8.5 16c1-1 2.2-1.4 3.5-1.4s2.5.4 3.5 1.4",
  0: "M8.5 15.3h7",
  1: "M8.5 14.3c1 1.2 2.2 1.7 3.5 1.7s2.5-.5 3.5-1.7",
  2: "M7.8 13.5h8.4c-.3 2.5-2 4-4.2 4s-3.9-1.5-4.2-4z",
};

/** A rating's face, from bad to great, in the rating's colour. */
export function Smile({ level, size = 20 }: { level: number; size?: number }) {
  return (
    <svg className={`smile ${levelDots(level)?.tone ?? ""}`} aria-hidden="true" width={size} height={size} viewBox="0 0 24 24">
      <circle cx="12" cy="12" r="10" />
      <path d={`M9 9.5v.6M15 9.5v.6${MOUTH[level] ?? MOUTH[0]}`} />
    </svg>
  );
}
