import { useState } from "react";
import { EXPORT_HREF, SIGN_OUT_HREF, forgetMe, signInHref, type Mine } from "../state/mine";

interface ButtonProps {
  mine: Mine;
  open: boolean;
  onToggle: () => void;
}

/** The way to the reader's account, beside the theme switch: a link to
 *  sign in for a reader who has not, a button for one who has. Nothing where
 *  the site has no sign-in, since there is then no account to have. */
export function AccountButton({ mine, open, onToggle }: ButtonProps) {
  if (!mine.me?.sign_in) return null;
  if (!mine.me.email) return <a className="account-in" href={signInHref()}>Sign in</a>;
  return (
    <button type="button" className="ghost" aria-label="Your account" title="Your account" aria-expanded={open} onClick={onToggle}>
      <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <circle cx="12" cy="8" r="4" />
        <path d="M4 21a8 8 0 0 1 16 0" />
      </svg>
    </button>
  );
}

/** Who is signed in and what they can do about it: take a copy of what is
 *  kept for them, sign out, or delete all of it. Deleting asks once more in
 *  place, since it cannot be undone, and never through a browser dialog. */
export function AccountPanel({ mine }: { mine: Mine }) {
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  if (!mine.me?.email) return null;

  const forget = () => {
    setBusy(true);
    setFailed(null);
    forgetMe().catch((e: unknown) => {
      setBusy(false);
      setFailed(e instanceof Error ? e.message : String(e));
    });
  };

  return (
    <div className="account-panel" role="group" aria-label="Your account">
      <p className="account-who">{mine.me.email}</p>
      {sure ? (
        <>
          <p className="account-note">
            This deletes every place you have kept and every rating, in every city. It cannot be undone.
          </p>
          <button type="button" className="pill solid" disabled={busy} onClick={forget}>
            {busy ? "Deleting…" : "Delete everything"}
          </button>
          <button type="button" className="pill" disabled={busy} onClick={() => setSure(false)}>Keep it</button>
          {failed && <p className="account-note" role="alert">It was not deleted: {failed}</p>}
        </>
      ) : (
        <>
          <a className="account-link" href={EXPORT_HREF} download="my-places.json">Download my data</a>
          <a className="account-link" href={SIGN_OUT_HREF}>Sign out</a>
          <button type="button" className="account-link" onClick={() => setSure(true)}>Delete my account</button>
        </>
      )}
    </div>
  );
}
