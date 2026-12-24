import { Fragment, useId, useState } from "react";
import type { Looked, Researched, Week } from "../../api/types";
import { WEEKDAYS, dayLines, priceWord, sameAllWeek, sources, todayIn, webLink } from "../../lib/details";
import { street } from "../../lib/format";
import { currentCity } from "../../state/city";
import { Icon } from "../Icon";

interface Props {
  found: Researched;
  /** Whether the page already shows this branch's address as the place's only one. */
  known: (branch: string) => boolean;
}

/** A branch's address, from the city's list: "622 10 AVENUE, Manhattan". */
function said(branch: string): string {
  const cut = branch.lastIndexOf(",");
  return cut < 0 ? street(branch) : street(branch.slice(0, cut)) + branch.slice(cut);
}

/** The rows of a place's own details: its hours, phone, website and price,
 *  each only where it was found, in the list the About tab keeps. */
export function Details({ found, known }: Props) {
  const { hours, phone } = found;
  const site = found.website && webLink(found.website.value);
  const price = found.price_tier && priceWord(found.price_tier.value);
  const at = (of: Looked<unknown> | null) => (of?.branch_address && !known(of.branch_address) ? said(of.branch_address) : null);
  // One branch's hours and phone say so once. For two branches each says its
  // own, so that one address never stands over both.
  const hoursAt = at(hours), phoneAt = at(phone);
  const both = hours && phone && hoursAt === phoneAt;
  return (
    <>
      {hours && <Hours week={hours.value} branch={both ? null : hoursAt} />}
      {phone && (
        <li>
          <Icon name="phone" size={17} />
          <span>
            <a className="info-v" href={`tel:+1${phone.value.replace(/\D/g, "")}`}>{phone.value}</a>
            {phoneAt && <small>{both ? "Hours and phone" : "Phone"} for {phoneAt}</small>}
          </span>
        </li>
      )}
      {site && (
        <li>
          <Icon name="globe" size={17} />
          <span className="info-at"><a className="info-v" href={site.href} target="_blank" rel="noopener noreferrer nofollow">{site.host}</a></span>
        </li>
      )}
      {price && found.price_tier && (
        <li>
          <Icon name="wallet" size={17} />
          <span>
            <span className="price" aria-hidden="true">{found.price_tier.value}<i>{"$".repeat(4 - found.price_tier.value.length)}</i></span>
            {price}
          </span>
        </li>
      )}
    </>
  );
}

/** The hours of the day it is, with the week folded under them; one line where
 *  every day is alike. Said as "Thursdays" and not "Today": these are the usual
 *  hours, and nobody has looked up whether today is a holiday. */
function Hours({ week, branch }: { week: Week; branch: string | null }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const today = todayIn(currentCity());
  const note = branch && <small>Hours for {branch}</small>;
  if (sameAllWeek(week)) {
    return <li><Icon name="clock" size={17} /><span>Every day, {inLine(week.mon)}{note}</span></li>;
  }
  return (
    <li className="info-more">
      <button type="button" aria-expanded={open} aria-controls={id} onClick={() => setOpen((o) => !o)}>
        <Icon name="clock" size={17} /><span>{WEEKDAYS.find((d) => d.key === today)?.label}s, {inLine(week[today])}{note}</span><Icon name="down" size={15} />
      </button>
      <div className={open ? "fold on" : "fold"} id={id}>
        <div>
          <dl className="week">
            {WEEKDAYS.map(({ key, label }) => (
              <div key={key} className={key === today ? "on" : undefined}>
                <dt>{label}</dt>
                <dd>{dayLines(week[key]).map((line, i) => <span key={i}>{line}</span>)}</dd>
              </div>
            ))}
          </dl>
        </div>
      </div>
    </li>
  );
}

const inLine = (ranges: string[]) => dayLines(ranges).join(", ").replace(/^(Closed|Open)/, (w) => w.toLowerCase());

/** When the details were read, each word a link to the page it was read on. */
export function Sources({ found, menu }: { found: Researched; menu: boolean }) {
  return (
    <>
      {sources(found, menu).map(({ day, of }) => (
        <p key={day} className="info-src">
          Checked {day}:{" "}
          {of.map(({ what, href, host }, i) => (
            <Fragment key={what}>
              {i > 0 && ", "}
              <a href={href} target="_blank" rel="noopener noreferrer nofollow" data-tip={host} aria-label={`${what}, read on ${host}`}>{what}</a>
            </Fragment>
          ))}
        </p>
      ))}
    </>
  );
}
