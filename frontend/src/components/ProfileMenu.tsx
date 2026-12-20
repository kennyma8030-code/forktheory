import { useEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";
import { SIGN_OUT_HREF, signInHref, useMine } from "../state/mine";

/** The profile's addresses the menu goes to. Real links, so each can be
 *  opened in a new tab. */
export const PROFILE_HREF = "?profile=1";
export const SETTINGS_HREF = "?profile=settings";

/** Goes to a page of the profile without loading the site again. The menu
 *  sits in bars all over the app, some of them several components deep, so
 *  it moves the address itself and tells the route hook the way the Back
 *  button would, rather than have every screen pass a callback down to it. */
function toProfile(e: ReactMouseEvent, href: string): void {
  if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
  e.preventDefault();
  window.history.pushState(null, "", href);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

/** The profile icon in the top right of every screen, and the menu under it.
 *  A link to sign in for a reader who has not, and nothing at all where the
 *  site has no sign-in, since there is then no profile to have. */
export function ProfileMenu() {
  const mine = useMine();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  if (!mine.me?.sign_in) return null;
  if (!mine.me.email) return <a className="account-in" href={signInHref()}>Sign in</a>;
  return (
    <div className="profile-menu" ref={root}>
      <button type="button" className="ghost" aria-label="Profile" title="Profile" aria-haspopup="true" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="12" cy="8" r="4" />
          <path d="M4 21a8 8 0 0 1 16 0" />
        </svg>
      </button>
      {open && (
        <div className="profile-pop">
          <a className="profile-item" href={PROFILE_HREF} onClick={(e) => { toProfile(e, PROFILE_HREF); setOpen(false); }}>My profile</a>
          <a className="profile-item" href={SETTINGS_HREF} onClick={(e) => { toProfile(e, SETTINGS_HREF); setOpen(false); }}>Settings</a>
          <a className="profile-item" href={SIGN_OUT_HREF}>Sign out</a>
        </div>
      )}
    </div>
  );
}
