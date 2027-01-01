import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { MyPlaceIn, MyStatus } from "../../api/types";
import { asKept, isoDay, levelLabel, saysMore, withStatus } from "../../lib/mine";
import { currentCity } from "../../state/city";
import { keep, unkeep, mineNow, useMine } from "../../state/mine";
import { Blocks } from "../profile/Levels";
import { RateDialog } from "../profile/RateDialog";
import { Icon } from "../Icon";
import type { Keepable } from "./Saves";
import { toast } from "./Toast";
import "./RatePop.css";

/** Says that a change did not hold, once it is known. The mark has gone back
 *  by itself (state/mine.ts). */
export const tellIfRefused = (sent: Promise<string | null>): void =>
  void sent.then((refused) => {
    if (refused !== null) toast("close", "That could not be saved");
  });

/** What a rating is met with: "Raku, great". */
export const tellRated = (name: string, level: number | null): void =>
  toast("check", `${name}, ${(levelLabel(level) ?? "Visited").toLowerCase()}`);

/** Puts `place` on one of the reader's lists, or takes it off both, and says
 *  so with a way back. Marked as visited it is asked about instead, beside
 *  `from`, the button pressed. */
export function setKept(place: Keepable, status: MyStatus | null, from: HTMLElement): void {
  const key = place.entity_key, city = currentCity();
  const was = mineNow().byKey.get(key) ?? null;
  // The API keeps only what the board holds, so a place that has left it cannot be put back.
  const back = was && !was.on_board ? undefined : () => tellIfRefused(was ? keep(key, asKept(was), place, city) : unkeep(key, city));
  if (!status) {
    tellIfRefused(unkeep(key, city));
    toast(was?.status === "want" ? "wishlist" : "visited", was?.status === "want" ? "Removed from wishlist" : "Removed from visited", back);
    return;
  }
  tellIfRefused(keep(key, withStatus(was, status, isoDay(new Date())), place, city));
  if (status === "been") openRate(place, from);
  else toast("wishlist", "Added to your wishlist", back);
}

interface Asking {
  place: Keepable;
  city: string;
  /** What was pressed, which the box stands by and the focus goes back to. */
  from: HTMLElement;
}

let ask: ((a: Asking) => void) | null = null;

/** Asks how a visit to `place` was, beside `from`. The place has to be one
 *  the reader has marked as visited. */
export const openRate = (place: Keepable, from: HTMLElement): void => ask?.({ place, city: currentCity(), from });

/** How long an answer is seen before the box goes: the blocks fill up to it first. */
const SEEN_MS = 480;
const AWAY = 12, BY = 10;

/**
 * The small box that asks how a visit was, answered on five blocks, with a way
 * into everything else there is to say of it (RateDialog). One for the whole
 * page, drawn over it by App, because what calls it lies in lists that
 * scroll and panels that clip. It goes by itself when the place stops being
 * a visited one, as it does when the API refuses the mark.
 */
export function RatePop() {
  const [asking, setAsking] = useState<Asking | null>(null);
  const [on, setOn] = useState(false);
  // What the dialog opened with, while it is open.
  const [full, setFull] = useState<MyPlaceIn | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const seen = useRef(0);
  const { kept } = useMine();
  const now = asking && kept[asking.city]?.find((p) => p.entity_key === asking.place.entity_key);
  const been = now?.status === "been" ? now : null;

  useEffect(() => {
    ask = (a) => {
      window.clearTimeout(seen.current);
      setAsking(a);
      setOn(true);
    };
    return () => {
      ask = null;
      window.clearTimeout(seen.current);
    };
  }, []);
  const from = asking?.from;
  const shut = useCallback((back: boolean) => {
    setOn(false);
    if (back && from?.isConnected) from.focus({ preventScroll: true });
  }, [from]);
  useEffect(() => {
    if (on && !been) shut(!!box.current?.contains(document.activeElement));
  }, [on, been, shut]);

  useLayoutEffect(() => {
    const el = box.current;
    if (!on || !el || !from) return;
    const put = () => {
      if (!from.isConnected) return;
      const r = from.getBoundingClientRect(), w = el.offsetWidth, h = el.offsetHeight;
      const x = Math.min(window.innerWidth - w - AWAY, Math.max(AWAY, r.right - w + AWAY));
      const up = r.bottom + BY + h + AWAY > window.innerHeight && r.top - BY - h >= AWAY;
      const y = up ? r.top - BY - h : Math.min(r.bottom + BY, window.innerHeight - h - AWAY);
      el.style.left = `${Math.round(x)}px`;
      el.style.top = `${Math.round(y)}px`;
      el.style.setProperty("--at", `${Math.round(r.left + r.width / 2 - x)}px ${up ? "100%" : "0"}`);
    };
    put();
    el.focus({ preventScroll: true });
    // It keeps by its button as the list under it scrolls, until the button is out of sight.
    const onScroll = (e: Event) => {
      if (!from.isConnected) return shut(false);
      if (!(e.target instanceof Node) || !e.target.contains(from)) return;
      const r = from.getBoundingClientRect(), s = e.target instanceof Element ? e.target.getBoundingClientRect() : { top: 0, bottom: window.innerHeight };
      if (r.bottom < s.top || r.top > s.bottom) shut(false);
      else put();
    };
    const onDown = (e: PointerEvent) => {
      if (!el.contains(e.target as Node)) shut(false);
    };
    // Before anything else hears it, so that it does not also close the restaurant.
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      shut(true);
    };
    document.addEventListener("scroll", onScroll, true);
    document.addEventListener("pointerdown", onDown, true);
    document.addEventListener("keydown", onKey, true);
    window.addEventListener("resize", put);
    return () => {
      document.removeEventListener("scroll", onScroll, true);
      document.removeEventListener("pointerdown", onDown, true);
      document.removeEventListener("keydown", onKey, true);
      window.removeEventListener("resize", put);
    };
  }, [on, from, shut]);

  if (!asking) return null;
  const { place, city } = asking;
  const rate = (overall: number | null, done: boolean) => {
    if (!been) return;
    window.clearTimeout(seen.current);
    if (overall !== been.ratings.overall) tellIfRefused(keep(place.entity_key, { ...asKept(been), ratings: { ...been.ratings, overall } }, place, city));
    if (!done) return;
    tellRated(place.name, overall);
    seen.current = window.setTimeout(() => shut(true), SEEN_MS);
  };
  return (
    <>
      <div
        className={on ? "rate on" : "rate"} ref={box} role="dialog" aria-label={`How was ${place.name}?`} tabIndex={-1}
        onBlur={(e) => on && e.relatedTarget && !e.currentTarget.contains(e.relatedTarget as Node) && shut(false)}
      >
        <p>How was it?</p>
        <Blocks label="How was it?" level={been?.ratings.overall ?? null} onPick={rate} />
        <button
          type="button" className="rate-more"
          onClick={() => {
            if (!been) return;
            window.clearTimeout(seen.current);
            setOn(false);
            setFull(asKept(been));
          }}
        >
          <Icon name="edit" size={15} />{been && saysMore(been) ? "Edit details" : "Add details"}
        </button>
      </div>
      {full && (
        <RateDialog
          was={full} onSave={(visit) => keep(place.entity_key, visit, place, city)}
          onClose={(saved) => {
            setFull(null);
            const level = mineNow().kept[city]?.find((p) => p.entity_key === place.entity_key)?.ratings.overall ?? null;
            if (saved) tellRated(place.name, level);
            if (from?.isConnected) from.focus({ preventScroll: true });
          }}
        />
      )}
    </>
  );
}
