// Run: npm test (node --test, no extra dependencies).
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  DELETION_REASONS,
  deleteErrorMessage,
  deleteInit,
  deleteRequest,
  deletionReasonText,
  popoverPosition,
  proposalDeletePath,
  queueDeletePath,
  sourceDeletePath,
  strategyDeletePath,
} from "./delete-model.ts";

const messages = {
  failed: "Kunde inte ta bort (HTTP {status}).",
  network: "Kunde inte nå API:t.",
  reasons: { running: "Körs eller väntar i kön.", is_challenger: "Är en Challenger." },
};

function fakeFetch(status: number, body: unknown, seen: { url?: string; init?: RequestInit } = {}): typeof fetch {
  return (async (url: string, init: RequestInit) => {
    seen.url = url;
    seen.init = init;
    return new Response(body === undefined ? "not json" : JSON.stringify(body), { status });
  }) as unknown as typeof fetch;
}

test("paths follow the contract and encode ids", () => {
  assert.equal(sourceDeletePath("a1"), "/v1/research/sources/a1/delete");
  assert.equal(queueDeletePath("q/1"), "/v1/research/queue/q%2F1/delete");
  assert.equal(strategyDeletePath("s1"), "/v1/research/strategies/s1/delete");
  assert.equal(proposalDeletePath("p1"), "/v1/strategy-lab/proposals/p1/delete");
});

test("deleteInit is an authenticated JSON POST", () => {
  const init = deleteInit("tok");
  assert.equal(init.method, "POST");
  assert.deepEqual(init.headers, { Authorization: "Bearer tok", "Content-Type": "application/json" });
});

test("reason text translates known codes only", () => {
  assert.equal(deletionReasonText("running", messages.reasons), "Körs eller väntar i kön.");
  assert.equal(deletionReasonText("unknown_code", messages.reasons), null);
  assert.equal(deletionReasonText(null, messages.reasons), null);
});

test("contract lists the seven reason codes", () => {
  assert.equal(DELETION_REASONS.length, 7);
});

test("409 maps to the translated reason, then the message, then generic", () => {
  assert.equal(
    deleteErrorMessage(409, { detail: { reason: "is_challenger", message: "x" } }, messages),
    "Är en Challenger.",
  );
  assert.equal(deleteErrorMessage(409, { detail: { reason: "new_code", message: "Backend says no" } }, messages), "Backend says no");
  assert.equal(deleteErrorMessage(409, { detail: "plain string" }, messages), "Kunde inte ta bort (HTTP 409).");
  assert.equal(deleteErrorMessage(409, null, messages), "Kunde inte ta bort (HTTP 409).");
});

test("other non-2xx statuses give the generic text", () => {
  assert.equal(deleteErrorMessage(404, { detail: { reason: "running" } }, messages), "Kunde inte ta bort (HTTP 404).");
  assert.equal(deleteErrorMessage(500, null, messages), "Kunde inte ta bort (HTTP 500).");
});

test("deleteRequest posts and resolves the body on 200", async () => {
  const seen: { url?: string; init?: RequestInit } = {};
  const body = { deleted: true, resource_type: "research_source", resource_id: "a1" };
  const res = await deleteRequest("https://api/v1/research/sources/a1/delete", "tok", messages, fakeFetch(200, body, seen));
  assert.deepEqual(res, body);
  assert.equal(seen.url, "https://api/v1/research/sources/a1/delete");
  assert.equal(seen.init?.method, "POST");
});

test("deleteRequest throws the translated 409 reason", async () => {
  await assert.rejects(
    deleteRequest("u", "tok", messages, fakeFetch(409, { detail: { reason: "running", message: "running" } })),
    { message: "Körs eller väntar i kön." },
  );
});

test("deleteRequest throws generic text for a non-JSON error and a network failure", async () => {
  await assert.rejects(deleteRequest("u", "tok", messages, fakeFetch(502, undefined)), {
    message: "Kunde inte ta bort (HTTP 502).",
  });
  const broken = (async () => {
    throw new TypeError("Failed to fetch");
  }) as unknown as typeof fetch;
  await assert.rejects(deleteRequest("u", "tok", messages, broken), { message: "Kunde inte nå API:t." });
});

test("popover sits below the trigger, left-aligned when it fits", () => {
  const pos = popoverPosition({ top: 100, bottom: 120, left: 50, right: 70 }, { width: 240, height: 90 }, { width: 1200, height: 800 });
  assert.deepEqual(pos, { top: 124, left: 50 });
});

test("popover aligns right near the right edge and stays in the viewport", () => {
  const nearRight = popoverPosition({ top: 100, bottom: 120, left: 340, right: 360 }, { width: 240, height: 90 }, { width: 375, height: 700 });
  assert.equal(nearRight.left, 120); // right edge at the trigger's right edge
  const atEdge = popoverPosition({ top: 100, bottom: 120, left: 352, right: 372 }, { width: 240, height: 90 }, { width: 375, height: 700 });
  assert.equal(atEdge.left, 127); // never past the right gutter
  const narrow = popoverPosition({ top: 100, bottom: 120, left: 20, right: 40 }, { width: 240, height: 90 }, { width: 200, height: 700 });
  assert.equal(narrow.left, 8); // clamped to the gutter
});

test("popover opens upwards when there is no room below", () => {
  const pos = popoverPosition({ top: 700, bottom: 720, left: 50, right: 70 }, { width: 240, height: 90 }, { width: 1200, height: 760 });
  assert.equal(pos.top, 606);
});
