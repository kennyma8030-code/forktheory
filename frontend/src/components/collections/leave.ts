import { calm } from "../../lib/motion";

/** Lets what is being taken away be seen to go, and then takes it away. */
export const leave = (el: Element | null | undefined, then: () => void): void => {
  if (!el || calm()) return then();
  el.animate([{}, { opacity: 0, transform: "scale(.96)" }], { duration: 170, easing: "ease-in", fill: "forwards" }).finished.then(then, then);
};
