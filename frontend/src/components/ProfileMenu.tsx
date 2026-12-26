import type { MouseEvent } from "react";
import type { IconName } from "../lib/icons";
import { SIGN_OUT_HREF, signInHref, useMine } from "../state/mine";
import { HOME_ROUTE, formatRoute, type ProfilePage } from "../state/route";
import { Icon } from "./Icon";
import { Dropdown } from "./ui/Dropdown";
import { Face } from "./ui/Face";
import "./ProfileMenu.css";

/** Goes to a page of the profile without loading the site again. The landing
 *  page draws this menu twice, some components deep, so it moves the address
 *  itself and tells the route hook the way the Back button would, rather than
 *  have a callback passed down to it. */
function toProfile(e: MouseEvent, href: string): void {
  if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
  e.preventDefault();
  window.history.pushState(null, "", href);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

const PAGES: { page: ProfilePage; icon: IconName; label: string }[] = [
  { page: "visited", icon: "user", label: "Profile" },
  { page: "settings", icon: "settings", label: "Settings" },
];

/** The reader's face in the top right of the landing page, and the menu under
 *  it: real links, so that each can be opened in a new tab. A way to sign in
 *  for a reader who has not, and nothing at all where the site has no
 *  sign-in, since there is then no profile to have. */
export function ProfileMenu() {
  const { me } = useMine();
  if (!me?.sign_in) return null;
  if (!me.email) return <a className="me-in" href={signInHref()}>Sign in</a>;
  return (
    <Dropdown label="Profile" className="me-b" menuClass="me-menu" align="right" button={<Face email={me.email} picture={me.picture} />}>
      {() => (
        <>
          {PAGES.map(({ page, icon, label }) => {
            const href = formatRoute({ ...HOME_ROUTE, screen: "profile", profile: page });
            return <a key={page} className="dd-opt" role="menuitem" href={href} onClick={(e) => toProfile(e, href)}><Icon name={icon} size={17} /><span>{label}</span></a>;
          })}
          <a className="dd-opt" role="menuitem" href={SIGN_OUT_HREF}><Icon name="out" size={17} /><span>Sign out</span></a>
        </>
      )}
    </Dropdown>
  );
}
