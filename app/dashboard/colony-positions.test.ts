import { test } from "node:test";
import assert from "node:assert/strict";

import { openSymbolsByAgent } from "./colony-positions.ts";

test("openSymbolsByAgent groups the open symbols per agent, once and sorted", () => {
  const map = openSymbolsByAgent([
    { agent_id: "rut", symbol: "ETH/USD" },
    { agent_id: "ellen", symbol: "ETH/USD" },
    { agent_id: "ellen", symbol: "BTC/USD" },
    { agent_id: "ellen", symbol: "BTC/USD" },
  ]);
  assert.deepEqual(map.get("ellen"), ["BTC/USD", "ETH/USD"]);
  assert.deepEqual(map.get("rut"), ["ETH/USD"]);
  assert.equal(map.get("selma"), undefined);
});
