import { ICONS, type IconName } from "../lib/icons";

interface Props {
  name: IconName;
  size?: number;
  stroke?: number;
  className?: string;
}

/** The app's line icons, drawn alike (lib/icons.ts). Always decorative: the
 *  control that holds one carries the words. */
export function Icon({ name, size = 16, stroke = 2, className }: Props) {
  return (
    <svg
      className={className ? `i ${className}` : "i"} aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none"
      stroke="currentColor" strokeWidth={stroke} strokeLinecap="round" strokeLinejoin="round"
      dangerouslySetInnerHTML={{ __html: ICONS[name] }}
    />
  );
}
