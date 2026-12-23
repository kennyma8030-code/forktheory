/** The terms and how to get in touch. Plain links to plain files
 *  (public/terms.html), which open without the app and without signing in. */
export function Legal() {
  return (
    <nav className="legal" aria-label="About this site">
      <a href="/terms.html">Terms</a>
      <a href="/contact.html">Contact</a>
    </nav>
  );
}
