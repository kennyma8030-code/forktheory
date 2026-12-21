import { useCallback, useEffect, useId, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent, type ReactNode } from "react";
import { api } from "../../api/client";
import type { City, MyPlace, MyRatings } from "../../api/types";
import { CUISINE_ICON, cuisineKind } from "../../lib/cuisine";
import { dayShort, isoDay, levelDots, levelLabel, monthWords, pctDots, withVisit, type Dots } from "../../lib/mine";
import { SORTS } from "../../lib/sorts";
import { THEME_CHOICES, type ThemeChoice } from "../../lib/theme";
import { HOME_ROUTE, formatRoute, type ProfilePage, type Route } from "../../state/route";
import { EXPORT_HREF, SIGN_OUT_HREF, changedElsewhere, forgetMe, signInHref, useMine } from "../../state/mine";
import { setSettings, useSettings } from "../../state/settings";
import { Brand } from "../Brand";
import { RateDialog, type Said } from "./RateDialog";
import "./Profile.css";

interface Props {
  cities: City[] | null;
  page: ProfilePage;
  go: (patch: Partial<Route>) => void;
  themeChoice: ThemeChoice;
  onThemeChoice: (choice: ThemeChoice) => void;
}

/** A kept place and the city it is in, which the profile lists together. */
interface Kept extends MyPlace {
  city: City;
}

/** The app's line icons at the profile's weight: decorative, like Icon.tsx,
 *  with the words beside each. */
function Line({ size = 18, children }: { size?: number; children: ReactNode }) {
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      {children}
    </svg>
  );
}

const PAGES: { page: ProfilePage; label: string; icon: ReactNode }[] = [
  { page: "account", label: "Account", icon: <><circle cx="12" cy="8" r="4" /><path d="M4 21a8 8 0 0 1 16 0" /></> },
  { page: "visited", label: "Visited", icon: <><circle cx="12" cy="12" r="9" /><path d="M8 12.5l3 3 5-6" /></> },
  { page: "wishlist", label: "Wishlist", icon: <path d="M6 3h12v18l-6-4-6 4z" /> },
  {
    page: "settings", label: "Settings",
    icon: <><path d="M4 6h8M16 6h4M4 12h2M10 12h10M4 18h10M18 18h2" /><circle cx="14" cy="6" r="2" /><circle cx="8" cy="12" r="2" /><circle cx="16" cy="18" r="2" /></>,
  },
];

const pageHref = (page: ProfilePage) => formatRoute({ ...HOME_ROUTE, screen: "profile", profile: page });
const placeHref = (p: Kept) => formatRoute({ ...HOME_ROUTE, screen: "city", city: p.city.subreddit, place: p.entity_key });
/** A click that should move within the page: any other (a new tab, a new
 *  window) is left to the link's own address. */
const plain = (e: ReactMouseEvent) => !(e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0);

const rowKey = (p: Kept) => `${p.city.subreddit}|${p.entity_key}`;
/** How a wishlist row goes, and how long it is watched going before the list
 *  drops it: Profile.css times its animations to end inside these. */
type Leaving = "visit" | "remove";
const LEAVE_MS: Record<Leaving, number> = { visit: 700, remove: 320 };

const sameAs = (p: Kept) => (r: Kept) => r.entity_key === p.entity_key && r.city.subreddit === p.city.subreddit;
const newestAdded = (a: Kept, b: Kept) => b.created_at.localeCompare(a.created_at);

/**
 * The signed-in reader's own pages: their account, where they have been,
 * where they want to go, and their settings, with a side bar to move between
 * them. The two lists hold every city together. The API keeps places by
 * city, so each city is asked for its own and the answers are put in one
 * list; a city that fails is left out rather than failing the page.
 */
export function Profile({ cities, page, go, themeChoice, onThemeChoice }: Props) {
  const mine = useMine();
  const email = mine.me?.email ?? null;
  const [kept, setKept] = useState<Kept[] | null>(null);
  const [failed, setFailed] = useState<string | null>(null);

  // Counts the reads, so an answer that comes back after a change made here
  // does not put the old list over the new one.
  const turn = useRef(0);
  const load = useCallback(() => {
    if (!email || !cities) return;
    const asked = ++turn.current;
    Promise.all(cities.map((city) => api.myPlaces(city.subreddit).then(
      (places) => places.map((p) => ({ ...p, city })),
      () => [] as Kept[],
    ))).then((all) => void (asked === turn.current && setKept(all.flat())));
  }, [email, cities]);
  useEffect(load, [load]);

  // A change is shown at once and sent after, as state/mine.ts does it. If
  // the API refuses, the lists go back to what it holds and the row says why.
  const change = (p: Kept, sent: Promise<unknown>, next: (rows: Kept[]) => Kept[]) => {
    ++turn.current;
    setFailed(null);
    setKept((rows) => rows && next(rows));
    sent.then(
      () => changedElsewhere(p.city.subreddit),
      (e: unknown) => {
        setFailed(e instanceof Error ? e.message : String(e));
        load();
      },
    );
  };
  const visit = (p: Kept, ratings: MyRatings, note: string) => {
    const body = withVisit(ratings, note, isoDay(new Date()));
    change(p, api.keepPlace(p.city.subreddit, p.entity_key, body), (rows) => rows.map((r) => (sameAs(p)(r) ? { ...r, ...body } : r)));
  };
  const remove = (p: Kept) => change(p, api.unkeepPlace(p.city.subreddit, p.entity_key), (rows) => rows.filter((r) => !sameAs(p)(r)));

  const lists = useMemo(() => ({
    visited: kept && kept.filter((p) => p.status === "been").sort(newestAdded),
    wishlist: kept && kept.filter((p) => p.status === "want").sort(newestAdded),
  }), [kept]);
  const open = (p: Kept) => go({ city: p.city.subreddit, place: p.entity_key });

  return (
    <div className="profile">
      <nav className="profile-side" aria-label="Profile">
        <button type="button" className="wordmark profile-brand" aria-label="Home" onClick={() => go({ screen: "home" })}><Brand /></button>
        {PAGES.map((p) => (
          <a
            key={p.page} className="profile-nav" href={pageHref(p.page)} aria-current={page === p.page ? "page" : undefined}
            onClick={(e) => {
              if (!plain(e)) return;
              e.preventDefault();
              go({ screen: "profile", profile: p.page });
            }}
          >
            <Line>{p.icon}</Line>{p.label}
          </a>
        ))}
        {email && <a className="profile-nav out" href={SIGN_OUT_HREF}><Line><path d="M9 4H5v16h4M14 8l4 4-4 4M18 12H9" /></Line>Sign out</a>}
      </nav>
      {/* Keyed by the page, so each one comes in afresh rather than swapping in place. */}
      <main className="profile-main" key={page}>
        {mine.me && !email && (
          <div className="account">
            <h1 className="profile-title">Profile</h1>
            {mine.me.sign_in && <a className="profile-btn solid" href={signInHref()}>Sign in</a>}
          </div>
        )}
        {email && page === "account" && <AccountPage email={email} />}
        {email && page === "visited" && <Places been rows={lists.visited} failed={failed} onOpen={open} onVisit={visit} onRemove={remove} />}
        {email && page === "wishlist" && <Places been={false} rows={lists.wishlist} failed={failed} onOpen={open} onVisit={visit} onRemove={remove} />}
        {email && page === "settings" && <SettingsPage cities={cities} themeChoice={themeChoice} onThemeChoice={onThemeChoice} />}
      </main>
    </div>
  );
}

/** Five dots, so many of them filled: a rating at a glance, beside the
 *  number or word that says it. */
function DotRow({ dots }: { dots: Dots }) {
  return (
    <svg className={`dots ${dots.tone}`} aria-hidden="true" width="70" height="10" viewBox="0 0 70 10">
      {[0, 1, 2, 3, 4].map((i) => <circle key={i} className={i < dots.n ? "on" : undefined} cx={5 + i * 15} cy="5" r="5" />)}
    </svg>
  );
}

function Rate({ dots, says }: { dots: Dots | null; says: string | null }) {
  // A place too little talked about has no percentage, and a visit need not be rated.
  if (!dots || !says) return <span className="c-rate none" role="cell">–</span>;
  return <span className="c-rate" role="cell"><DotRow dots={dots} />{says}</span>;
}

interface PlacesProps {
  /** The visited list; otherwise the wishlist. */
  been: boolean;
  /** Null until every city has answered. */
  rows: Kept[] | null;
  failed: string | null;
  onOpen: (p: Kept) => void;
  /** Been there now, with what the reader made of it (RateDialog). */
  onVisit: (p: Kept, ratings: MyRatings, note: string) => void;
  onRemove: (p: Kept) => void;
}

/** One of the two lists, a place to a row under headings that name each
 *  column. A column is the same width in every row, so the rows line up
 *  whatever the names are. The wishlist ends each row with its two ways out:
 *  been there now, or no longer wanted. */
function Places({ been, rows, failed, onOpen, onVisit, onRemove }: PlacesProps) {
  const year = new Date().getFullYear();
  const title = been ? "Visited" : "Wishlist";
  // The rows on their way out, and which way. A row is seen to go (its tick
  // fills, or it slides off, and the rows below close up) before the list
  // drops it, so the change is something the reader watches happen.
  const [leaving, setLeaving] = useState<Record<string, Leaving>>({});
  // The wishlist place whose tick was pressed: it is rated in a dialog first,
  // and only leaves the list once that is saved.
  const [rating, setRating] = useState<Kept | null>(null);
  const leave = (p: Kept, said: Said | null) => {
    const key = rowKey(p);
    if (leaving[key]) return;
    const how: Leaving = said ? "visit" : "remove";
    const act = () => (said ? onVisit(p, said.ratings, said.note) : onRemove(p));
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return act();
    setLeaving((l) => ({ ...l, [key]: how }));
    window.setTimeout(() => {
      act();
      setLeaving(({ [key]: _gone, ...rest }) => rest);
    }, LEAVE_MS[how]);
  };
  return (
    <>
      <div className="profile-head">
        <h1 className="profile-title">{title}</h1>
      </div>
      {failed && <p className="profile-note" role="alert">That was not saved: {failed}</p>}
      {rows && rows.length === 0 && <p className="profile-empty">Nothing yet</p>}
      {rows && rows.length > 0 && (
        <div className={been ? "places been" : "places want"} role="table" aria-label={title}>
          <div className="places-row places-head" role="row">
            <span role="columnheader">Restaurant</span>
            <span className="c-city" role="columnheader">City</span>
            <span className="c-cuisine" role="columnheader">Cuisine</span>
            <span role="columnheader"><span className="wide">Reddit rating</span><span className="narrow">Reddit</span></span>
            {been && <span role="columnheader"><span className="wide">My rating</span><span className="narrow">Mine</span></span>}
            <span className="c-date" role="columnheader">Date added</span>
            {!been && <span role="columnheader"><span className="sr">Actions</span></span>}
          </div>
          {rows.map((p) => (
            <div key={rowKey(p)} className={`places-row places-item${leaving[rowKey(p)] ? ` leaving ${leaving[rowKey(p)]}` : ""}`} role="row">
              <span className="c-name" role="cell">
                <span className="places-tile" aria-hidden="true">
                  <svg width="20" height="20" viewBox="0 0 16 16" fill="currentColor" dangerouslySetInnerHTML={{ __html: CUISINE_ICON[cuisineKind(p.cuisine)] }} />
                </span>
                {p.on_board ? (
                  <a
                    className="places-name" href={placeHref(p)}
                    onClick={(e) => {
                      if (!plain(e)) return;
                      e.preventDefault();
                      onOpen(p);
                    }}
                  >
                    {p.name}
                  </a>
                ) : (
                  // A place the board no longer holds: listed, with nothing to open.
                  <span className="places-name gone">{p.name}</span>
                )}
              </span>
              <span className="c-text c-city" role="cell">{p.city.name}</span>
              <span className="c-text c-cuisine" role="cell">{p.cuisine}</span>
              <Rate dots={pctDots(p.pct)} says={p.pct != null ? `${p.pct}%` : null} />
              {been && <Rate dots={levelDots(p.ratings.overall)} says={levelLabel(p.ratings.overall)} />}
              <span className="c-text c-date" role="cell">{dayShort(isoDay(new Date(p.created_at)), year)}</span>
              {!been && (
                <span className="c-acts" role="cell">
                  {p.on_board && (
                    <button type="button" className="places-act tick" aria-label={`Mark ${p.name} visited`} title="Mark visited" onClick={() => setRating(p)}>
                      <Line><path d="M6 12.5l4 4 8-9" /></Line>
                    </button>
                  )}
                  <button type="button" className="places-act quiet" aria-label={`Remove ${p.name} from wishlist`} title="Remove" onClick={() => leave(p, null)}>
                    <Line><path d="M7 7l10 10M17 7L7 17" /></Line>
                  </button>
                </span>
              )}
            </div>
          ))}
        </div>
      )}
      {rating && (
        <RateDialog
          key={rowKey(rating)} name={rating.name} where={rating.cuisine ? `${rating.cuisine}, ${rating.city.name}` : rating.city.name}
          onDone={(said) => {
            setRating(null);
            if (said) leave(rating, said);
          }}
        />
      )}
    </>
  );
}

/** Who is signed in and since when, and the two things they can do with
 *  what is kept: take a copy, or delete all of it. Deleting asks once more
 *  in place, since it cannot be undone, and never through a browser dialog. */
function AccountPage({ email }: { email: string }) {
  const [since, setSince] = useState<string | null>(null);
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    // Without it the page only says less: the row is left out.
    api.account().then((a) => void (live && setSince(a.since)), () => undefined);
    return () => { live = false; };
  }, [email]);

  const forget = () => {
    setBusy(true);
    setFailed(null);
    forgetMe().catch((e: unknown) => {
      setBusy(false);
      setFailed(e instanceof Error ? e.message : String(e));
    });
  };
  const joined = monthWords(since);

  return (
    <div className="account">
      <div className="account-face" aria-hidden="true">
        <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="12" cy="8" r="4" /><path d="M4 21a8 8 0 0 1 16 0" />
        </svg>
      </div>
      <h1 className="profile-title">Account</h1>
      <div className="account-rows">
        <div className="account-row">
          <Line><rect x="3" y="5" width="18" height="14" rx="2" /><path d="M3 7l9 6 9-6" /></Line>
          <span className="account-key">Email</span><span className="account-val">{email}</span>
        </div>
        <div className="account-row">
          <Line><path d="M12 3l7 3v5c0 5-3.5 8-7 10-3.5-2-7-5-7-10V6z" /><path d="M9 12l2 2 4-4" /></Line>
          <span className="account-key">Sign-in</span><span className="account-val">Google</span>
        </div>
        {joined && (
          <div className="account-row">
            <Line><rect x="3" y="5" width="18" height="16" rx="2" /><path d="M3 10h18M8 3v4M16 3v4" /></Line>
            <span className="account-key">Joined</span><span className="account-val">{joined}</span>
          </div>
        )}
      </div>
      {!sure ? (
        <div className="account-acts" key="ask">
          <a className="profile-btn" href={EXPORT_HREF} download="my-places.json"><Line size={16}><path d="M12 4v11M7 11l5 5 5-5M5 20h14" /></Line>Download my data</a>
          <button type="button" className="profile-btn" onClick={() => setSure(true)}><Line size={16}><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13" /></Line>Delete my account</button>
        </div>
      ) : (
        <div className="account-acts" key="sure">
          <p className="profile-note">This deletes every place and rating you have kept. It cannot be undone.</p>
          <button type="button" className="profile-btn solid" disabled={busy} onClick={forget}>{busy ? "Deleting…" : "Delete everything"}</button>
          <button type="button" className="profile-btn" disabled={busy} onClick={() => setSure(false)}>Keep it</button>
          {failed && <p className="profile-note" role="alert">It was not deleted: {failed}</p>}
        </div>
      )}
    </div>
  );
}

const THEME_WORDS: Record<ThemeChoice, string> = { night: "Night", day: "Day", system: "System" };

function SetRow({ icon, label, children }: { icon: ReactNode; label: string; children: (labelId: string) => ReactNode }) {
  const id = useId();
  return (
    <div className="set-row">
      <span className="set-icon" aria-hidden="true"><Line size={20}>{icon}</Line></span>
      <span className="set-label" id={id}>{label}</span>
      <span className="set-end">{children(id)}</span>
    </div>
  );
}

/**
 * A picker of the profile's own, in place of the browser's select, whose list
 * of options cannot be styled or eased open. The button keeps the focus and
 * the list is driven from it, as a select is: arrows move, Enter or Space
 * takes the marked one, Escape or a click elsewhere closes it. The list stays
 * in the page while closed, hidden, so it can ease shut as well as open.
 */
function Choose({ labelId, value, onChange, options }: { labelId: string; value: string; onChange: (v: string) => void; options: { value: string; label: string }[] }) {
  const id = useId();
  const box = useRef<HTMLSpanElement>(null);
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(0);
  const chosen = options.findIndex((o) => o.value === value);

  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => void (box.current?.contains(e.target as Node) || setOpen(false));
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [open]);
  useEffect(() => {
    if (open) document.getElementById(`${id}-${at}`)?.scrollIntoView({ block: "nearest" });
  }, [open, at, id]);

  const show = () => {
    setAt(Math.max(0, chosen));
    setOpen(true);
  };
  const pick = (i: number) => {
    setOpen(false);
    if (options[i] && options[i].value !== value) onChange(options[i].value);
  };
  const keys: Record<string, () => void> = {
    ArrowDown: () => (open ? setAt((i) => Math.min(options.length - 1, i + 1)) : show()),
    ArrowUp: () => (open ? setAt((i) => Math.max(0, i - 1)) : show()),
    Home: () => open && setAt(0),
    End: () => open && setAt(options.length - 1),
    Enter: () => (open ? pick(at) : show()),
    " ": () => (open ? pick(at) : show()),
    Escape: () => setOpen(false),
  };

  return (
    <span className="set-pick" ref={box}>
      <button
        type="button" className="set-pick-btn" role="combobox" aria-haspopup="listbox" aria-expanded={open} aria-controls={`${id}-list`}
        aria-labelledby={`${labelId} ${id}-value`} aria-activedescendant={open ? `${id}-${at}` : undefined}
        onClick={() => (open ? setOpen(false) : show())}
        onBlur={() => setOpen(false)}
        onKeyDown={(e) => {
          const key = keys[e.key];
          // An unopened picker leaves Escape, Home and End to the page.
          if (!key || (!open && !["ArrowDown", "ArrowUp", "Enter", " "].includes(e.key))) return;
          e.preventDefault();
          key();
        }}
      >
        <span id={`${id}-value`}>{options[chosen]?.label ?? "…"}</span>
        <Line size={16}><path d="M6 9l6 6 6-6" /></Line>
      </button>
      <span className="set-menu" id={`${id}-list`} role="listbox" aria-labelledby={labelId} data-open={open}>
        {options.map((o, i) => (
          <span
            key={o.value} id={`${id}-${i}`} className="set-opt" role="option" aria-selected={i === chosen} data-at={i === at}
            // The press is taken before the button's blur can close the list under it.
            onPointerDown={(e) => e.preventDefault()}
            onPointerEnter={() => setAt(i)}
            onClick={() => pick(i)}
          >
            {o.label}
            <Line size={16}><path d="M6 12.5l4 4 8-9" /></Line>
          </span>
        ))}
      </span>
    </span>
  );
}

function Switch({ labelId, on, onFlip }: { labelId: string; on: boolean; onFlip: () => void }) {
  return <button type="button" className="set-switch" role="switch" aria-checked={on} aria-labelledby={labelId} onClick={onFlip}><span /></button>;
}

/** How this browser opens the site (lib/settings.ts), and its theme. Each
 *  takes effect as it is set: there is nothing to save. */
function SettingsPage({ cities, themeChoice, onThemeChoice }: Pick<Props, "cities" | "themeChoice" | "onThemeChoice">) {
  const s = useSettings();
  const cityOptions = useMemo(() => {
    const known = (cities ?? []).map((c) => ({ value: c.subreddit, label: c.name }));
    // The kept city stays choosable while the cities load, or if one is gone.
    return known.some((c) => c.value === s.homeCity) ? known : [{ value: s.homeCity, label: known.length ? s.homeCity : "…" }, ...known];
  }, [cities, s.homeCity]);

  return (
    <>
      <div className="profile-head"><h1 className="profile-title">Settings</h1></div>
      <div className="set-rows">
        <SetRow icon={<path d="M20 14A8 8 0 1 1 10 4a6.5 6.5 0 0 0 10 10z" />} label="Theme">
          {(id) => (
            <span className="set-words" role="group" aria-labelledby={id}>
              {THEME_CHOICES.map((c) => (
                <button key={c} type="button" className="set-word" aria-pressed={themeChoice === c} onClick={() => onThemeChoice(c)}>{THEME_WORDS[c]}</button>
              ))}
            </span>
          )}
        </SetRow>
        <SetRow icon={<><path d="M12 21s-6-5.600-6-10a6 6 0 0 1 12 0c0 4.400-6 10-6 10z" /><circle cx="12" cy="11" r="2" /></>} label="Home city">
          {(id) => <Choose labelId={id} value={s.homeCity} onChange={(homeCity) => setSettings({ homeCity })} options={cityOptions} />}
        </SetRow>
        <SetRow icon={<path d="M6 20V10M12 20V4M18 20v-7" />} label="Default ranking">
          {(id) => (
            <Choose
              labelId={id} value={s.sort} options={SORTS.map((o) => ({ value: o.id, label: o.full }))}
              onChange={(sort) => setSettings({ sort: SORTS.find((o) => o.id === sort)?.id ?? s.sort })}
            />
          )}
        </SetRow>
        <SetRow
          icon={<path d="M3 3l18 18M10.6 6.2A9.600 9.600 0 0 1 12 6c5 0 8.500 4 9.500 6a13 13 0 0 1-2.600 3.300M6.300 7.700A13 13 0 0 0 2.500 12c1 2 4.500 6 9.500 6a9.400 9.400 0 0 0 3.600-.7" />}
          label="Hide visited places from rankings"
        >
          {(id) => <Switch labelId={id} on={s.hideVisited} onFlip={() => setSettings({ hideVisited: !s.hideVisited })} />}
        </SetRow>
        <SetRow icon={<path d="M12 3l2.700 5.600 6.100.800-4.500 4.200 1.200 6-5.500-3-5.500 3 1.200-6L3.200 9.400l6.100-.8z" />} label="Show my ratings on the map">
          {(id) => <Switch labelId={id} on={s.myRatingsOnMap} onFlip={() => setSettings({ myRatingsOnMap: !s.myRatingsOnMap })} />}
        </SetRow>
      </div>
    </>
  );
}
