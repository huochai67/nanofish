import assert from "node:assert/strict";
import test from "node:test";
import { RenderQueue } from "./render-queue.ts";

test("an expired waiter immediately frees capacity and never starts", async () => {
  const queue = new RenderQueue(1, 1);
  const signal = new AbortController().signal;
  const blocker = Promise.withResolvers();
  const running = queue.run(signal, () => blocker.promise);
  const waiter = new AbortController();
  const started = [];
  const pending = queue.run(waiter.signal, async () => started.push("expired"));
  assert.equal(queue.run(signal, async () => started.push("overflow")), null);

  waiter.abort();
  const accepted = queue.run(signal, async () => started.push("replacement"));
  await assert.rejects(pending, { name: "AbortError" });
  assert.deepEqual(started, []);
  blocker.resolve();
  await Promise.all([running, accepted]);
  assert.deepEqual(started, ["replacement"]);
});

test("a cancelled render still occupies its slot until cleanup, even with no waiting room", async () => {
  const queue = new RenderQueue(1, 0);
  const controller = new AbortController();
  const cleanup = Promise.withResolvers();
  const rendering = queue.run(controller.signal, () => cleanup.promise);
  controller.abort();
  await assert.rejects(rendering, { name: "AbortError" });

  const signal = new AbortController().signal;
  assert.equal(queue.run(signal, async () => "too early"), null);
  cleanup.resolve();
  await cleanup.promise;
  assert.equal(await queue.run(signal, async () => "next render"), "next render");
});
