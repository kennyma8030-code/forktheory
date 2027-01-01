import drawn from "../../plate.svg?raw";

/** The loading screen's ft on its plate (index.html has its styles), standing
 *  still: what a page with nothing on it, or one to sign in for, has over its
 *  words. */
export const Plate = ({ size = 108 }: { size?: number }) => (
  <span className="plate still" aria-hidden="true" style={{ width: size, height: size }} dangerouslySetInnerHTML={{ __html: drawn }} />
);
