import { useEffect, useRef } from "react";
import type { Theme } from "../../lib/theme";
import { startFall, type Fall } from "./fall";
import "./Snow.css";

/** Snow falling in front of the page, over the map and every panel. It takes
 *  no part in anything, a press goes through it, and App leaves it out for a
 *  reader who has switched it off or asked for less movement. */
export default function Snow({ theme }: { theme: Theme }) {
  const box = useRef<HTMLDivElement>(null);
  const fall = useRef<Fall | null>(null);
  const first = useRef(theme);
  first.current = theme;
  useEffect(() => {
    // A canvas of its own each time, since one whose fall was stopped can
    // draw no more.
    const canvas = document.createElement("canvas");
    // Once the page has settled: the list and the map come before the snow.
    const start = () => {
      fall.current = startFall(canvas, first.current === "day");
      if (fall.current) box.current?.append(canvas);
    };
    const later = window.setTimeout(start, 700);
    return () => {
      window.clearTimeout(later);
      fall.current?.stop();
      fall.current = null;
      canvas.remove();
    };
  }, []);
  useEffect(() => fall.current?.day(theme === "day"), [theme]);
  return <div ref={box} className="snow" aria-hidden="true" />;
}
