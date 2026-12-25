// The food icons, coloured in as the food is: one for each kind of cuisine
// (lib/cuisineArt.ts; lib/cuisine.ts folds the cities' labels into them) and,
// here, one for a dish that has none among those. Each is the inside of a 16 by
// 16 SVG, and the colours are the same by night and by day, so each is kept
// clear of a white card and of a dark one.
import type { CuisineKind } from "./cuisine";
import { CUISINE_ART } from "./cuisineArt.ts";

// The two that name no one food: every cuisine at once, and a place with none.
const PLAIN_ART = {
  all: "<circle cx=\"8\" cy=\"8\" r=\"5.2\" fill=\"#F3EEE4\" stroke=\"#CFC6B6\" stroke-width=\".5\"/><circle cx=\"8\" cy=\"8\" r=\"3.3\" fill=\"#E4DCCD\"/><g fill=\"#A9ADB3\"><path d=\"M.7 2.2h.6v3h.5v-3h.6v3h.5v-3h.6v3.6a1.3 1.3 0 0 1-.9 1.3v6.5H1.6V7.1A1.3 1.3 0 0 1 .7 5.8z\"/><path d=\"M13.5 2.2c1.3.6 1.9 2.2 1.9 4.6h-.8v6.8h-1.1z\"/></g>",
  other: "<g fill=\"#A9ADB3\"><path d=\"M3.4 1.8h.9v3.4H5V1.8h.9v3.4h.7V1.8h.9v4a1.8 1.8 0 0 1-1.2 1.7v6.7H5V7.5a1.8 1.8 0 0 1-1.6-1.7z\"/><path d=\"M10 1.8c1.8.6 2.7 2.8 2.7 6h-1.3v6.4H10z\"/></g>",
};

const DISH_ART = {
  fries: "<g fill=\"#F5C04D\"><rect x=\"3.6\" y=\"2.4\" width=\"1.7\" height=\"8\" rx=\".5\" transform=\"rotate(-9 4.4 6)\"/><rect x=\"5.7\" y=\"1.3\" width=\"1.7\" height=\"8\" rx=\".5\"/><rect x=\"8\" y=\"2\" width=\"1.7\" height=\"8\" rx=\".5\"/><rect x=\"10.3\" y=\"2.2\" width=\"1.7\" height=\"8\" rx=\".5\" transform=\"rotate(8 11 6)\"/></g><g fill=\"#E0A132\"><rect x=\"7.3\" y=\"3.4\" width=\".8\" height=\"6\"/><rect x=\"9.7\" y=\"4\" width=\".8\" height=\"6\"/></g><path fill=\"#D6392B\" d=\"M2.9 6.8c1.5 1.3 3.2 1.9 5.1 1.9s3.6-.6 5.1-1.9l-1.2 7.3a1 1 0 0 1-1 .8H5.1a1 1 0 0 1-1-.8z\"/><path fill=\"#EF7A5E\" d=\"M6.7 10.5h2.6v2.4H6.7z\"/>",
  croissant: "<path fill=\"#D9924A\" d=\"M1.2 10.8C1.3 6 4.3 3 8 3s6.7 3 6.8 7.8c0 1.2-1.5 1.5-2.1.5-.9-1.8-2.5-2.9-4.7-2.9s-3.8 1.1-4.7 2.9c-.6 1-2.1.7-2.1-.5z\"/><path fill=\"#EDB266\" d=\"M5.9 3.4c1.3-.5 2.9-.5 4.2 0l-.8 5c-.9-.2-1.7-.2-2.6 0z\"/><path d=\"M3 5.9l2.4 3.2M13 5.9l-2.4 3.2\" stroke=\"#B3702F\" stroke-width=\".8\" stroke-linecap=\"round\"/>",
  roll: "<circle cx=\"8\" cy=\"8\" r=\"6.4\" fill=\"#D9924A\"/><path d=\"M8 8.3c.7-.7-.4-1.7-1.3-.9-1.3 1.2-.2 3.5 1.7 3.3 2.5-.2 3.5-2.9 2.2-4.9C9 3.4 5.2 3.6 4 6.3c-1 2.3-.1 4.9 1.9 6.2\" fill=\"none\" stroke=\"#8A4B2A\" stroke-width=\"1.2\" stroke-linecap=\"round\"/><path d=\"M4.2 4.6c1.7-1.7 4.3-2 6.2-.9\" fill=\"none\" stroke=\"#FBF1DF\" stroke-width=\"1.1\" stroke-linecap=\"round\"/>",
  cookie: "<circle cx=\"8\" cy=\"8\" r=\"6.4\" fill=\"#D9A05B\"/><path d=\"M3.3 5.9A5.2 5.2 0 0 1 7 2.9\" fill=\"none\" stroke=\"#EDC487\" stroke-width=\"1\" stroke-linecap=\"round\"/><g fill=\"#6B3F24\"><circle cx=\"6\" cy=\"6.2\" r=\"1.05\"/><circle cx=\"10\" cy=\"5.5\" r=\".9\"/><circle cx=\"8.7\" cy=\"8.8\" r=\"1.1\"/><circle cx=\"5.4\" cy=\"10.2\" r=\".9\"/><circle cx=\"11.5\" cy=\"9.3\" r=\".8\"/><circle cx=\"8.3\" cy=\"12\" r=\".7\"/></g>",
  cake: "<path fill=\"#F3D9A8\" d=\"M1.8 8.6L13 3.9a1.6 1.6 0 0 1 1.2 1.6v3.1z\"/><path fill=\"#F19AAE\" d=\"M1.8 8.6L13 3.9a1.6 1.6 0 0 1 1.2 1.6v.6L6 8.6z\"/><path fill=\"#F9ECD3\" d=\"M1.8 8.6h12.4v5a.8.8 0 0 1-.8.8H2.6a.8.8 0 0 1-.8-.8z\"/><path fill=\"#E58A9E\" d=\"M1.8 10.7h12.4v1.5H1.8z\"/><circle cx=\"10.2\" cy=\"3.6\" r=\"1.5\" fill=\"#D6392B\"/>",
  dumpling: "<path fill=\"#F3E4C8\" stroke=\"#CDB68C\" stroke-width=\".5\" d=\"M1.3 10.6C1.7 6.4 4.4 3.8 8 3.8s6.3 2.6 6.7 6.8c.1 1.1-.8 1.7-1.8 1.7H3.1c-1 0-1.9-.6-1.8-1.7z\"/><path d=\"M4.6 5.5c.1 1.2.6 2 1.3 2.6M8 4.2v3.5M11.4 5.5c-.1 1.2-.6 2-1.3 2.6\" fill=\"none\" stroke=\"#C3A777\" stroke-width=\".9\" stroke-linecap=\"round\"/><path fill=\"#E0A868\" d=\"M2.6 11.3h10.8c-.2.7-.8 1-1.5 1H4.1c-.7 0-1.3-.3-1.5-1z\"/>",
  rice: "<path fill=\"#F6F0E4\" d=\"M2.8 7.9C3 4.9 5.2 3.2 8 3.2s5 1.7 5.2 4.7z\"/><g fill=\"#D8CDB8\"><rect x=\"5.5\" y=\"5.2\" width=\"1.5\" height=\".7\" rx=\".35\" transform=\"rotate(-24 6 5.5)\"/><rect x=\"8.7\" y=\"4.7\" width=\"1.5\" height=\".7\" rx=\".35\" transform=\"rotate(20 9 5)\"/><rect x=\"7.3\" y=\"6.5\" width=\"1.5\" height=\".7\" rx=\".35\"/><rect x=\"10.4\" y=\"6.4\" width=\"1.5\" height=\".7\" rx=\".35\" transform=\"rotate(-18 11 6.7)\"/></g><path fill=\"#3E6FA3\" d=\"M1.8 8h12.4a6.2 5.9 0 0 1-3.9 5.3v.9H5.7v-.9A6.2 5.9 0 0 1 1.8 8z\"/><path fill=\"#6E9ACB\" d=\"M1.8 8h12.4l-.1 1.2H1.9z\"/>",
  soup: "<path d=\"M5.5 5.1c-1.1-1.3 1.1-2.2 0-3.7M8.2 5.1c-1.1-1.3 1.1-2.2 0-3.7M10.9 5.1c-1.1-1.3 1.1-2.2 0-3.7\" fill=\"none\" stroke=\"#A9ADB3\" stroke-width=\"1\" stroke-linecap=\"round\"/><path fill=\"#C9402F\" d=\"M1.5 7.5h13a6.5 6.2 0 0 1-4.1 5.7v.9H5.6v-.9a6.5 6.2 0 0 1-4.1-5.7z\"/><ellipse cx=\"8\" cy=\"7.5\" rx=\"6.5\" ry=\"1.5\" fill=\"#F0B65A\"/><path d=\"M4 7.4q1-.9 2 0t2 0\" fill=\"none\" stroke=\"#FBE9C0\" stroke-width=\".8\" stroke-linecap=\"round\"/><circle cx=\"10.6\" cy=\"7.4\" r=\"1\" fill=\"#FFF6E6\"/><circle cx=\"10.6\" cy=\"7.4\" r=\".45\" fill=\"#F0913C\"/>",
  toast: "<path fill=\"#C97B35\" d=\"M3 6.7C1.5 5.9 1.7 3 4 2.7h8c2.3.3 2.5 3.2 1 4v6.1a1.2 1.2 0 0 1-1.2 1.2H4.2A1.2 1.2 0 0 1 3 12.8z\"/><path fill=\"#F3D9A8\" d=\"M4.2 6.1C3 5.5 3 3.9 4.4 3.9h7.2c1.4 0 1.4 1.6.2 2.2v6.2a.5.5 0 0 1-.5.5H4.7a.5.5 0 0 1-.5-.5z\"/><path fill=\"#F5C04D\" d=\"M6 6.6l3.2-.7.8 3-3.2.8z\"/>",
  bacon: "<path d=\"M3.4 13.2c2-1.2.4-3.3 2.2-4.7 1.9-1.4 1.9-.3 3.5-1.9 1.5-1.5.3-2.7 2.3-4.2\" fill=\"none\" stroke=\"#B5382A\" stroke-width=\"4.6\" stroke-linecap=\"round\" stroke-linejoin=\"round\"/><path d=\"M4.3 13c1.5-1.2.3-3 1.9-4.2 1.7-1.2 2-.3 3.5-1.8 1.3-1.4.5-2.5 2.2-3.9\" fill=\"none\" stroke=\"#F6D9C2\" stroke-width=\"1.3\" stroke-linecap=\"round\" stroke-linejoin=\"round\"/>",
  shrimp: "<path fill=\"#F08A66\" d=\"M12.9 4.6c1.3 2.1 1.2 5-.4 7-1.9 2.3-5.2 2.9-7.7 1.5l1.4-2.6c1.3.7 2.8.5 3.7-.5.7-.8.8-1.9.4-2.9-1.5.7-3.4.4-4.5-.8C5 5.4 5 4 5.7 2.9c2.7-1 5.7-.6 7.2 1.7z\"/><path fill=\"#F6B79E\" d=\"M4.8 13.1l1.4-2.6L3 10.2l-1 1.7 1.1.3-.4 1.2z\"/><path d=\"M12.8 7.3l-2.5.2M12.1 11l-2-1.3M8.2 13.5l-.1-2.7\" stroke=\"#C95F3F\" stroke-width=\".8\" stroke-linecap=\"round\"/><circle cx=\"7.7\" cy=\"4.4\" r=\".6\" fill=\"#2C2521\"/><path d=\"M5.7 2.9C4 2.3 2.6 2.6 1.5 3.8\" fill=\"none\" stroke=\"#C95F3F\" stroke-width=\".7\" stroke-linecap=\"round\"/>",
  salad: "<circle cx=\"5\" cy=\"6\" r=\"2.5\" fill=\"#5FA648\"/><circle cx=\"8.6\" cy=\"4.7\" r=\"2.7\" fill=\"#8CC45A\"/><circle cx=\"11.7\" cy=\"6.3\" r=\"2.2\" fill=\"#4E9A4B\"/><circle cx=\"7\" cy=\"6.7\" r=\"1.3\" fill=\"#D6392B\"/><circle cx=\"10.2\" cy=\"6.9\" r=\"1.1\" fill=\"#F5C04D\"/><path fill=\"#D8A468\" d=\"M1.7 7.8h12.6a6.3 6 0 0 1-12.6 0z\"/><path fill=\"#EFC48C\" d=\"M1.7 7.8h12.6l-.1 1.2H1.8z\"/>",
  pasta: "<ellipse cx=\"8\" cy=\"10.4\" rx=\"7\" ry=\"3.7\" fill=\"#F3EEE4\" stroke=\"#CFC6B6\" stroke-width=\".5\"/><path fill=\"#F0C35A\" d=\"M3.7 9.6C3.7 6.4 5.5 4.6 8 4.6s4.3 1.8 4.3 5c0 1.3-1.9 2.1-4.3 2.1s-4.3-.8-4.3-2.1z\"/><path d=\"M4.8 9.4c.5-2.3 1.7-3.4 3.3-3.4M6.2 10.5c.2-2 1-3.1 2.5-3.2s2.4.9 2.5 2.6M8 10.9c.1-1 .5-1.6 1.2-1.7\" fill=\"none\" stroke=\"#CF9A2F\" stroke-width=\".8\" stroke-linecap=\"round\"/><circle cx=\"6.3\" cy=\"6.2\" r=\"1.2\" fill=\"#D6392B\"/><path fill=\"#4E9A4B\" d=\"M8.3 4.7c.2-1.3 1.2-2 2.7-1.9 0 1.4-1 2.2-2.7 1.9z\"/>",
  dosa: "<ellipse cx=\"8\" cy=\"11.6\" rx=\"7\" ry=\"2.6\" fill=\"#F3EEE4\" stroke=\"#CFC6B6\" stroke-width=\".5\"/><path fill=\"#D9924A\" d=\"M1.7 8.9L12.9 3.3c1.2-.5 2.3 1 1.4 2L6.7 12c-1.5 1.3-3.9 1-4.9-.6-.5-.8-.6-1.8-.1-2.5z\"/><path fill=\"#EDB266\" d=\"M2.5 8.5l10.3-5c.9-.4 1.7.7.9 1.4L5 10.9C3.7 11.5 2 9.9 2.5 8.5z\"/><circle cx=\"12.5\" cy=\"10.9\" r=\"1.3\" fill=\"#5FA648\"/>",
  egg: "<path fill=\"#FBF7EE\" stroke=\"#D8CDB8\" stroke-width=\".5\" d=\"M7.3 1.9c2.7-.5 4.2 1.3 5.3 3 1.1 1.6 2.5 2.9 2 5.1-.6 2.4-2.7 2.2-4.3 3.1-1.7 1-3.2 1.7-5.2.8C2.9 12.9 3 11.2 2.1 9.6 1.2 8 1.1 6.1 2.5 4.7 3.9 3.3 5.2 2.3 7.3 1.9z\"/><circle cx=\"7.9\" cy=\"7.8\" r=\"2.9\" fill=\"#F2A93B\"/><path d=\"M6.2 7.2a2 2 0 0 1 1.3-1.3\" fill=\"none\" stroke=\"#FBDC9A\" stroke-width=\".8\" stroke-linecap=\"round\"/>",
  soda: "<path d=\"M9 5.5l1-3.7 2.3-.5\" fill=\"none\" stroke=\"#D9483B\" stroke-width=\"1.2\" stroke-linecap=\"round\" stroke-linejoin=\"round\"/><path fill=\"#F2E3C4\" d=\"M3.8 5.2h8.4l-1 8.2a1.4 1.4 0 0 1-1.4 1.2H6.2a1.4 1.4 0 0 1-1.4-1.2z\"/><path fill=\"#D9483B\" d=\"M4.15 8h7.7l-.4 3.2H4.55z\"/><rect x=\"3.1\" y=\"4.3\" width=\"9.8\" height=\"1.5\" rx=\".75\" fill=\"#FFF7E6\"/>",
  pickle: "<g transform=\"rotate(-38 8 8)\"><rect x=\"1.4\" y=\"5\" width=\"13.2\" height=\"6\" rx=\"3\" fill=\"#6E9E3C\"/><path d=\"M3 6.9q5-1.3 10 0\" fill=\"none\" stroke=\"#A3C86A\" stroke-width=\"1\" stroke-linecap=\"round\"/><g fill=\"#4C7528\"><circle cx=\"4.4\" cy=\"9\" r=\".6\"/><circle cx=\"7\" cy=\"8.5\" r=\".6\"/><circle cx=\"9.6\" cy=\"9.2\" r=\".6\"/><circle cx=\"12\" cy=\"8.4\" r=\".6\"/></g></g>",
  stack: "<path fill=\"#D9924A\" d=\"M2.2 5.8C2 3.4 4.6 2.2 8 2.2s6 1.2 5.8 3.6z\"/><path d=\"M5 4.2l.8-.3M8 3.6h.8M10.7 4.4l.7.3\" stroke=\"#F6DDB0\" stroke-width=\".7\" stroke-linecap=\"round\"/><path fill=\"#5FA648\" d=\"M1.5 6.9q1.1-1.1 2.2 0t2.2 0 2.2 0 2.2 0 2.2 0 2.2 0v.7H1.5z\"/><rect x=\"1.9\" y=\"7.5\" width=\"12.2\" height=\"1.5\" rx=\".6\" fill=\"#E58A7E\"/><rect x=\"1.9\" y=\"8.9\" width=\"12.2\" height=\"1.5\" rx=\".6\" fill=\"#C2453A\"/><path fill=\"#F5C04D\" d=\"M2 10.3h12l-2.3 1.5-2.2-1.3-2 1.4-2.2-1.5z\"/><path fill=\"#D9924A\" d=\"M2.2 11.5h11.6v.8a1.7 1.7 0 0 1-1.7 1.7H3.9a1.7 1.7 0 0 1-1.7-1.7z\"/>",
  plate: "<circle cx=\"8\" cy=\"8\" r=\"6.6\" fill=\"#F3EEE4\" stroke=\"#CFC6B6\" stroke-width=\".5\"/><circle cx=\"8\" cy=\"8\" r=\"4.3\" fill=\"#E4DCCD\"/><path fill=\"#D6392B\" d=\"M5.7 8.7c0-1.6 1-2.7 2.4-2.7s2.3 1 2.3 2.6-1 1.9-2.3 1.9-2.4-.2-2.4-1.8z\"/><path fill=\"#4E9A4B\" d=\"M8.3 6c.1-1.2 1-1.9 2.3-1.8 0 1.2-.9 2-2.3 1.8z\"/>",
};

export type FoodKind = CuisineKind | keyof typeof CUISINE_ART | keyof typeof PLAIN_ART | keyof typeof DISH_ART;

// The cuisines are drawn on a grid twice as fine.
const fitted = Object.fromEntries(Object.entries(CUISINE_ART).map(([k, art]) => [k, `<g transform="scale(.5)">${art}</g>`])) as Record<keyof typeof CUISINE_ART, string>;

export const FOOD_ART: Record<FoodKind, string> = { ...fitted, ...PLAIN_ART, ...DISH_ART };

// Which picture a dish gets, read off its name. The first match wins, so the
// more particular words come first: an ice cream sandwich is an ice cream. A
// dish with none of its own borrows its restaurant's kind of cuisine, or a
// plain plate.
const DISHES: [RegExp, FoodKind][] = [
  [/ice cream|gelato|sorbet|soft serve/, "icecream"], [/pizza|slice|\bpie\b/, "pizza"], [/burger|smash/, "burger"], [/fries|frites/, "fries"],
  [/dumpling|bao|gyoza|mandu|momo|pierogi|wonton|xlb/, "dumpling"], [/croissant|pastry|danish/, "croissant"], [/cinnamon|\brolls?$/, "roll"], [/cookie/, "cookie"], [/donut|doughnut/, "donut"],
  [/cake|tiramisu|babka|tart/, "cake"], [/taco|burrito|birria|quesadilla|carnitas/, "mexican"], [/pancake|waffle/, "stack"], [/toast/, "toast"],
  [/\bpho\b|ph\u1edf/, "vietnamese"], [/pad thai/, "thai"], [/bibimbap/, "korean"], [/paella/, "spanish"], [/empanada/, "latin"], [/falafel|shawarma/, "middleeastern"], [/souvlaki|gyro/, "greek"],
  [/ramen|soup|stew|noodle|jjigae/, "soup"], [/pasta|cacio|spaghetti|rigatoni|gnocchi|lasagna|carbonara/, "pasta"], [/dosa|crepe/, "dosa"],
  [/shrimp|prawn/, "shrimp"], [/sushi|omakase|nigiri|sashimi|onigiri/, "japanese"], [/oyster|lobster|fish|crab|clam|salmon/, "seafood"], [/salad/, "salad"],
  [/bagel|\blox\b/, "bagel"], [/hot ?dog/, "american"], [/sandwich|sub\b|hero|pastrami|\bblt\b/, "sandwich"],
  [/brisket|\bribs\b|bbq|barbecue/, "barbecue"], [/steak|\brib|porterhouse/, "steak"], [/chicken|wings/, "chicken"],
  [/rice|biryani|risotto/, "rice"], [/curry|masala|tikka/, "indian"], [/bacon/, "bacon"], [/egg|omelet/, "egg"], [/coffee|espresso|latte|matcha|\btea\b/, "coffee"],
  [/martini|cocktail|\bbeer\b|\bwine\b|margarita/, "bar"], [/egg cream|soda|lemonade/, "soda"], [/pickle/, "pickle"],
];

export function dishFood(dish: string, cuisine?: CuisineKind | null): FoodKind {
  const name = dish.toLowerCase();
  return DISHES.find(([re]) => re.test(name))?.[1] ?? (cuisine && cuisine !== "other" ? cuisine : "plate");
}
