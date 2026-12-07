import { useEffect, useMemo, useState } from "react";
import { api } from "../../api/client";
import type { City, MyPlace, MyStatus } from "../../api/types";
import { dayShort, levelLabel } from "../../lib/mine";
import type { Theme } from "../../lib/theme";
import type { Route } from "../../state/route";
import { EXPORT_HREF, forgetMe, signInHref, useMine } from "../../state/mine";
import { Brand } from "../Brand";
import { ProfileMenu } from "../ProfileMenu";
import { ThemeButton } from "../ThemeButton";
import "./Profile.css";

interface Props {
  cities: City[] | null;
  theme: Theme;
  onTheme: () => void;
  go: (patch: Partial<Route>) => void;
}

/** A kept place and the city it is in, which the profile lists together. */
interface Kept extends MyPlace {
  city: City;
}

const TABS: { status: MyStatus; label: string }[] = [
  { status: "been", label: "Visited" },
  { status: "want", label: "Wishlist" },
];

// Visits newest first, undated ones last; the wishlist by when it was added to.
const newest = (a: Kept, b: Kept) => (b.visited_on ?? "").localeCompare(a.visited_on ?? "") || b.updated_at.localeCompare(a.updated_at);

/**
 * The signed-in reader's own page: where they have been and where they want
 * to go, every city together. The API keeps places by city, so each city is
 * asked for its own and the answers are put in one list; a city that fails
 * is left out rather than failing the page.
 */
export function Profile({ cities, theme, onTheme, go }: Props) {
  const mine = useMine();
  const email = mine.me?.email ?? null;
  const [kept, setKept] = useState<Kept[] | null>(null);
  const [tab, setTab] = useState<MyStatus>("been");

  useEffect(() => {
    if (!email || !cities) return;
    let live = true;
    Promise.all(cities.map((city) => api.myPlaces(city.subreddit).then(
      (places) => places.map((p) => ({ ...p, city })),
      () => [] as Kept[],
    ))).then((all) => void (live && setKept(all.flat())));
    return () => { live = false; };
  }, [email, cities]);

  const lists = useMemo(() => ({
    been: (kept ?? []).filter((p) => p.status === "been").sort(newest),
    want: (kept ?? []).filter((p) => p.status === "want").sort(newest),
  }), [kept]);
  const rows = lists[tab];
  const year = new Date().getFullYear();

  return (
    <div className="profile">
      <div className="profile-bar">
        <button type="button" className="wordmark" aria-label="Home" onClick={() => go({ screen: "home" })}><Brand /></button>
        <span className="bar-tools">
          <ThemeButton theme={theme} onFlip={onTheme} />
          <ProfileMenu />
        </span>
      </div>
      <main className="profile-main">
        <h1 className="profile-title">My profile</h1>
        {email && <p className="profile-who">{email}</p>}
        {mine.me && !email && mine.me.sign_in && <p className="profile-who"><a className="textlink" href={signInHref()}>Sign in</a></p>}
        {email && (
          <>
            <div className="profile-tabs" role="group" aria-label="Lists">
              {TABS.map((t) => (
                <button key={t.status} type="button" className="profile-tab" aria-pressed={tab === t.status} onClick={() => setTab(t.status)}>
                  {t.label}
                  {kept && <span className="profile-n">{lists[t.status].length}</span>}
                </button>
              ))}
            </div>
            <ul className="profile-rows">
              {rows.map((p) => (
                <li key={`${p.city.subreddit}|${p.entity_key}`} className="profile-row">
                  <div className="profile-place">
                    {p.on_board ? (
                      <button type="button" className="profile-name" onClick={() => go({ city: p.city.subreddit, place: p.entity_key })}>{p.name}</button>
                    ) : (
                      <span className="profile-name gone">{p.name}</span>
                    )}
                    <span className="profile-sub">{[p.cuisine, p.city.name].filter(Boolean).join(" · ")}</span>
                  </div>
                  <span className="profile-date">{dayShort(p.visited_on, year)}</span>
                  <span className="profile-rating">{levelLabel(p.ratings.overall)}</span>
                </li>
              ))}
            </ul>
            {kept && rows.length === 0 && <p className="profile-empty">Nothing yet</p>}
            <Account />
          </>
        )}
      </main>
    </div>
  );
}

/** Taking a copy of what is kept, or deleting all of it. Deleting asks once
 *  more in place, since it cannot be undone, and never through a browser
 *  dialog. */
function Account() {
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

  if (!sure) {
    return (
      <div className="profile-account">
        <a className="profile-link" href={EXPORT_HREF} download="my-places.json">Download my data</a>
        <button type="button" className="profile-link" onClick={() => setSure(true)}>Delete my account</button>
      </div>
    );
  }
  return (
    <div className="profile-account">
      <p className="profile-note">This deletes every place and rating you have kept. It cannot be undone.</p>
      <button type="button" className="pill solid" disabled={busy} onClick={forget}>{busy ? "Deleting…" : "Delete everything"}</button>
      <button type="button" className="pill" disabled={busy} onClick={() => setSure(false)}>Keep it</button>
      {failed && <p className="profile-note" role="alert">It was not deleted: {failed}</p>}
    </div>
  );
}
