import { spread } from "../hooks/useTheme";
import { themeLabel, type Theme } from "../lib/theme";
import { Icon } from "./Icon";

interface Props {
  theme: Theme;
  onFlip: () => void;
}

/** The switch between night and day. It shows what it will turn the page
 *  to, a sun at night and a moon by day, and says so in words for a screen
 *  reader and as a tip. Every screen that has one shares the one theme. */
export function ThemeButton({ theme, onFlip }: Props) {
  const label = themeLabel(theme);
  return (
    <button type="button" className="icon-btn theme-flip" aria-label={label} data-tip={label} onClick={(e) => spread(e.currentTarget, onFlip)}>
      <Icon name={theme === "night" ? "sun" : "moon"} size={18} />
    </button>
  );
}
