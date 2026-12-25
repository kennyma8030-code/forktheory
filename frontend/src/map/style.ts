// The map's style, written by hand for this app rather than taken from a
// stock one: flat land, water and parks, thin faint lines for the roads that
// give a city its shape, and the names of its neighbourhoods. No buildings,
// no shop or station icons, no highway shields. The restaurants are the only
// things on it that ask to be looked at: each is a dot in its score's colour,
// drawn here because there are thousands of them, and the few with room for
// it wear a pin laid over the map instead (MapView.tsx).
//
// Tiles are OpenFreeMap's public vector tiles (the OpenMapTiles schema),
// which need no key.
import type { GeoJSONSourceSpecification, MapOptions } from "maplibre-gl";
import latin500 from "@fontsource/hanken-grotesk/files/hanken-grotesk-latin-500-normal.woff2";
import latinExt500 from "@fontsource/hanken-grotesk/files/hanken-grotesk-latin-ext-500-normal.woff2";
import latin600 from "@fontsource/hanken-grotesk/files/hanken-grotesk-latin-600-normal.woff2";
import latinExt600 from "@fontsource/hanken-grotesk/files/hanken-grotesk-latin-ext-600-normal.woff2";
import { LINEUP } from "../lib/cities";
import { scoreHue } from "../lib/pins";

type Style = Exclude<NonNullable<MapOptions["style"]>, string>;
type Layer = Style["layers"][number];

const TILES = "https://tiles.openfreemap.org/planet";
const FONTS = "https://tiles.openfreemap.org/fonts/";
const FALLBACK_FONT = "Noto Sans Regular";

export const ATTRIBUTION: { label: string; href: string }[] = [
  { label: "OpenFreeMap", href: "https://openfreemap.org" },
  { label: "© OpenMapTiles", href: "https://www.openmaptiles.org/" },
  { label: "© OpenStreetMap", href: "https://www.openstreetmap.org/copyright" },
];

/** The tile server has no Hanken Grotesk, so the labels are drawn in the browser from
 *  the same Hanken Grotesk files the package ships (the style's `font-faces`). A
 *  character those files lack falls back to the glyph server, which is asked
 *  for a stack it does not have; this sends that request to one it does. */
export function fontRequest(url: string): { url: string } | undefined {
  if (!url.startsWith(FONTS)) return undefined;
  return { url: url.replace(/^(.*\/fonts\/)[^/]+\//, `$1${encodeURIComponent(FALLBACK_FONT)}/`) };
}

// The Latin Extended block as Google Fonts cuts it; the plain Latin file is
// listed after it without a range, so it answers for everything else.
const LATIN_EXT = [
  "U+0100-02BA", "U+02BD-02C5", "U+02C7-02CC", "U+02CE-02D7", "U+02DD-02FF", "U+0304", "U+0308", "U+0329",
  "U+1D00-1DBF", "U+1E00-1E9F", "U+1EF2-1EFF", "U+2020", "U+20A0-20AB", "U+20AD-20C0", "U+2113", "U+2C60-2C7F",
  "U+A720-A7FF",
];

const absolute = (path: string) => new URL(path, window.location.href).href;
const face = (ext: string, latin: string) => [
  { url: absolute(ext), "unicode-range": LATIN_EXT },
  { url: absolute(latin) },
];

const token = (name: string, fallback: string) =>
  getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;

const NAME = ["coalesce", ["get", "name:en"], ["get", "name:latin"], ["get", "name"]];
const classIn = (...classes: string[]) => ["match", ["get", "class"], classes, true, false];
const grow = (...stops: number[]) => ["interpolate", ["exponential", 1.6], ["zoom"], ...stops];

/** The dots' source, and the layer that draws those with a score. */
export const PLACES = "places";
/** Those with too few voices for one. They are most of a city, so from high up
 *  they would only be grain over the ones worth looking at: they come up as
 *  the reader gets down among the streets. */
export const QUIET = "places-quiet";
const QUIET_FROM = 13;
/** The layers that name a part of the city, which no pin covers. */
export const AREA_NAMES = ["neighbourhood", "town", "city"];

export type PlaceDots = Extract<GeoJSONSourceSpecification["data"], { type: "FeatureCollection" }>;

/** A list's places as the map takes them. `k` is the key and `h` the hue of
 *  its score, left out for one with too few voices. The best come last, to
 *  lie on top. */
export const placeDots = (pins: { key: string; lat: number; lng: number; pct?: number | null; tint?: number }[], average: number): PlaceDots => ({
  type: "FeatureCollection",
  features: pins.map((p) => ({
    type: "Feature" as const,
    properties: { k: p.key, ...((p.tint ?? p.pct) == null ? {} : { h: scoreHue((p.tint ?? p.pct) as number, average) }) },
    geometry: { type: "Point" as const, coordinates: [p.lng, p.lat] },
  })).reverse(),
});

// The level the far ground is drawn from. Close up its coasts would be seen to
// differ from the fine ones, so it is faded out there rather than taken off
// the map: a layer that is off is not loaded, and it has to be there already
// when the way out begins.
const FAR_LEVEL = 6;
const FAR_FADE = ["interpolate", ["linear"], ["zoom"], 9.5, 1, 10.5, 0];

const isDay = () => document.documentElement.getAttribute("data-theme") === "day";

/** How strongly the dots are drawn, less than a pin so that a pin leads. */
export const dotOpacity = () => (isDay() ? 0.8 : 0.75);

/** The style in the theme that is on <html> now, with the dots it is to
 *  carry. Called again when the theme flips (MapView), so the map turns with
 *  the page. */
export function mapStyle(places: PlaceDots): Style {
  // Read from styles/tokens.css, so the map and the page share one palette.
  // The fallbacks are night's, the default theme's.
  const water = token("--map-water", "#161513");
  const land = token("--map-land", "#22201E");
  const land2 = token("--map-land-2", "#292726");
  const park = token("--map-park", "#212C23");
  const waterInk = token("--map-water-ink", "#6F8799");
  const label = token("--map-label", "#8E9197");
  // Most of a city has too few voices for a score; so many greys have to be faint.
  const quiet = isDay() ? "rgba(92, 86, 78, .45)" : "rgba(161, 157, 152, .42)";
  const ink = token("--map-ink", "#E6E4DE");
  const road1 = token("--map-road", "rgba(255, 255, 255, .13)");
  const road2 = token("--map-road-2", "rgba(255, 255, 255, .07)");
  const halo = { "text-halo-color": land, "text-halo-width": 1.4 };

  // A dot under a pin is put away (MapView.tsx), its edge with it.
  const unlessFaced = (size: number) => ["case", ["boolean", ["feature-state", "face"], false], 0, size];

  // Each class of road is one of the theme's two road colours, so the big
  // roads carry the city's shape.
  const road = (id: string, classes: string[], minzoom: number, color: string, widths: number[]) => ({
    id, type: "line", source: "omt", "source-layer": "transportation", minzoom,
    // Tunnels are left out: a road nobody can see from the street is not part of the shape.
    filter: ["all", ["==", ["geometry-type"], "LineString"], classIn(...classes), ["!=", ["get", "brunnel"], "tunnel"]],
    layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": color, "line-width": grow(...widths) },
  });

  const layers = [
    { id: "land", type: "background", paint: { "background-color": land } },
    // The way out of a city outruns the tiles of the levels it crosses, and
    // would show bare land with hard edges. The far ground is a tile or two,
    // under the fine ones, which cover it as they come.
    {
      id: "far-park", type: "fill", source: "far", "source-layer": "park",
      paint: { "fill-color": park, "fill-opacity": FAR_FADE },
    },
    {
      id: "far-water", type: "fill", source: "far", "source-layer": "water",
      paint: { "fill-color": water, "fill-opacity": FAR_FADE },
    },
    {
      id: "built", type: "fill", source: "omt", "source-layer": "landuse",
      filter: classIn("industrial", "commercial", "retail", "railway", "military", "quarry"),
      paint: { "fill-color": land2 },
    },
    {
      id: "green", type: "fill", source: "omt", "source-layer": "landcover",
      filter: classIn("grass", "wood"),
      paint: { "fill-color": park, "fill-opacity": 0.7 },
    },
    {
      id: "green-use", type: "fill", source: "omt", "source-layer": "landuse",
      filter: classIn("cemetery", "pitch", "playground", "stadium"),
      paint: { "fill-color": park, "fill-opacity": 0.7 },
    },
    { id: "park", type: "fill", source: "omt", "source-layer": "park", paint: { "fill-color": park } },
    {
      id: "runway", type: "line", source: "omt", "source-layer": "aeroway", minzoom: 11,
      filter: ["all", ["==", ["geometry-type"], "LineString"], classIn("runway")],
      paint: { "line-color": land2, "line-width": grow(11, 2, 16, 40) },
    },
    // Without the swimming pools, which from a street up look like specks of dirt.
    {
      id: "water", type: "fill", source: "omt", "source-layer": "water",
      filter: ["!=", ["get", "class"], "swimming_pool"],
      paint: { "fill-color": water },
    },
    {
      id: "waterway", type: "line", source: "omt", "source-layer": "waterway", minzoom: 9,
      paint: { "line-color": water, "line-width": grow(9, 0.6, 16, 5) },
    },

    // Major roads from far out; lesser ones only as the reader zooms in.
    road("road-minor", ["minor"], 13.2, road2, [13.2, 0.4, 16, 2, 19, 12]),
    road("road-mid", ["secondary", "tertiary"], 11.5, road2, [11.5, 0.5, 14, 1.6, 19, 16]),
    road("road-major", ["motorway", "trunk", "primary"], 6, road1, [6, 0.4, 11, 0.9, 14, 2.4, 19, 20]),

    {
      id: "street-name", type: "symbol", source: "omt", "source-layer": "transportation_name", minzoom: 15,
      // Streets only: the layer also names ferry routes and rail lines.
      filter: classIn("motorway", "trunk", "primary", "secondary", "tertiary", "minor"),
      layout: {
        "symbol-placement": "line", "text-field": NAME, "text-font": ["Hanken Grotesk Medium"], "text-size": 11,
        "text-max-angle": 30, "symbol-spacing": 420,
      },
      paint: { "text-color": label, ...halo },
    },
    {
      id: "water-name", type: "symbol", source: "omt", "source-layer": "water_name", minzoom: 8,
      filter: ["==", ["geometry-type"], "Point"],
      layout: {
        "text-field": NAME, "text-font": ["Hanken Grotesk Medium"], "text-size": 11.5, "text-letter-spacing": 0.08, "text-max-width": 6,
      },
      paint: { "text-color": waterInk, "text-halo-color": water, "text-halo-width": 1 },
    },
    {
      id: "river-name", type: "symbol", source: "omt", "source-layer": "water_name", minzoom: 10,
      filter: ["==", ["geometry-type"], "LineString"],
      layout: {
        "symbol-placement": "line", "text-field": NAME, "text-font": ["Hanken Grotesk Medium"], "text-size": 11.5,
        "text-letter-spacing": 0.08, "symbol-spacing": 500,
      },
      paint: { "text-color": waterInk, "text-halo-color": water, "text-halo-width": 1 },
    },
    // Above the ground and its water, under the names of the city's parts.
    {
      id: QUIET, type: "circle", source: PLACES, minzoom: QUIET_FROM, filter: ["!", ["has", "h"]],
      paint: {
        "circle-color": quiet,
        "circle-radius": ["interpolate", ["linear"], ["zoom"], QUIET_FROM, 0, QUIET_FROM + 1, unlessFaced(3), 16, unlessFaced(5.5)],
        "circle-stroke-width": ["interpolate", ["linear"], ["zoom"], QUIET_FROM, 0, 14, unlessFaced(1.5)],
        "circle-stroke-color": land,
        "circle-opacity": dotOpacity(), "circle-opacity-transition": { duration: 200 },
        "circle-stroke-opacity": dotOpacity(), "circle-stroke-opacity-transition": { duration: 200 },
      },
    },
    {
      id: PLACES, type: "circle", source: PLACES, filter: ["has", "h"],
      paint: {
        "circle-color": ["to-color", ["concat", "hsl(", ["to-string", ["get", "h"]], isDay() ? ", 46%, 44%)" : ", 42%, 47%)"]],
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 10, unlessFaced(1.4), 12, unlessFaced(2.4), 14, unlessFaced(4), 16, unlessFaced(7)],
        "circle-stroke-width": ["interpolate", ["linear"], ["zoom"], 11, unlessFaced(0.5), 14, unlessFaced(1.5)],
        "circle-stroke-color": land,
        "circle-opacity": dotOpacity(), "circle-opacity-transition": { duration: 200 },
        "circle-stroke-opacity": dotOpacity(), "circle-stroke-opacity-transition": { duration: 200 },
      },
    },

    {
      id: "neighbourhood", type: "symbol", source: "omt", "source-layer": "place", minzoom: 11,
      filter: classIn("suburb", "quarter", "neighbourhood", "borough"),
      layout: {
        "text-field": NAME, "text-font": ["Hanken Grotesk Medium"],
        "text-size": ["interpolate", ["linear"], ["zoom"], 11, 11, 15, 13.5], "text-max-width": 7, "text-padding": 8,
      },
      paint: { "text-color": label, ...halo },
    },
    {
      id: "town", type: "symbol", source: "omt", "source-layer": "place", minzoom: 8, maxzoom: 14,
      filter: classIn("town", "village"),
      layout: {
        "text-field": NAME, "text-font": ["Hanken Grotesk Medium"],
        "text-size": ["interpolate", ["linear"], ["zoom"], 8, 11, 13, 14], "text-max-width": 7, "text-padding": 6,
      },
      paint: { "text-color": label, ...halo },
    },
    {
      id: "city", type: "symbol", source: "omt", "source-layer": "place", minzoom: 3, maxzoom: 10.5,
      // The landing page's pins say their own names (map.css .city).
      filter: ["all", classIn("city"), ["match", NAME, LINEUP.map((c) => c.name), false, true]],
      layout: {
        "symbol-sort-key": ["coalesce", ["get", "rank"], 20],
        "text-field": NAME, "text-font": ["Hanken Grotesk SemiBold"],
        "text-size": ["interpolate", ["linear"], ["zoom"], 3, 11, 10, 17], "text-max-width": 7, "text-padding": 8,
      },
      paint: { "text-color": ink, ...halo },
    },
    {
      id: "state", type: "symbol", source: "omt", "source-layer": "place", minzoom: 3, maxzoom: 7,
      filter: classIn("state", "province"),
      layout: {
        "text-field": NAME, "text-font": ["Hanken Grotesk Medium"], "text-size": 11, "text-max-width": 6,
      },
      paint: { "text-color": label, ...halo },
    },
  ];

  return {
    version: 8,
    glyphs: `${FONTS}{fontstack}/{range}.pbf`,
    "font-faces": { "Hanken Grotesk Medium": face(latinExt500, latin500), "Hanken Grotesk SemiBold": face(latinExt600, latin600) },
    sources: { omt: { type: "vector", url: TILES }, far: { type: "vector", url: TILES, maxzoom: FAR_LEVEL }, [PLACES]: { type: "geojson", data: places, promoteId: "k" } },
    // Built loosely above and checked by MapLibre when the style loads; its
    // layer types are a union too wide to write each layer against by hand.
    layers: layers as unknown as Layer[],
  };
}
