import { levelLabel, levelStep } from "../../lib/mine";

/** A rating as its word, in the rating's colour, wherever there is no room
 *  for the bar it was given on (profile/Levels.tsx). */
export function LevelWord({ level, lower }: { level: number; lower?: boolean }) {
  const word = levelLabel(level) ?? "";
  return <span className={`lvl ${levelStep(level)?.tone ?? ""}`}>{lower ? word.toLowerCase() : word}</span>;
}
