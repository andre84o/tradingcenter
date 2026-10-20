// Human agent names are presentation only. `lineage` stays the technical
// identity (SEED_AGENT_GENOMES, Knowledge Bank) and is shown beside the name.
export type AgentIdentity = {
  lineage: string;
  generation?: number | null;
  agent_number?: number | null;
  full_name?: string | null;
};

/** Headline: the human full name, falling back to lineage while unnamed. */
export function agentDisplayName(agent: AgentIdentity): string {
  return agent.full_name?.trim() || agent.lineage;
}

/** Sub-line: "balanced-day · G2" (lineage omitted when it is the headline). */
export function agentLineageLabel(agent: AgentIdentity): string {
  const generation = `G${agent.generation ?? 0}`;
  return agent.full_name?.trim() ? `${agent.lineage} · ${generation}` : generation;
}

/** One-line label for lists and tooltips: "Astrid Svensson · balanced-day · G2". */
export function agentFullLabel(agent: AgentIdentity): string {
  const name = agentDisplayName(agent);
  const sub = agentLineageLabel(agent);
  return `${name} · ${sub}`;
}
