/** The terms, what is kept about a reader, and how to get in touch. Plain links to plain files
 *  (public/terms.html), which open without the app and without signing in.
 *  For the landing page and for Profile signed out; signed in they are a tab
 *  of it, with the subreddits (profile/Profile.tsx). */
export function Legal() {
  return (
    <nav className="legal" aria-label="About this site">
      <a href="/terms.html">Terms</a>
      <a href="/privacy.html">Privacy</a>
      <a href="/contact.html">Contact</a>
    </nav>
  );
}
