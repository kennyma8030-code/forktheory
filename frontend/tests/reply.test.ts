import assert from "node:assert/strict";
import { test } from "node:test";
import type { ReplyTo } from "../src/api/types.ts";
import { plain } from "../src/lib/format.ts";
import { replying } from "../src/lib/reply.ts";

const to = (r: Partial<ReplyTo>): ReplyTo => ({ kind: "comment", gone: false, ...r });

test("a comment says whether it answers the post or somebody", () => {
  assert.equal(replying(to({ kind: "post", author: "Priya" })), "Replying to original post");
  assert.equal(replying(to({ author: "Marcus" })), "Replying to Marcus");
});

test("what was deleted is said to be, and a deleted account's comment is not", () => {
  assert.equal(replying(to({ gone: true })), "Replying to deleted comment");
  assert.equal(replying(to({ kind: "post", gone: true })), "Replying to deleted post");
  assert.equal(replying(to({ author: "[deleted]" })), "Replying to deleted account");
  assert.equal(replying(to({ author: "[deleted]" }), ""), "Deleted account");
});

test("a link reads as its words, and a kept mark as the mark", () => {
  assert.equal(plain("Try [this one](https://example.com/a)\n\n\\#1 for me "), "Try this one\n#1 for me");
});
