import type { CSSProperties } from "react";
import type { LedgerItem, MyStatus, RatedKey } from "../../api/types";
import { LEVELS, RATED, isoDay, withRating, withStatus } from "../../lib/mine";
import { isRankable, pct, quality } from "../../lib/rating";
import { currentCity } from "../../state/city";
import { keep, signInHref, unkeep, useMine } from "../../state/mine";

const STATUSES: { status: MyStatus; label: string }[] = [
  { status: "want", label: "Want to go" },
  { status: "been", label: "Been here" },
];

/** What the subreddit says about the same thing, as a whole percent, where
 *  it has enough voices to say: the number the reader's own level sits beside. */
function redditShare(item: LedgerItem, key: RatedKey): number | null {
  const r = item.rating ?? null;
  if (!r) return null;
  if (key === "overall") return isRankable(r) && r.pct_pos != null ? pct(r.pct_pos) : null;
  const c = r.categories[key];
  return c && c.rankable && c.pct_pos != null ? pct(c.pct_pos) : null;
}

/**
 * The reader's own word on a place, under the subreddit's: whether they
 * want to go or have been, when, and what they made of it, thing by thing in
 * the order the subreddit's rating is shown above. It is theirs alone: it
 * is never added to a score and nobody else is shown it.
 *
 * Every change is kept as it is made; there is nothing to submit. Where the
 * site has no sign-in there is nothing to keep, and the box is not drawn.
 */
export function Yours({ item }: { item: LedgerItem }) {
  const city = currentCity();
  const mine = useMine(city);
  if (!mine.me?.sign_in) return null;

  if (!mine.me.email) {
    return (
      <section className="box yours">
        <h3 className="box-label">Yours</h3>
        <p className="yours-note">
          <a className="textlink" href={signInHref()}>Sign in</a> to keep track of where you have been and what you made of it.
        </p>
      </section>
    );
  }

  const ready = mine.city === city && mine.loaded;
  const kept = ready ? mine.byKey.get(item.entity_key) ?? null : null;
  const base = {
    name: item.name, cuisine: item.cuisine,
    location: item.location ? { lat: item.location.lat, lng: item.location.lng } : null,
    pct: redditShare(item, "overall"),
  };
  const today = isoDay(new Date());
  const save = (body: Parameters<typeof keep>[1]) => keep(item.entity_key, body, base);

  return (
    <section className="box yours" aria-busy={!ready}>
      <h3 className="box-label">Yours</h3>
      {kept && (
        <button type="button" className="box-link" onClick={() => unkeep(item.entity_key)}>Remove</button>
      )}
      <div className="yours-status" role="group" aria-label="Your list for this place">
        {STATUSES.map((s) => (
          <button
            key={s.status} type="button" className="yours-pick" aria-pressed={kept?.status === s.status} disabled={!ready}
            onClick={() => kept?.status !== s.status && save(withStatus(kept, s.status, today))}
          >
            {s.label}
          </button>
        ))}
      </div>

      {kept?.status === "been" && (
        <>
          <label className="yours-when">
            <span>Went on</span>
            <input
              type="date" value={kept.visited_on ?? ""} max={today} min="2000-01-01"
              // An emptied field is "I don't remember when", which is kept as no date.
              onChange={(e) => save({ status: "been", visited_on: e.target.value || null, ratings: kept.ratings, note: kept.note })}
            />
          </label>
          <ul className="yours-rows">
            {RATED.map(({ key, label }) => {
              const reddit = redditShare(item, key);
              // Coloured against the city's average for the same thing, as the row above is.
              const shade = { ...quality(reddit ?? 0), ...(key === "overall" ? {} : { "--q-avg": `var(--avg-${key}, 70)` }) } as CSSProperties;
              return (
                <li key={key} className="yours-row">
                  <span className="yours-what">
                    <b>{label}</b>
                    {reddit != null && (
                      <small>
                        Reddit <span className="q" style={shade}>{reddit}%</span>
                      </small>
                    )}
                  </span>
                  <span className="scale" role="radiogroup" aria-label={`${label}: what you made of it`}>
                    {LEVELS.map((l) => (
                      <button
                        key={l.level} type="button" role="radio" aria-checked={kept.ratings[key] === l.level}
                        onClick={() => save(withRating(kept, key, l.level))}
                      >
                        {l.label}
                      </button>
                    ))}
                  </span>
                </li>
              );
            })}
          </ul>
          <p className="yours-note">Only you see this. It never changes a place's score.</p>
        </>
      )}
      {mine.error && <p className="yours-note" role="alert">That was not saved: {mine.error}</p>}
    </section>
  );
}
