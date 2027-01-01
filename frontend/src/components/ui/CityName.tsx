import type { City } from "../../api/types";

/** A city in a menu of them, with the subreddit its scores come from. The
 *  button a menu opens from says the city alone: there is no room for both. */
export function CityName({ c, plain }: { c: City; plain?: boolean }) {
  return <>{plain ? c.name.replace(/ City$/, "") : c.name}<span className="from-r"> - r/{c.subreddit}</span></>;
}
