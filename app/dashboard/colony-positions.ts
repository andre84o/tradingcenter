// Open PAPER positions per agent for the colony cards (overview positions).

/** Open position symbols per agent id, sorted, from the overview's positions. */
export function openSymbolsByAgent(positions: readonly { agent_id: string; symbol: string }[]): Map<string, string[]> {
  const out = new Map<string, string[]>();
  for (const p of positions) {
    const list = out.get(String(p.agent_id)) ?? [];
    if (!list.includes(p.symbol)) list.push(p.symbol);
    out.set(String(p.agent_id), list.sort());
  }
  return out;
}
