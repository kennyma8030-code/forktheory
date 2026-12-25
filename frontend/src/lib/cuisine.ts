// Which kind of food a place is, for its picture (lib/cuisineArt.ts). The cities
// label places with some ninety cuisines between them. The ones that fill a
// city's row each have their own picture, and the rest are folded into the
// nearest: Lebanese and Iranian are both Middle Eastern. Pure, so it can be
// tested (frontend/tests).

export type CuisineKind =
  | "american" | "newamerican" | "mexican" | "japanese" | "chinese" | "korean" | "thai" | "vietnamese" | "filipino" | "hawaiian" | "seasian"
  | "indian" | "mediterranean" | "middleeastern" | "greek" | "italian" | "pizza" | "french" | "spanish" | "european" | "pub"
  | "latin" | "caribbean" | "african" | "bakery" | "donut" | "icecream" | "bagel" | "sandwich" | "burger" | "steak"
  | "barbecue" | "seafood" | "chicken" | "vegetarian" | "coffee" | "bar" | "other";

const KINDS: Record<Exclude<CuisineKind, "other">, string[]> = {
  // A hot dog, so hot dogs are here too.
  american: ["American", "Soul Food", "Creole/Cajun", "Creole", "Cajun", "Southwestern", "Australian", "Hotdogs", "Hotdogs/Pretzels"],
  // A silver dome: these are the dressed-up rooms, and a hot dog says the opposite.
  newamerican: ["New American", "Contemporary American", "Contemporary", "Californian", "Continental"],
  mexican: ["Mexican", "Tex-Mex"],
  japanese: ["Japanese"],
  chinese: ["Chinese", "Chinese/Japanese", "Chinese/Cuban"],
  korean: ["Korean"],
  thai: ["Thai"],
  vietnamese: ["Vietnamese"],
  filipino: ["Filipino"],
  hawaiian: ["Hawaiian", "Polynesian"],
  seasian: ["Indonesian", "Southeast Asian", "Asian/Asian Fusion"],
  indian: ["Indian", "Pakistani", "Bangladeshi", "Afghan"],
  mediterranean: ["Mediterranean", "Turkish", "Moroccan", "Egyptian"],
  middleeastern: ["Middle Eastern", "Lebanese", "Iranian", "Armenian"],
  greek: ["Greek"],
  italian: ["Italian"],
  pizza: ["Pizza"],
  french: ["French", "New French", "Haute Cuisine"],
  spanish: ["Spanish", "Tapas", "Basque", "Portuguese"],
  european: ["German", "Eastern European", "Polish", "Russian", "Scandinavian", "Czech"],
  // A pint of stout.
  pub: ["Irish", "English"],
  latin: ["Latin American", "Peruvian", "Brazilian", "Chimichurri"],
  caribbean: ["Caribbean"],
  african: ["African", "Ethiopian"],
  bakery: ["Bakery Products/Desserts", "Pancakes/Waffles"],
  donut: ["Donuts"],
  icecream: ["Frozen Desserts"],
  bagel: ["Bagels/Pretzels"],
  sandwich: ["Sandwiches", "Jewish/Kosher", "Soups", "Soups/Salads/Sandwiches", "Sandwiches/Salads/Mixed Buffet"],
  burger: ["Hamburgers"],
  steak: ["Steakhouse"],
  barbecue: ["Barbecue"],
  seafood: ["Seafood"],
  chicken: ["Chicken"],
  vegetarian: ["Vegan", "Vegetarian", "Salads"],
  coffee: ["Coffee/Tea", "Juice, Smoothies, Fruit Salads", "Bottled Beverages"],
  bar: ["Bar"],
};

const BY_LABEL = new Map<string, CuisineKind>(
  (Object.entries(KINDS) as [CuisineKind, string[]][]).flatMap(([kind, labels]) => labels.map((l) => [l.toLowerCase(), kind] as [string, CuisineKind])),
);

/** The kind of place a cuisine label is: "other" for a label not folded
 *  into any (Fusion, Other, one added since) and for no label at all. */
export const cuisineKind = (cuisine: string | null | undefined): CuisineKind =>
  (cuisine && BY_LABEL.get(cuisine.trim().toLowerCase())) || "other";

// The licences' own labels run long, and some name a counter more than a food.
const SHORT: Record<string, string> = {
  "Bakery Products/Desserts": "Bakery", "Frozen Desserts": "Ice cream", "Pancakes/Waffles": "Pancakes", "Coffee/Tea": "Coffee",
  "Juice, Smoothies, Fruit Salads": "Juice", "Bottled Beverages": "Drinks", "Asian/Asian Fusion": "Asian fusion", "Middle Eastern": "Middle Eastern",
  "Bagels/Pretzels": "Bagels", "Jewish/Kosher": "Jewish", "Soups/Salads/Sandwiches": "Soups", "Sandwiches/Salads/Mixed Buffet": "Buffet",
  "Hotdogs": "Hot dogs", "Hotdogs/Pretzels": "Hot dogs", "Hamburgers": "Burgers", "Creole/Cajun": "Cajun", "Chinese/Japanese": "Chinese", "Soul Food": "Soul food",
  // What the licences call a kind they have no name for: nothing to say on a card.
  "Other": "",
};

/** A cuisine as the page says it. */
export const cuisineLabel = (cuisine: string): string => SHORT[cuisine] ?? cuisine;
