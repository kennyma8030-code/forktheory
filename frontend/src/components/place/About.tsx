import { useId, useState, type CSSProperties } from "react";
import type { LedgerItem, Location, RatedKey, RatingCategory, RestaurantDetail } from "../../api/types";
import { sameDoor } from "../../lib/details";
import { capitalize, plural, street, whereLine } from "../../lib/format";
import { RATED } from "../../lib/mine";
import { people, quality } from "../../lib/rating";
import { shareOf } from "../../lib/sorts";
import { Icon } from "../Icon";
import { Score } from "../ui/Score";
import { Details } from "./Details";

interface Props {
  item: LedgerItem;
  /** Null until it has come, or when it could not be read. */
  detail: RestaurantDetail | null;
  failed: boolean;
  onRetry: () => void;
  /** Opens the comments a score was counted from. */
  onTopic: (of: RatedKey) => void;
  /** Opens the comments that say this. */
  onFind: (words: string) => void;
}

const ASPECTS = RATED.filter((r): r is { key: RatingCategory; label: string } => r.key !== "overall");
/** As many dishes as read as an answer to "what do I order", not a menu. */
const DISHES = 5;

/** What a place is scored on, what is said of it, and the facts of it: where
 *  it is, and what its own site says of its hours and prices. */
export function About({ item, detail, failed, onRetry, onTopic, onFind }: Props) {
  const waiting = !detail && !failed;
  return (
    <>
      <div className="bars">
        {ASPECTS.map(({ key, label }) => <Bar key={key} of={key} label={label} item={item} onPress={onTopic} />)}
      </div>
      {detail?.place_summary?.text && (
        <div className="told">
          <p>{detail.place_summary.text}</p>
          <p className="told-by">AI summary of comments. May be inaccurate.</p>
        </div>
      )}
      {waiting ? (
        <div className="told told-skel" aria-busy="true">
          {[96, 100, 91, 97, 58].map((w) => <span key={w} className="skel" style={{ width: `${w}%` }} />)}
        </div>
      ) : (
        <Info item={item} detail={detail} onFind={onFind} />
      )}
      {failed && (
        <p className="none" role="alert">
          The rest could not be loaded. <button type="button" className="textlink" onClick={onRetry}>Try again</button>
        </p>
      )}
    </>
  );
}

/** One of the five scores, as far along its track as it is out of ten. All
 *  five are always there, in one order, so that two places can be compared
 *  and one with little said of it shows what is missing. */
function Bar({ of, label, item, onPress }: { of: RatingCategory; label: string; item: LedgerItem; onPress: (of: RatedKey) => void }) {
  const share = shareOf(item, of);
  const counted = item.rating?.categories[of];
  const said = counted ? people(counted) : 0;
  return (
    <button
      type="button" className={share == null ? "bar nil" : "bar"} disabled={!said} data-tip={said ? plural(said, "person", "people") : undefined}
      onClick={() => onPress(of)}
    >
      <span className="bar-l">{label}</span>
      <span className="bar-t" aria-hidden="true">
        {share != null && <i className="q-bar" style={{ width: `${share}%`, ...quality(share), "--q-avg": `var(--avg-${of}, 70)` } as CSSProperties} />}
      </span>
      <Score pct={share} of={of} />
    </button>
  );
}

const directions = (name: string, at: string) =>
  `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent([name, at].filter(Boolean).join(", "))}`;

/** The dishes people name most, once each: "martini" and "martinis" are one. */
function dishes(detail: RestaurantDetail | null): string[] {
  const seen = new Set<string>();
  return (detail?.top_dishes ?? []).flatMap(({ name }) => {
    const one = name.toLowerCase().replace(/s$/, "");
    return seen.has(one) ? [] : (seen.add(one), [capitalize(name)]);
  }).slice(0, DISHES);
}

function Info({ item, detail, onFind }: Pick<Props, "item" | "detail" | "onFind">) {
  const known = detail?.locations?.length ? detail.locations : item.location ? [item.location] : [];
  const area = item.neighborhood ?? item.borough;
  const place = detail?.summary;
  const many = Math.max(known.length, place?.location_count ?? 0);
  const talked = item.distinct_authors ?? place?.distinct_authors ?? 0;
  const eat = dishes(detail);
  const where = (l: Location) => (l.address ? whereLine(street(l.address), l.borough) : area ?? l.borough ?? "");
  const [first, ...rest] = known;
  const at = first ? where(first) : area ?? "";
  // A closed place's site can stay up for years, still giving its hours.
  const found = place?.closed ? null : detail?.researched ?? null;
  const menu = eat.length ? [] : found?.dishes?.value ?? [];
  const only = many <= 1 && !place?.is_chain ? first?.address : null;
  return (
    <>
      <ul className="info">
        {at && (
          <li>
            <Icon name="pin" size={17} />
            <span className="info-at">{at}</span>
            <a href={directions(item.name, at)} target="_blank" rel="noopener noreferrer">Directions</a>
          </li>
        )}
        {rest.length > 0 ? (
          <Others name={item.name} words={`${place?.is_chain ? "Chain, " : ""}${plural(many, "location", "locations")}`} at={rest.map(where)} unlisted={many - known.length} />
        ) : place?.is_chain && (
          <li><Icon name="map" size={17} /><span>Chain</span></li>
        )}
        {found && <Details found={found} known={(branch) => only != null && sameDoor(only, branch)} />}
        {talked > 0 && <li><Icon name="users" size={17} /><span>{plural(talked, "person", "people")} talked about it</span></li>}
        {eat.length > 0 && (
          <li>
            <Icon name="fork" size={17} />
            <span>
              {eat.map((d, i) => (
                <span key={d}>{i > 0 && ", "}<button type="button" className="dish" data-tip="Comments that say this" onClick={() => onFind(d.toLowerCase())}>{d}</button></span>
              ))}
            </span>
          </li>
        )}
        {menu.length > 0 && <li><Icon name="fork" size={17} /><span>On the menu: {menu.join(", ")}</span></li>}
      </ul>
    </>
  );
}

/** Every other address of a place that has several, folded away. */
function Others({ name, words, at, unlisted }: { name: string; words: string; at: string[]; unlisted: number }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <li className="info-more">
      <button type="button" aria-expanded={open} aria-controls={id} onClick={() => setOpen((o) => !o)}>
        <Icon name="map" size={17} /><span>{words}</span><Icon name="down" size={15} />
      </button>
      <div className={open ? "fold on" : "fold"} id={id}>
        <div>
          <ul>
            {at.map((a, i) => (
              <li key={i}><span className="info-at">{a}</span><a href={directions(name, a)} target="_blank" rel="noopener noreferrer">Directions</a></li>
            ))}
            {unlisted > 0 && <li>{unlisted.toLocaleString()} more</li>}
          </ul>
        </div>
      </div>
    </li>
  );
}
