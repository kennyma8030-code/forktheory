# NYCEats frontend

React + Vite + TypeScript, with MapLibre GL for the map.

```sh
npm install
npm run dev        # http://localhost:5173, proxies /api to uvicorn on :8000
```

Run the API alongside it from the repo root:

```sh
uvicorn app.main:app --reload
```

When :8000 or :5173 is taken, name another API and another port:

```sh
API_PROXY=http://localhost:8010 npm run dev -- --port 5180
```

```sh
npm run typecheck
npm test           # node's own runner over tests/*.test.ts, no browser
```

```sh
npm run build      # type-checks, then writes frontend/dist
```

FastAPI serves `frontend/dist` at `/`, so after a build the whole site runs
from `uvicorn` alone. There is no other page: without a build the API still
works, and `/` and every other page path answer 503 with a line saying the
frontend is not built, which the boot log repeats as a warning.

## Deploy

`frontend/dist` is not committed, so the web service has to build it on every
deploy. Three Railway services build from this repo and only the web one needs
Node, so the build step lives in files only that service reads:

- `railpack.web.json` is the web service's Railpack config. Railpack sees
  `requirements.txt` and plans a Python image; this file adds Node to the
  build and appends the React build to the Python provider's own `build`
  step (the `"..."` keeps that step's commands), whose `/app` is what ships,
  so `frontend/dist` is in the image. `node_modules` is removed afterwards
  because nothing at runtime reads it. The web service reads the file because
  it has the variable `RAILPACK_CONFIG_FILE=railpack.web.json`. It is plain
  JSON with no comments, which is why the explanation is here.
- `railway.web.json` puts the web service on the Railpack builder, with the
  start command, a health check on `/healthz` and the restart policy it has
  today. It is only needed while Railway still reads `railway.json`, which
  otherwise builds every service with Nixpacks; the web service's config file
  path is set to `/railway.web.json`. Railway stops reading these files on
  2026-12-01 and uses the service's own settings from then on, so anything
  here that should outlive that date, the health check in particular, has to
  be set on the service as well. The file can be deleted after that.

The poller and the extract runner set neither, so their builds stay
Python-only.

A failed npm step fails the build, and Railway marks a deploy failed when the
health check does not answer 2xx in time; a failed deploy is not made the
active one. A build step that is skipped rather than failed is different:
`/healthz` reads the database and never looks at the page, so the deploy comes
up with a working API and the 503 above at every page path.

## What a visit downloads, and when

A request to the server is a trip across the country, so what counts is how
many of them wait for each other. In the order they happen:

1. `index.html`, with `src/early.ts` built into it by `plugins.js`. Before
   anything else has been fetched it asks for everything the address opens on
   (`src/lib/paths.ts` `firstReads`), the list first. The client
   (`src/api/client.ts`) then takes those answers instead of asking again.
   A read added to the first screen belongs in `firstReads` too; an address
   that differs in one letter is a different answer, asked for twice.
2. The entry bundle: the frame, the list and the search. Beside it, where the
   connection has room, the map's own files, which are three times its size.
3. Once the list is up (`src/hooks/useAhead.ts`): the panels left out of the
   bundle (`later` in `src/App.tsx`) and the city's names for the search.

A returning reader is shown what they were last sent while the server is asked
whether it still holds (`src/lib/keep.ts`). The store is the browser's own
HTTP cache, so an answer marked `no-store` is never shown this way.

The styles of the panels stay in the main stylesheet (`src/styles/parts.ts`),
because their order decides between them. The build leaves a `.br` and a `.gz`
beside every file, which `app/pages.py` sends as they are.

## The map

One MapLibre map stays in the page from city to city and behind the reader's
own page, so that going between them never loads it again. Its style is written by
hand in `src/map/style.ts` over OpenFreeMap's public vector tiles, which need
no key; labels are drawn in Hanken Grotesk, the site's own face, from the font files
`@fontsource/hanken-grotesk` ships. Its colours are the `--map-*` tokens in `src/styles/tokens.css`, which
follow the page's night or day theme; flipping the theme re-reads them and
restyles the map in place, keeping the camera and the pins.

Coordinates come from the API (`location` on every list row, `locations` on a
restaurant), which serves them from the per-city files in `app/data/` (`app/geo.py`
lists them). They are written by `locations.py` at the repo root from each
city's public inspection or licence data; re-run it to refresh. New York, Los Angeles,
San Diego, Austin, Chicago, Toronto and Denver have one; San Diego's county publishes no
coordinates, so its addresses are geocoded by the US Census Bureau. Every other city opens centred on the table in
`src/lib/cities.ts`, with a list and no pins. `SPEC.md` ("where a place is") says
which places have a location and where the neighborhoods come from.

Every place the map holds is a dot, and the best placed of those in view that
have room wear a pin with their food and score (`src/lib/pins.ts`). Places with
too few voices for a score are grey dots that come up close to the streets.

- **The whole list** gives the map its first 3,000 places (`PIN_LIMIT` in
  `src/lib/paging.ts`, which has to be the API's `PIN_POOL`).
- **Where the reader moves to** is asked for on its own once the map rests
  (`src/hooks/useNearby.ts`), a quarter past each edge, so a short drag asks for
  nothing. It adds to the map and leaves the list alone; "Search this area" is
  what narrows the list.
- **New pins go up four to a frame** (`AT_ONCE` in `src/map/MapView.tsx`),
  because a hundred at once held the map still just as a zoom came to rest.

## URLs

A bare URL opens the reader's home city: there is no landing page for now, and
the one there was is kept unused in `src/components/home`. `src/state/route.ts`
reads and writes the rest; an address it no longer writes is still read, so old
links open.

- `?subreddit=FoodNYC` is a city, on its list. `sort` is the ranking (`loved`
  is the one shown as "Highest rated", and keeps the id it had as "Most
  loved"), and `window`, `topic`, `cuisine`, `borough`, `hood`, `price`,
  `open`, `good`, `need` and `flaw` narrow it. The last three may be given more
  than once.
- `mine=been` or `mine=want` is the reader's own list there, `q=` a search and
  `ask=` a question.
- `page=collections` is the reader's collections and `collection=` one of them,
  which is the link that is shared. `page=analytics` only says that it is being
  built. `page=trending`, which is gone, opens the list.
- `r` is the restaurant open beside any of them.
- `?profile=1` is the reader's account, and names the profile's other pages.
- `dev=1` adds the per-comment "Extraction" link and its level sort.

## Layout

```
src/
  brand.ts      the product name, in one place
  api/          fetch wrappers and response types
  hooks/        data hooks (ranking, places near the view, search, facets, restaurant, paging, route)
  state/        the route in the URL, the current city, the filters, the reader's own places
  lib/          the pure parts, which the tests cover: sorts, scores, wording, pins, layout
  map/          the MapLibre view, its pins and its style
  styles/       tokens (a night and a day palette), global rules and shared controls (ui.css)
  components/
    home/       the landing page, unused for now: hero over the wall, then the cities
    shell/      the side bar and the window the map is seen through
    city/       a city's list, the reader's own list, the card both are made of
    collections/  the reader's collections, one of them, and sharing it
    search/     the search dialog and a search's results
    ask/        a question and its answer
    place/      one restaurant: about it, its comments, the reader's own visit
    profile/    the reader's places, settings and account, and the rating dialog
    snow/       the snow that falls in front of everything
    ui/         menus, switches, scores, food pictures and other shared controls
```
