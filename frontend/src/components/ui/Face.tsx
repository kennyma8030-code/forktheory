import { useState } from "react";

/** Google names the size at the end of the address, and gives 96 pixels unless
 *  asked. The largest face is 72 across, twice that on a sharp screen. One
 *  size for all of them, so the browser fetches the picture once. */
const sized = (url: string) => url.replace(/=s\d+-c$/, "=s192-c");

/** The reader's face: their Google account's picture, over the first letter of
 *  their address. The letter is what shows until the picture comes, and stays
 *  where there is none or it does not load. */
export function Face({ email, picture, className = "" }: { email: string; picture: string | null; className?: string }) {
  const [shown, setShown] = useState(false);
  return (
    <span className={`me-face ${className}`} aria-hidden="true">
      {email[0].toUpperCase()}
      {/* No referrer: Google need not be told which page the reader is on. */}
      {picture && <img className={shown ? "on" : ""} src={sized(picture)} alt="" referrerPolicy="no-referrer" draggable={false} onLoad={() => setShown(true)} onError={() => setShown(false)} />}
    </span>
  );
}
