import assert from "node:assert/strict";
import { test } from "node:test";
import { mapIsDrawn, whenDrawn } from "../src/lib/drawn.ts";

test("without a map the wait ends, and with one it ends when it is drawn", async () => {
  const before = performance.now();
  await whenDrawn(30);
  assert.ok(performance.now() - before >= 25);
  let done = false;
  const wait = whenDrawn(60_000).then(() => void (done = true));
  await new Promise((r) => setTimeout(r, 5));
  assert.equal(done, false);
  mapIsDrawn();
  await wait;
  assert.equal(done, true);
  await whenDrawn(60_000);
});
