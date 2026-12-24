// Waiting out a short "too many requests", without a browser. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { PATIENCE, patiently, pause, waitFor } from "../src/lib/patience.ts";

const refusal = (seconds: string) => new Response("{}", { status: 429, headers: { "Retry-After": seconds } });

/** Answers in turn, and what was waited between them. */
function server(...answers: Response[]) {
  const waits: number[] = [];
  let asked = 0;
  const go = () => patiently(async () => answers[asked++], null, async (ms) => { waits.push(ms); });
  return { go, waits, asked: () => asked };
}

test("a short refusal is waited out and asked once more", async () => {
  const s = server(refusal("1"), new Response("[]", { status: 200 }));
  assert.equal((await s.go()).status, 200);
  assert.deepEqual([s.asked(), s.waits], [2, [1000]]);
});

test("a second refusal is passed on, not waited out again", async () => {
  const s = server(refusal("1"), refusal("1"));
  assert.equal((await s.go()).status, 429);
  assert.equal(s.asked(), 2);
});

test("a long refusal is the reader's to know about, at once", async () => {
  const s = server(refusal(String(PATIENCE + 1)));
  assert.equal((await s.go()).status, 429);
  assert.deepEqual([s.asked(), s.waits], [1, []]);
});

test("only a 429 that says how long is waited out", () => {
  assert.equal(waitFor(429, "2"), 2);
  assert.equal(waitFor(429, null), null);
  assert.equal(waitFor(429, "Wed, 21 Oct 2026 07:28:00 GMT"), null);
  assert.equal(waitFor(503, "1"), null);
  assert.equal(waitFor(200, "1"), null);
});

test("leaving the page ends the wait as an aborted request", async () => {
  const ctl = new AbortController();
  const waiting = pause(60_000, ctl.signal);
  ctl.abort();
  await assert.rejects(waiting, { name: "AbortError" });
  await assert.rejects(pause(60_000, ctl.signal), { name: "AbortError" });
});
