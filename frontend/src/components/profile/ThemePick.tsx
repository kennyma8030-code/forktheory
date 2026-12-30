import { useId } from "react";
import { THEME_CHOICES, type ThemeChoice } from "../../lib/theme";
import { Icon } from "../Icon";

const LABELS: Record<ThemeChoice, string> = { night: "Night", day: "Day", system: "System" };
const W = 240, H = 156;

interface Props {
  value: ThemeChoice;
  onChange: (choice: ThemeChoice) => void;
}

/** Night, day, or whichever the device is set to, each shown as the page it
 *  gives: Explore, made small. System is both, cut corner to corner. */
export function ThemePick({ value, onChange }: Props) {
  // An address inside the page may not hold the colons React puts in an id.
  const id = useId().replace(/:/g, "");
  return (
    <div className="themes" role="group" aria-label="Theme">
      {THEME_CHOICES.map((choice) => (
        <button key={choice} type="button" data-id={choice} aria-pressed={choice === value} onClick={() => onChange(choice)}>
          <svg viewBox={`0 0 ${W} ${H}`} aria-hidden="true">
            <defs>
              <clipPath id={`${id}-map`}><rect x="143" y="7" width="90" height="142" rx="8" /></clipPath>
              <clipPath id={`${id}-cut`}><path d={`M${W} 0V${H}H0z`} /></clipPath>
            </defs>
            {choice !== "day" && <g className="as-night"><Explore map={`${id}-map`} /></g>}
            {choice !== "night" && <g className="as-day" clipPath={choice === "system" ? `url(#${id}-cut)` : undefined}><Explore map={`${id}-map`} /></g>}
            {choice === "system" && <path className="theme-cut" d={`M${W} 0L0 ${H}`} />}
          </svg>
          <span>{LABELS[choice]}<Icon name="check" size={16} /></span>
        </button>
      ))}
    </div>
  );
}

const CARDS = [{ y: 60, name: 38, tone: "great" }, { y: 90, name: 28, tone: "good" }, { y: 120, name: 34, tone: "fine" }];
const PINS = [{ x: 166, y: 44, tone: "good" }, { x: 192, y: 70, tone: "great" }, { x: 172, y: 104, tone: "fine" }, { x: 212, y: 116, tone: "great" }];
const FOODS = ["var(--dot-poor)", "var(--dot-good)", "var(--dot-awful)", "var(--dot-fine)", "var(--dot-great)"];

/** The side bar, the list and the map, in the colours of whichever theme is
 *  set around it (styles/tokens.css .as-night, .as-day). */
function Explore({ map }: { map: string }) {
  return (
    <>
      <rect width={W} height={H} fill="var(--ground)" />
      <rect x="9" y="13" width="13" height="5" rx="2.5" fill="var(--ink)" /><rect x="23" y="13" width="16" height="5" rx="2.5" fill="var(--accent-text)" />
      <rect x="7.5" y="25.5" width="37" height="9" rx="3" fill="var(--card)" stroke="var(--rim-2)" />
      <rect x="6" y="41" width="40" height="11" rx="3.5" fill="var(--nav)" />
      {[46.5, 59.5, 72.5, 85.5].map((y, i) => (
        <g key={y}>
          <circle cx="13" cy={y} r="2.5" fill={i ? "var(--muted)" : "var(--accent-text)"} />
          <rect x="20" y={y - 1.5} width={[20, 17, 15, 19][i]} height="3" rx="1.5" fill={i ? "var(--muted)" : "var(--ink)"} />
        </g>
      ))}
      <circle cx="14" cy="142" r="5" fill="var(--accent)" />

      <rect x="52" y="7" width="87" height="142" rx="8" fill="var(--sheet)" />
      <rect x="60" y="15" width="44" height="6" rx="3" fill="var(--ink)" />
      {FOODS.map((c, i) => <circle key={c} cx={64 + i * 15.5} cy="33" r="4.5" fill={c} />)}
      {[60, 85, 110].map((x) => <rect key={x} x={x + 0.5} y="44.5" width="20" height="8" rx="4" fill="none" stroke="var(--rim-2)" />)}
      {CARDS.map((c) => (
        <g key={c.y}>
          <rect x="58.5" y={c.y + 0.5} width="74" height="24" rx="5" fill="var(--soft)" stroke="var(--rim)" />
          <rect x="65" y={c.y + 6} width={c.name} height="4" rx="2" fill="var(--ink)" />
          <rect x="65" y={c.y + 14} width={c.name - 10} height="3" rx="1.5" fill="var(--off)" />
          <circle cx="122" cy={c.y + 12.5} r="5" fill="none" stroke={`var(--dot-${c.tone})`} strokeWidth="2" />
        </g>
      ))}

      <g clipPath={`url(#${map})`}>
        <rect x="143" y="7" width="90" height="142" fill="var(--map-land)" />
        <path d="M143 7h24c-3 22-14 34-12 58s-4 46-12 60zM233 7v76c-10-8-14-24-12-40s-4-26-8-36z" fill="var(--map-water)" />
        <rect x="176" y="22" width="16" height="30" rx="2" fill="var(--map-park)" />
        <path d="M160 149l22-142M184 149l20-142M208 149l16-90M150 62l83 14M146 92l87 15M143 122l90 15" fill="none" stroke="var(--map-road)" strokeWidth="1.5" />
        {PINS.map((p) => (
          <g key={p.x}>
            <path d={`M${p.x - 3} ${p.y + 6}h6l-3 5z`} fill="var(--raise)" />
            <circle cx={p.x} cy={p.y} r="7.5" fill="var(--raise)" stroke="var(--rim-2)" />
            <circle cx={p.x} cy={p.y} r="3.5" fill={`var(--dot-${p.tone})`} />
          </g>
        ))}
      </g>
    </>
  );
}
