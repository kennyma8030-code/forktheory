import type { City } from "../../api/types";

/** A city in a menu of them: the subreddit its scores come from, and then
 *  which city that is. The button a menu opens from says the subreddit alone. */
export function CityName({ c }: { c: City }) {
  return <>r/{c.subreddit}<span className="from-r"> - {c.name}</span></>;
}
