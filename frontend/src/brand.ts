/** The product's name, forktheory, always in lower case. Everything that shows it reads it from
 *  here; the second half is the one drawn in the accent, so the two halves
 *  join with no space between them. */
export const BRAND = { first: "fork", second: "theory" } as const;

export const BRAND_NAME = `${BRAND.first}${BRAND.second}`;

export const TAGLINE = "Where locals actually eat";
