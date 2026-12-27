// An answer from before is shown while it is asked again (lib/keep.ts), and
// what the page asks for before its bundle has come (lib/paths.ts). Run with
// `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { FRESH_MS, OLD_MS, OPEN_NOW_MS, clockAhead, learnClock, look } from "../src/lib/keep.ts";
import { FACETS, HOODS, firstReads, rankingPath, rankingPinsPath } from "../src/lib/paths.ts";
import { opened, loadSettings } from "../src/lib/settings.ts";
import { parseRoute } from "../src/state/route.ts";

const NOW = Date.parse("2026-12-27T12:00:00Z");

/** A browser whose cache holds `kept`, `age` old, over a server that says `now`. */
function browser(kept: string | null, age: number, now: string | Error, status = 200) {
  const asked: string[] = [];
  const say = (text: string, at: number, s = 200) => new Response(text, { status: s, headers: { Date: new Date(at).toUTCString() } });
  const ask = async (_url: string, init?: RequestInit) => {
    asked.push(init?.cache ?? "default");
    if (init?.cache === "force-cache" && kept !== null) return say(kept, NOW - age, status);
    if (now instanceof Error) throw now;
    return say(now, NOW);
  };
  return { asked, look: (url = "/api/x") => look(url, {}, ask, () => NOW) };
}

test("a first visit is one ordinary request and nothing from before", async () => {
  const b = browser(null, 0, "new");
  const l = b.look();
  assert.equal(await l.kept, null);
  assert.equal(await (await l.now).text(), "new");
  assert.deepEqual(b.asked, ["force-cache"]);
});

test("an answer a minute old is the answer, and is not asked about", async () => {
  const b = browser("old", FRESH_MS - 1000, "new");
  const l = b.look();
  assert.equal(await l.kept, null);
  assert.equal(await (await l.now).text(), "old");
  assert.deepEqual(b.asked, ["force-cache"]);
});

test("an older one is shown, and asked about behind it", async () => {
  const b = browser("old", 86_400_000, "new");
  const l = b.look();
  assert.equal(await l.kept, "old");
  assert.equal(await (await l.now).text(), "new");
  assert.deepEqual(b.asked, ["force-cache", "no-cache"]);
});

test("one too old to show is only asked about", async () => {
  const b = browser("old", OLD_MS + 1000, "new");
  const l = b.look();
  assert.equal(await l.kept, null);
  assert.equal(await (await l.now).text(), "new");
});

test("what is open now is not shown from an hour ago", async () => {
  const late = browser("old", OPEN_NOW_MS + 1000, "new");
  assert.equal(await late.look("/api/ledger?window=365&open_now=true").kept, null);
  const soon = browser("old", OPEN_NOW_MS - 1000, "new");
  assert.equal(await soon.look("/api/ledger?window=365&open_now=true").kept, "old");
});

test("a clock set wrong only means that it is asked about", async () => {
  const b = browser("old", -3_600_000, "new");
  const l = b.look();
  assert.equal(await l.kept, "old");
  assert.equal(await (await l.now).text(), "new");
});

test("a device clock that is off is corrected by the first answer known to be the server's", async () => {
  const OFF = 5 * 60_000;
  const said = Date.now() + OFF; // the server's clock, five minutes ahead of ours
  const asked: string[] = [];
  const ask = async (_url: string, init?: RequestInit) => {
    asked.push(init?.cache ?? "default");
    return new Response("x", { headers: { Date: new Date(said).toUTCString() } });
  };
  assert.equal(clockAhead(), 0);
  await look("/api/a", {}, ask).now;
  assert.deepEqual(asked, ["force-cache", "no-cache"]);
  assert.ok(Math.abs(clockAhead() - OFF) < 3000);
  // From here on, one trip for what the browser did not have.
  await look("/api/b", {}, ask).now;
  assert.deepEqual(asked.slice(2), ["force-cache"]);
  learnClock(Date.now(), Date.now());
  assert.equal(clockAhead(), 0);
});

test("a refusal is never shown as an answer from before", async () => {
  const b = browser("busy", 3_600_000, "new", 503);
  const l = b.look();
  assert.equal(await l.kept, null);
  assert.equal((await l.now).status, 200);
});

test("a server out of reach fails the read, not what was kept", async () => {
  const b = browser("old", 3_600_000, new TypeError("offline"));
  const l = b.look();
  assert.equal(await l.kept, "old");
  await assert.rejects(l.now, /offline/);
  const none = browser(null, 0, new TypeError("offline")).look();
  assert.equal(await none.kept, null);
  await assert.rejects(none.now, /offline/);
});

const at = (search: string) => opened(parseRoute(search), loadSettings(null));

test("the bare address asks for the home city's list and its places first", () => {
  const reads = firstReads(at(""));
  assert.deepEqual(reads.slice(0, 2), [
    "/api/ledger?algo=v1&category=top&window=365&limit=50", "/api/ledger/pins?algo=v1&category=top&window=365",
  ]);
  assert.ok([FACETS, HOODS, "/api/cities", "/api/me", "/api/ask/status"].every((p) => reads.includes(p)));
  assert.equal(new Set(reads).size, reads.length);
});

test("another city's reads all name it, and what belongs to no city does not", () => {
  const reads = firstReads(at("?subreddit=chicagofood&sort=loved"));
  assert.deepEqual(reads.filter((p) => !p.includes("subreddit=chicagofood")), ["/api/cities", "/api/me", "/api/ask/status"]);
  assert.ok(reads[0].startsWith("/api/boards?board=top&"));
});

test("a search, a restaurant and the profile ask for their own", () => {
  const search = firstReads(at("?q=date+night"));
  assert.ok(search.includes("/api/search/query?q=date%20night&mode=fast"));
  assert.ok(!search.some((p) => p.startsWith("/api/ledger?")));
  assert.ok(firstReads(at("?r=katz%27s")).some((p) => p.startsWith("/api/restaurants/katz's?")));
  assert.deepEqual(firstReads(at("?profile=account")), ["/api/cities", "/api/me", "/api/ask/status"]);
});

test("the places are asked for with the list's own filters, whole", () => {
  const route = at("?sort=talked&cuisine=thai&price=%24%24&open=1&good=date");
  assert.equal(rankingPath(route, 50), "/api/ledger?algo=v1&category=top&window=365&limit=50&offset=50&cuisine=thai&price=%24%24&open_now=true&good=date");
  assert.equal(rankingPinsPath(route), "/api/ledger/pins?algo=v1&category=top&window=365&cuisine=thai&price=%24%24&open_now=true&good=date");
});
