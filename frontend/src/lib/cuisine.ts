// Which kind of food a place is, for its picture (lib/food.ts). The cities
// label places with some ninety cuisines between them, far too many to tell
// apart at the size of a pin, so they are folded into about two dozen kinds:
// Greek, Turkish and Lebanese are all the Mediterranean olive. Pure, so it can
// be tested (frontend/tests).

export type CuisineKind =
  | "american" | "mexican" | "japanese" | "chinese" | "seasian" | "coffee" | "bakery" | "italian"
  | "european" | "mediterranean" | "pizza" | "latin" | "sandwich" | "korean" | "bar" | "indian"
  | "burger" | "steak" | "seafood" | "chicken" | "vegetarian" | "african" | "other";

const KINDS: Record<Exclude<CuisineKind, "other">, string[]> = {
  american: ["American", "New American", "Soul Food", "Creole/Cajun", "Creole", "Cajun", "Southwestern", "Californian", "Continental", "Australian"],
  mexican: ["Mexican", "Tex-Mex"],
  japanese: ["Japanese"],
  chinese: ["Chinese", "Chinese/Japanese", "Chinese/Cuban"],
  seasian: ["Thai", "Vietnamese", "Filipino", "Indonesian", "Southeast Asian", "Asian/Asian Fusion", "Hawaiian", "Polynesian"],
  coffee: ["Coffee/Tea", "Juice, Smoothies, Fruit Salads", "Bottled Beverages"],
  bakery: ["Bakery Products/Desserts", "Frozen Desserts", "Donuts", "Pancakes/Waffles"],
  italian: ["Italian"],
  european: ["French", "New French", "Spanish", "Tapas", "Irish", "English", "German", "Eastern European", "Polish", "Russian",
    "Scandinavian", "Portuguese", "Czech", "Basque", "Haute Cuisine"],
  mediterranean: ["Mediterranean", "Middle Eastern", "Greek", "Turkish", "Lebanese", "Iranian", "Armenian", "Moroccan", "Egyptian"],
  pizza: ["Pizza"],
  latin: ["Latin American", "Caribbean", "Peruvian", "Brazilian", "Chimichurri"],
  sandwich: ["Sandwiches", "Bagels/Pretzels", "Jewish/Kosher", "Soups", "Soups/Salads/Sandwiches", "Sandwiches/Salads/Mixed Buffet"],
  korean: ["Korean"],
  bar: ["Bar"],
  indian: ["Indian", "Pakistani", "Bangladeshi", "Afghan"],
  burger: ["Hamburgers", "Hotdogs", "Hotdogs/Pretzels"],
  steak: ["Steakhouse", "Barbecue"],
  seafood: ["Seafood"],
  chicken: ["Chicken"],
  vegetarian: ["Vegan", "Vegetarian", "Salads"],
  african: ["African", "Ethiopian"],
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
