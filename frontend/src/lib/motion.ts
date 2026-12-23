/** The page's one easing, for what is moved by script. */
export const EASE = "cubic-bezier(.2,.8,.2,1)";

/** Whether the reader has asked for less movement. */
export const calm = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
