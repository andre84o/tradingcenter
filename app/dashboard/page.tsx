import { redirect } from "next/navigation";

import { createClient } from "@/lib/supabase/server";
import { ResearchSection } from "./research-section";
import { TradingChartSection } from "./trading-chart-section";
import { ChallengerHistorySection } from "./challenger-history-section";
import { LearningAnalysisSection } from "./learning-analysis-section";
import { ResearchLearningSection } from "./research-learning-section";
import { CapabilityCenterSection } from "./capability-center-section";
import { type PaperMonitoring } from "./paper-monitoring-section";
import { SystemSidebar } from "./system-sidebar";
import type { RuntimeStatus } from "./runtime-status";
import { BacktestSection } from "./backtest-section";
import { OverviewContent, HeaderLeft, HeaderRight } from "./overview-content";
import { SageDashboardShell } from "./sage-dashboard-shell";
import { SageDashboard } from "./sage-dashboard";
import {
  type MarketIntelligenceSnapshot,
} from "./market-intelligence-card";

const modules = [
  {
    name: "Market Data",
    description: "Kraken prices, order book and multi-timeframe candles",
    status: "Ready",
    code: "MD",
  },
  {
    name: "AI Intelligence",
    description: "DeepSeek Quant with separate Claude Macro and Critic agents",
    status: "Ready",
    code: "AI",
  },
  {
    name: "Quant Engine",
    description: "1m, 5m, 15m and 60m deterministic indicators",
    status: "Ready",
    code: "QE",
  },
  {
    name: "Paper Trading",
    description: "Autonomous colony with simulated capital",
    status: "Ready",
    code: "PT",
  },
  {
    name: "Risk Guard",
    description: "Sizing, stops, drawdown and lifecycle protection",
    status: "Ready",
    code: "RG",
  },
  {
    name: "Research Learning",
    description: "Video-to-hypothesis learning with deterministic validation",
    status: "Building",
    code: "RL",
  },
  {
    name: "Live Execution",
    description: "Real-capital order execution",
    status: "Locked",
    code: "LE",
  },
] as const;

type ModuleStatus = (typeof modules)[number]["status"];

const statusStyles: Record<ModuleStatus, string> = {
  Ready: "border-emerald-300/20 bg-emerald-400/10 text-emerald-200",
  Building: "border-cyan-300/20 bg-cyan-400/10 text-cyan-100",
  Locked: "border-violet-300/20 bg-violet-400/10 text-violet-200",
};

type Overview = {
  summary: {
    active_agents: number;
    dead_agents: number;
    total_agents_created: number;
    generations: number;
    total_net_equity_usd: string;
    total_ai_cost_usd: string;
    open_positions: number;
    reproductions: number;
  };
  agents: Array<{
    id: string;
    agent_number: number;
    parent_id: string | null;
    generation: number;
    lineage: string;
    provider?: string | null;
    model?: string | null;
    net_equity_usd: string;
    peak_net_equity_usd?: string;
    birth_capital_usd: string;
    status: string;
    trading_style: string;
    reproduction_count: number;
    cumulative_ai_cost_usd: string;
    born_at: string;
    lifecycle_state?: string | null;
    lifecycle_policy_version?: string | null;
    risk_policy_version?: string | null;
    current_drawdown_pct?: string | null;
    risk_multiplier?: string | null;
    completed_episodes?: number;
    reliable_lifecycle_episodes?: number;
    expectancy_r?: string | null;
    expectancy_r_10?: string | null;
    expectancy_r_20?: string | null;
    expectancy_r_40?: string | null;
    probation_started_at?: string | null;
    probation_evidence_status?: string | null;
    retired_at?: string | null;
    death_reason?: string | null;
    reactivated_at?: string | null;
    reactivation_completed_episodes?: number | null;
    execution_halted?: boolean;
    execution_halt_reason?: string | null;
    stalled?: boolean;
    latest_lifecycle_reason?: string | null;
    last_trade_at?: string | null;
    last_trade_side?: string | null;
    lifecycle_history?: Array<{
      id: string;
      created_at: string;
      from_state: string | null;
      to_state: string;
      reason: string;
      metrics_snapshot?: Record<string, unknown> | null;
    }>;
  }>;
  recent_decisions: Array<{
    id: string;
    agent_name: string;
    provider?: string | null;
    model?: string | null;
    symbol: string;
    action: string;
    confidence: string | null;
    strategy_score: string | null;
    created_at: string;
  }>;
  positions?: Array<{
    agent_id: string;
    symbol: string;
    quantity: string;
    average_entry_price_usd: string;
    stop_loss_price_usd: string | null;
    take_profit_price_usd: string | null;
    opened_at: string;
    max_exit_at: string | null;
    updated_at: string;
  }>;
  recent_trades?: Array<{
    id: string;
    agent_id: string;
    agent_name: string;
    symbol: string;
    side: string;
    quantity: string;
    average_price: string;
    realized_pnl_usd: string;
    exchange_fee_usd: string;
    slippage_cost_usd: string;
    created_at: string;
  }>;
  latest_intelligence: {
    id: string;
    status: string;
    total_ai_cost_usd: string;
    completed_at: string | null;
  } | null;
  latest_quant: Array<{
    symbol: string;
    interval_minutes: number;
    close_price: string;
    rsi_14: string;
    score: string;
    bias: string;
    calculated_at: string;
  }>;
  recent_backtests: Array<{
    id: string;
    lineage: string;
    symbol: string;
    interval_minutes: number;
    return_pct: string;
    max_drawdown_pct: string;
    trade_count: number;
    created_at: string;
  }>;
  monitoring?: PaperMonitoring;
  evolution_policy?: {
    death_threshold_pct: number;
    clone_threshold_pct: number;
    mutation_rate_pct: number;
    day_max_hold_minutes: number;
    swing_max_hold_minutes: number;
  };
};

type RunningResearchExperiment = {
  id: string;
  experiment_type: "walk_forward" | "historical_backtest" | "strategy_experiment";
  status: "running" | "completed" | "failed" | "interrupted";
  symbol: string;
  lineage: string;
};

type ResearchStatus = {
  available: boolean;
  experiment: RunningResearchExperiment | null;
};

export default async function DashboardPage() {
  const supabase = await createClient();
  const { data: claimsData } = await supabase.auth.getClaims();

  if (!claimsData?.claims?.sub) {
    redirect("/");
  }

  const {
    data: { session },
  } = await supabase.auth.getSession();

  let overview: Overview | null = null;
  let runtime: RuntimeStatus | null = null;
  let marketIntelligence: MarketIntelligenceSnapshot | null = null;
  let researchStatus: ResearchStatus = {
    available: false,
    experiment: null,
  };
  const apiUrl = process.env.TRADING_API_URL?.replace(/\/$/, "");

  if (apiUrl && session?.access_token) {
    const request = (path: string) =>
      fetch(`${apiUrl}${path}`, {
        headers: {
          Authorization: `Bearer ${session.access_token}`,
        },
        cache: "no-store",
      }).catch(() => null);

    const [
      overviewResponse,
      runtimeResponse,
      researchResponse,
      marketIntelligenceResponse,
    ] = await Promise.all([
      request("/v1/dashboard/overview"),
      request("/v1/runtime"),
      request("/v1/research/experiments?status=running&limit=1"),
      request("/v1/market-intelligence/latest"),
    ]);

    if (overviewResponse?.ok) {
      try {
        overview = (await overviewResponse.json()) as Overview;
      } catch {
        overview = null;
      }
    }

    if (runtimeResponse?.ok) {
      try {
        runtime = (await runtimeResponse.json()) as RuntimeStatus;
      } catch {
        runtime = null;
      }
    }

    if (researchResponse?.ok) {
      try {
        const payload = (await researchResponse.json()) as {
          experiments?: RunningResearchExperiment[];
        };
        researchStatus = {
          available: true,
          experiment: payload.experiments?.[0] ?? null,
        };
      } catch {
        researchStatus = {
          available: false,
          experiment: null,
        };
      }
    }

    if (marketIntelligenceResponse?.ok) {
      try {
        marketIntelligence =
          (await marketIntelligenceResponse.json()) as MarketIntelligenceSnapshot;
      } catch {
        marketIntelligence = null;
      }
    }
  }

  const summary = overview?.summary ?? {
    active_agents: 0,
    dead_agents: 0,
    total_agents_created: 0,
    generations: 0,
    total_net_equity_usd: "0",
    total_ai_cost_usd: "0",
    open_positions: 0,
    reproductions: 0,
  };

  const shadowRows = (overview?.monitoring?.shadow_summary ?? []).filter(
    (row) => [15, 60, 1440].includes(row.horizon_minutes),
  );

  const apiUrlResolved = apiUrl ?? "";

  return (
    <main className="sage-dashboard relative min-h-screen">
      <div className="dashboard-outer relative z-10 w-full">
        <SageDashboardShell>
          <SageDashboard
            summary={summary}
            monitoring={overview?.monitoring}
            positions={overview?.positions ?? []}
            recentTrades={overview?.recent_trades ?? []}
            quantRows={overview?.latest_quant ?? []}
            decisions={overview?.recent_decisions ?? []}
            shadowRows={shadowRows}
            marketIntelligence={marketIntelligence}
            headerLeft={<HeaderLeft />}
            headerRight={<HeaderRight />}
            systemSidebar={
              <SystemSidebar
                key="system-sidebar"
                monitoring={overview?.monitoring}
                runtime={runtime}
                researchStatus={researchStatus}
                intelligenceStatus={overview?.latest_intelligence?.status}
                generations={summary.generations}
                modules={modules}
              />
            }
            overviewSlot={
              <OverviewContent
                summary={summary}
                agents={overview?.agents ?? []}
                evolutionPolicy={overview?.evolution_policy}
                monitoring={overview?.monitoring}
                positions={overview?.positions ?? []}
                recentTrades={overview?.recent_trades ?? []}
                hasOverview={!!overview}
              />
            }
            backtestSlot={
              (overview?.recent_backtests?.length ?? 0) > 0 ? (
                <BacktestSection runs={overview!.recent_backtests} />
              ) : undefined
            }
            chartSlot={<TradingChartSection apiUrl={apiUrlResolved} />}
            researchSlot={<ResearchSection apiUrl={apiUrlResolved} />}
            learningSlot={
              <div className="space-y-6">
                <LearningAnalysisSection apiUrl={apiUrlResolved} />
                <ResearchLearningSection apiUrl={apiUrlResolved} />
                <CapabilityCenterSection apiUrl={apiUrlResolved} />
              </div>
            }
            challengerSlot={<ChallengerHistorySection apiUrl={apiUrlResolved} />}
          />
        </SageDashboardShell>
      </div>
    </main>
  );
}
