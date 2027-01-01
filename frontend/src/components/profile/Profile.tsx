import { useEffect, useMemo, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import type { City } from "../../api/types";
import { spread } from "../../hooks/useTheme";
import { GOODS, NEEDS, PRICES } from "../../state/filters";
import type { IconName } from "../../lib/icons";
import { monthWords } from "../../lib/mine";
import { SORTS } from "../../lib/sorts";
import { DEVICE_LIGHT, themeOf, type ThemeChoice } from "../../lib/theme";
import { toggle, type ProfilePage, type Route } from "../../state/route";
import { EXPORT_HREF, SIGN_OUT_HREF, forgetMe, signInHref, useMine } from "../../state/mine";
import { setSettings, useSettings } from "../../state/settings";
import { Icon } from "../Icon";
import { Legal } from "../Legal";
import { CityName } from "../ui/CityName";
import { Dropdown, Option } from "../ui/Dropdown";
import { Face } from "../ui/Face";
import { Plate } from "../ui/Plate";
import { Scroller } from "../ui/Scroller";
import { Seg, Switch, Tabs } from "../ui/Tabs";
import { Places } from "./Places";
import { ThemePick } from "./ThemePick";
import "./Profile.css";

interface Props {
  cities: City[] | null;
  /** Asks for the cities again, where they could not be read. */
  onCities?: () => void;
  page: ProfilePage;
  /** The city the side bar is on. */
  city: string;
  go: (patch: Partial<Route>) => void;
  themeChoice: ThemeChoice;
  onThemeChoice: (choice: ThemeChoice) => void;
}

const PAGES: { id: ProfilePage; label: string }[] = [
  { id: "visited", label: "Visited" },
  { id: "wishlist", label: "Wishlist" },
  { id: "preferences", label: "Preferences" },
  { id: "settings", label: "Settings" },
  { id: "account", label: "Account" },
  { id: "about", label: "About" },
];

const plainName = (name: string) => name.replace(/ City$/, "");

/**
 * The signed-in reader's own page: where they have been and where they want
 * to go, in every city together, what Explore opens with, how the site looks,
 * their account, and the site's terms and how to get in touch.
 */
export function Profile({ cities, onCities, page, city, go, themeChoice, onThemeChoice }: Props) {
  const mine = useMine();
  const email = mine.me?.email ?? null;
  const [since, setSince] = useState<string | null>(null);
  useEffect(() => {
    if (!email) return;
    let live = true;
    // Without it the page only says less.
    api.account().then((a) => void (live && setSince(monthWords(a.since))), () => undefined);
    return () => { live = false; };
  }, [email]);

  if (!mine.me) return null;
  if (!email) return <SignedOut offered={mine.me.sign_in} />;
  return (
    <Scroller className="full-in">
      <div className="pro">
        <header className="pro-h">
          <Face email={email} picture={mine.me.picture} className="pro-face" />
          <h1>Profile</h1>
        </header>
        <Tabs tabs={PAGES} value={page} label="Profile" onChange={(profile) => go({ screen: "profile", profile })} />
        {/* Keyed by the page, so each one comes in afresh rather than swapping in place. */}
        <div className="pro-b" key={page} role="tabpanel" aria-label={PAGES.find((p) => p.id === page)?.label}>
          {page === "preferences" ? <PreferencesPage cities={cities} />
            : page === "settings" ? <SettingsPage themeChoice={themeChoice} onThemeChoice={onThemeChoice} />
            : page === "account" ? <AccountPage email={email} since={since} />
            : page === "about" ? <AboutPage cities={cities} />
            : <Places been={page === "visited"} cities={cities} onCities={onCities} city={city} go={go} />}
        </div>
      </div>
    </Scroller>
  );
}

function SignedOut({ offered }: { offered: boolean }) {
  return (
    <div className="empty pro-out">
      <Plate />
      <h1>{offered ? "Your places" : "There is no sign-in here"}</h1>
      {offered && <a className="btn accent" href={signInHref()}>Sign in</a>}
      {/* The only way to these for a reader who is not signed in. */}
      <Legal />
    </div>
  );
}

function SetRow({ icon, label, className = "", children }: { icon: IconName; label: string; className?: string; children: ReactNode }) {
  return <div className={`set-r ${className}`}><Icon name={icon} size={20} /><span>{label}</span>{children}</div>;
}

/** What Explore opens with (lib/settings.ts arrival). Everything here can
 *  still be changed there, for that visit. */
function PreferencesPage({ cities }: Pick<Props, "cities">) {
  const s = useSettings();
  const home = cities?.find((c) => c.subreddit === s.homeCity);
  const ranking = SORTS.find((o) => o.id === s.sort) ?? SORTS[0];
  return (
    <div className="sets">
      <SetRow icon="home" label="Home city">
        <Dropdown label={`Home city: ${home?.name ?? ""}`} className="pick" align="right" button={<><span>{home ? plainName(home.name) : ""}</span><Icon name="down" size={14} /></>}>
          {() => (cities ?? []).map((c) => (
            <Option key={c.subreddit} chosen={c.subreddit === s.homeCity} onPick={() => setSettings({ homeCity: c.subreddit })}><CityName c={c} plain /></Option>
          ))}
        </Dropdown>
      </SetRow>
      <SetRow icon="star" label="First ranking">
        <Dropdown label={`First ranking: ${ranking.label}`} className="pick" menuClass="tall" align="right" button={<><span>{ranking.label}</span><Icon name="down" size={14} /></>}>
          {() => SORTS.map((o) => <Option key={o.id} icon={o.icon} chosen={o.id === s.sort} onPick={() => setSettings({ sort: o.id })}>{o.label}</Option>)}
        </Dropdown>
      </SetRow>
      <SetRow icon="wallet" label="Price"><Seg tabs={PRICE_TABS} value={s.price || "any"} label="Price" onChange={(p) => setSettings({ price: p === "any" ? "" : p })} /></SetRow>
      <SetRow icon="thumb" label="Good for" className="many">
        <div className="set-chips" role="group" aria-label="Good for">
          {NEEDS.map(({ k, label }) => <button key={k} type="button" className="chip" aria-pressed={s.needs.includes(k)} onClick={() => setSettings({ needs: toggle(s.needs, k) })}>{label}</button>)}
          {GOODS.map(({ k, label }) => <button key={k} type="button" className="chip" aria-pressed={s.goods.includes(k)} onClick={() => setSettings({ goods: toggle(s.goods, k) })}>{label}</button>)}
        </div>
      </SetRow>
      <SetRow icon="eyeoff" label="Hide visited"><Switch label="Hide visited" on={s.hideVisited} onChange={(hideVisited) => setSettings({ hideVisited })} /></SetRow>
    </div>
  );
}

const PRICE_TABS = [{ id: "any" as const, label: "Any" }, ...PRICES.map((p) => ({ id: p, label: p }))];

/** How the site looks in this browser. Each takes effect as it is set: there
 *  is nothing to save. */
function SettingsPage({ themeChoice, onThemeChoice }: Pick<Props, "themeChoice" | "onThemeChoice">) {
  const s = useSettings();
  const pickTheme = (choice: ThemeChoice) => {
    const same = themeOf(choice, window.matchMedia(DEVICE_LIGHT).matches) === document.documentElement.dataset.theme;
    spread(same ? null : document.querySelector(`.themes [data-id="${choice}"]`), () => onThemeChoice(choice));
  };
  return (
    <div className="sets">
      <div className="set-theme">
        <div className="set-r"><Icon name="moon" size={20} /><span>Theme</span></div>
        <ThemePick value={themeChoice} onChange={pickTheme} />
      </div>
      <SetRow icon="snow" label="Snow"><Switch label="Snow" on={s.snow} onChange={(snow) => setSettings({ snow })} /></SetRow>
      <SetRow icon="pin" label="My ratings on the map"><Switch label="My ratings on the map" on={s.myRatingsOnMap} onChange={(myRatingsOnMap) => setSettings({ myRatingsOnMap })} /></SetRow>
    </div>
  );
}

/** The terms, what is kept and how to get in touch: plain files (public/terms.html), which
 *  open without the app and without signing in. */
/** What the site is made from, with the way to each subreddit, and its terms. */
function AboutPage({ cities }: { cities: City[] | null }) {
  return (
    <div className="sets">
      {cities && (
        <section className="from">
          <h2>Every score comes from the people who write in these subreddits</h2>
          <ul>
            {cities.map((c) => (
              <li key={c.subreddit}><span>{c.name}</span><a href={`https://www.reddit.com/r/${c.subreddit}/`} target="_blank" rel="noopener noreferrer">r/{c.subreddit}<Icon name="external" size={15} /></a></li>
            ))}
          </ul>
        </section>
      )}
      <a className="set-r" href="/terms.html"><Icon name="note" size={20} /><span>Terms of use</span><Icon name="right" size={18} /></a>
      <a className="set-r" href="/privacy.html"><Icon name="shield" size={20} /><span>Privacy</span><Icon name="right" size={18} /></a>
      <a className="set-r" href="/contact.html"><Icon name="mail" size={20} /><span>Contact</span><Icon name="right" size={18} /></a>
    </div>
  );
}

/** Who is signed in and since when, the way out, and the two things they can
 *  do with what is kept: take a copy, or delete all of it. Deleting asks once
 *  more in place, since it cannot be undone, and never through a browser dialog. */
function AccountPage({ email, since }: { email: string; since: string | null }) {
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const forget = () => {
    setBusy(true);
    setFailed(null);
    forgetMe().catch((e: unknown) => {
      setBusy(false);
      setFailed(e instanceof Error ? e.message : String(e));
    });
  };
  const rows = useMemo<[IconName, string, string | null][]>(() => [["shield", "Sign-in", "Google"], ["mail", "Email", email], ["calendar", "Joined", since]], [email, since]);
  return (
    <div className="sets">
      {rows.map(([icon, label, says]) => says && <SetRow key={icon} icon={icon} label={label}><b>{says}</b></SetRow>)}
      {/* Keyed, so that the question eases in where the buttons were. */}
      {!sure ? (
        <div className="set-acts" key="acts">
          <a className="btn" href={SIGN_OUT_HREF}><Icon name="out" />Sign out</a>
          <a className="btn" href={EXPORT_HREF} download="my-places.json"><Icon name="download" />Download my data</a>
          <button type="button" className="btn" onClick={() => setSure(true)}><Icon name="trash" />Delete my account</button>
        </div>
      ) : (
        <div className="set-acts" key="sure">
          <p>This deletes every place, rating and collection you have kept, and the links to your collections stop working. It cannot be undone.</p>
          <button type="button" className="btn" disabled={busy} autoFocus onClick={() => setSure(false)}>Keep it</button>
          <button type="button" className="btn accent" disabled={busy} onClick={forget}><Icon name="trash" />{busy ? "Deleting" : "Delete everything"}</button>
          {failed && <p className="set-no" role="alert">It was not deleted: {failed}</p>}
        </div>
      )}
    </div>
  );
}
