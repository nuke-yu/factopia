// 后端接口与数据类型。前端只读取后端导出的结果，不做研究计算（Spec UI-07）。

import { tf, IS_ZH } from "./i18n";

export type Market = "hk" | "uk" | "fr";
export const MARKETS: Market[] = ["hk", "uk", "fr"];

export type Metrics = {
  ic: number | null;
  rank_ic: number | null;
  annual_return_with_cost: number | null;
  annual_return_without_cost: number | null;
  max_drawdown_abs?: number | null;   // 文本信号研究：绝对回撤（扣成本）
  max_drawdown_with_cost: number | null;
  information_ratio_with_cost: number | null;
};

export type Factor = { name: string; description: string; formulation: string; variables: Record<string, string> | null; code: string | null };

export type Round = {
  loop: number;
  status: "done" | "running";
  hypothesis: string | null;
  reason: string | null;
  factors: Factor[];
  coding_attempts: number;
  metrics: Metrics | null;
  sota_before: Metrics | null;
  decision: boolean | null;
  feedback: { observations: string; evaluation: string; new_hypothesis: string; reason: string } | null;
  cost_usd: number;
  prompt_tokens: number;
  completion_tokens: number;
  steps: Record<string, number>;
  started_at: string | null;
  ended_at: string | null;
};

export type Run = {
  run_id: string;
  market: Market;
  horizon: number;
  context?: string | null;
  context_leak: boolean | null;
  settings: Record<string, string>;
  baseline: { metrics: Metrics | null; workspace: string } | null;
  rounds: number;
  adopted: number;
  cost_usd: number;
  started_at: string | null;
  ended_at: string | null;
  status: "done" | "incomplete";
  research?: { id: string; version: number; market: Market; horizon: number; job_id?: string } | null;
  research_title_zh?: string | null;
  hypothesis_zh?: string | null;
  idea_title?: string | null;
};

export type PeriodKey = "train" | "valid" | "test";
export type Cube = {
  horizon: number;
  threshold: number;
  periods: Record<PeriodKey, { label: string; note: string }>;
  groups: string[];
  factors: {
    name: string;
    group: string;
    desc: string;
    periods: Record<PeriodKey, { t: Record<Market, number | null>; ric: Record<Market, number | null>; label: string }>;
  }[];
};

export type Surface = {
  horizon: number;
  test_boundary: string;
  markets: Partial<Record<Market, { months: string[]; factors: string[]; monthly: (number | null)[][]; rolling6: (number | null)[][] }>>;
};

export type MarketInfo = {
  name: string; city: string; index: string; currency: string; lat: number; lon: number;
  stocks: number; excluded: string[]; first: string; last: string; sessions: number; mining_cutoff: string; fx_to_hkd?: number;
};
export type Overview = { markets: Record<Market, MarketInfo>; fx_date: string };

export type Columns = Record<string, (number | string | null)[]>;
/** 按模型打分把股票从低（第 1 组）到高（第 5 组）分组后的未来收益。 */
export type Quantiles = {
  horizon: number; groups: number; days: number;
  mean: (number | null)[]; universe_mean: number | null; size: number[]; empty_days: number[];
  spread_mean: number | null; spread_positive_share: number | null; tie_share: number | null;
  dates: string[]; nav: (number | null)[][]; nav_universe: (number | null)[];
};
export type PeriodReturn = { days: number; excess: number; bench: number };
export type Monthly = { months: (PeriodReturn & { year: number; month: number })[]; years: (PeriodReturn & { year: number })[] };
export type Positions = { dates: string[]; instruments: string[]; weights: number[][] };

export type ResearchSpec = {
  id: string; market: Market; horizon: number; direction: string; hypothesis: string; constraints?: string[];
};

export type ProjectRun = {
  run_id: string; market: Market; rounds: number; adopted: number; cost_usd: number; started_at: string | null;
  state: "已完成" | "运行中" | "已中止"; context_leak: boolean | null; linked: "记录" | "推断"; version: number | null;
  job_id: string | null; job_state: JobState | null; job_error: string | null;
  baseline_return: number | null; best_return: number | null;
};
export type ProjectStatus = "示例" | "已锁定" | "排队中" | "运行中" | "已完成" | "已中止";
export type Project = {
  id: string; title: string; markets: Market[]; horizon: number; hypothesis: string; versions: number[]; example: boolean;
  status: ProjectStatus; runs: ProjectRun[]; jobs: Job[];
};
/** 研究项目页的 AI 搜索：按向量相似度匹配项目标题与假设正文；向量不可用时后端退回关键词。 */
export type ProjectSearchHit = { id: string; title: string; hypothesis: string; score: number; snippet: string };
export type ProjectSearch = { query: string; method: "embedding" | "keyword" | "none"; model: string | null;
  error: string | null; results: ProjectSearchHit[] };

// ── 研究规格：授权、起草、版本、运行任务（Spec 第 16 章）──
export type Mandate = {
  id: string; name: string; markets: Market[]; constraints: string[]; free_text: string[];
  terms: { key: string; name: string; value: string; usage: string }[];
};
export type DataNeed = { category: string; name: string; detail: string; usable: boolean; status: Partial<Record<Market, string>> };
export type Rationale = { category: "behavioural" | "risk_premium" | "friction" | "flows" | "other"; note: string };
export type EvidenceAlpha = {
  id: string; market: Market; source: string; period: { start: string; end: string }; test_start: string; significant: number;
  factors: { name: string; group: string; desc: string; t: number; ric: number; label: string }[];
};
/** 研究立项页可选联网检索结果：只采用测试期之前、日期可靠的公开资料。 */
export type ExternalEvidence = { title: string; url: string; published: string | null; snippet: string; source?: string | null };
export type WebSearch = { configured: boolean; provider: string; model?: string | null; query: string; before: string;
  results: ExternalEvidence[]; error: string | null; warning?: string | null; raw_count: number; excluded: number };
export type DraftResult = {
  draft: {
    id: string | null; title_zh: string; hypothesis: string; hypothesis_zh: string; rationale: Rationale;
    directions: string[]; exclusions: string[]; falsification: string; data_needs: DataNeed[];
    mandate_interpretations: { term: string; interpretation_zh: string; constraint_en: string | null }[];
    open_questions: string[]; leak_flags: string[]; system_questions: string[]; constraints: string[];
    signal_source?: SignalSource; region_diff?: RegionDiff; seeds?: SeedsInput;
  };
  evidence: { groups: string[]; alpha158: EvidenceAlpha[]; internal?: InternalEvidence[]; past_runs: { run_id: string; market: Market; loop: number; hypothesis: string; adopted: boolean }[] };
  mandate: Mandate;
  meta: { model: string; prompt_version: string; prompt_tokens: number; completion_tokens: number; seconds: number; at: string; idea_id?: string | null;
    idea_ids?: string[]; combo_id?: string | null; based_on?: string | null; external_evidence?: ExternalEvidence[] };
};
export type DraftInput = {
  hypothesis: string; direction: string; markets: Market[]; horizon: number; mandate: string; groups: string[]; include_past_runs: boolean;
  idea_id?: string | null; idea_ids?: string[]; combo_id?: string | null; based_on?: string | null;
  exclusions?: string[];
  external_evidence?: ExternalEvidence[];
  seeds?: SeedsInput | null;
};

// ── 起点因子：以因子库已有因子做变体 / 组合研究（Spec 第 16.7 节扩展）──
export type SeedMode = "variant" | "combo" | "open";
export type SeedRef = {
  id: string; name: string; source: string; source_zh: string; description: string;
  formulation: string | null; code?: string | null; approved_markets?: Market[];
};
export type SeedCandidate = SeedRef & {
  status: string; group: string | null; markets: Partial<Record<Market, { rank_ic: number; t: number }>>;
  label: string | null; period_note: string | null; provenance: string | null; approved_markets: Market[];
};
export type SeedList = { items: SeedCandidate[]; counts: Record<string, number>; note: string };
export type SeedProposal = {
  kind: "variant" | "combo"; kind_zh: string; title_zh: string; hypothesis_zh: string; hypothesis: string;
  direction: string; change: string; logic_zh: string; falsification: string; risk_zh: string;
  seeds: string[]; cites: string[];
  seed_detail: { id: string; name: string; source_zh: string; description: string; formulation: string | null }[];
};
export type SeedProposeResult = {
  items: SeedProposal[]; dropped: number; mode: SeedMode; brief: string; seeds: string[]; markets: Market[]; horizon: number;
  model: string; prompt_version: string; at: string; prompt_chars: number; usage: { usd?: number };
};
export type SeedsInput = {
  mode: SeedMode; items: SeedRef[]; brief: string; intent?: string;
  proposal?: (Partial<SeedProposal> & { from_ai?: boolean }) | null; at?: string;
};
export type RegionDiff = {
  markets: Market[]; markets_version: string; rule_packs: Partial<Record<Market, string>>; differs: number; note: string;
  rows: { group: string; item: string; values: Partial<Record<Market, string>>; differs: boolean; impact: string; source: string }[];
};
export type SignalSource = "price_volume" | "text";
export type Question = { text: string; source: "AI" | "系统" | "平台"; confirmed: boolean };
export type Spec = {
  id: string; version?: number; title_zh: string; mandate: string; markets: Market[]; horizon: number;
  hypothesis_original: string; direction_original: string; hypothesis: string; hypothesis_zh: string; rationale: Rationale;
  directions: string[]; exclusions: string[]; falsification: string; data_needs: DataNeed[]; constraints: string[];
  evidence: { groups: string[]; include_past_runs: boolean; items: string[] }; questions: Question[];
  run: { loops: number; budget_usd: number }; signal_source?: SignalSource; region_diff?: RegionDiff; seeds?: SeedsInput;
  ai_draft: DraftResult["meta"] & { original: Pick<Spec, "hypothesis" | "rationale" | "directions" | "exclusions" | "falsification"> };
  based_on?: string | null; locked_at?: string; locked_by?: string; precheck_setup?: Precheck; edits?: { field: string; by: string; at: string }[]; past_runs?: string[];
};
export type JobState = "queued" | "running" | "done" | "failed" | "cancelled" | "budget_stopped";
export type Job = {
  kind?: "validate" | "monitor" | "paper" | "text"; target_run?: string; loop?: number; placebo_n?: number;
  job_id: string; batch_id: string; research_id: string; version: number; market: Market; horizon: number; loops: number;
  budget_usd: number; state: JobState; state_zh: string; created_at: string; started_at: string | null; ended_at: string | null;
  run_id: string | null; cost_usd: number; rounds: number; error: string | null;
};
export type JobDetail = Job & { log_tail: string[]; exported: boolean };
export type LiveMetrics = { annualized_return?: number; information_ratio?: number; max_drawdown?: number };
export type LiveState = {
  phase: "prepare" | "loop"; loop: number | null; step: string | null; step_zh: string | null; step_started_at: string | null;
  docker: { name: string; text: string; started_at: string | null } | null;
  counters: { llm: number; exec_ok: number; docker: number };
  activity: { t: string | null; kind: "step" | "docker" | "exec" | "result" | "error"; text: string }[];
  backtests: { loop: number | null; t: string | null; with_cost?: LiveMetrics; without_cost?: LiveMetrics }[];
  fatal: string | null; last_log_at: string | null; updated_at?: string;
};
// ── 研究结论：按锁定的可证伪测试判定（Spec 第 14.5 节、RS-10）──
export type Check = { key: "rank_ic" | "return" | "drawdown"; label: string; value: number | null; ref: number | null; ok: boolean | null };
export type RoundVerdict = { loop: number; checks: Check[]; passed: boolean | null };
export type VerdictRule = { primary: Market; ric_sign: 1 | -1; sign_from_text: boolean; primary_market: boolean };
// ── 可信度检查（factopia/validate，Spec 第 14.7 节）──
export type Significance = { mean: number | null; t: number | null; n: number; low: number | null; high: number | null };
export type ValPeriod = {
  start: string | null; end: string | null; days: number;
  annual_return_with_cost: number | null; annual_return_with_cost_range?: [number, number] | null; annual_return_with_cost_all?: number[];
  annual_return_with_cost_default?: number | null;
  max_drawdown_with_cost: number | null; max_drawdown_with_cost_range?: [number, number] | null;
  information_ratio_with_cost: number | null; annual_return_without_cost: number | null;
  rank_ic: number | null; rank_ic_t: number | null; rank_ic_low: number | null; rank_ic_high: number | null;
  spread_mean?: number | null; spread_positive_share?: number | null; tie_share?: number | null;
};
export type Validation = {
  run_id: string; loop: number; market: Market; horizon: number; status: "placebo" | "done"; seeds: number;
  started_at: string; ended_at?: string; errors: string[];
  periods: { test: { start: string; end: string }; holdout: { start: string; end: string } };
  factors: { name: string; n: number; covered: number; match_share: number; corr: number | null }[];
  ai: { test: ValPeriod; holdout: ValPeriod }; baseline: { test: ValPeriod; holdout: ValPeriod };
  curve: { dates: string[]; ai: number[][]; baseline: number[][] };
  original: { ai: Metrics | null; baseline: Metrics | null } | null;
  placebo?: { n: number; runs: { seed: number; annual_return_with_cost: number | null; max_drawdown_with_cost: number | null; rank_ic: number | null }[];
    share_ge_ai: number | null; share_ge_baseline: number | null; median: number | null };
};
export type CredCheck = { key: "significance" | "ties" | "robust_test" | "holdout" | "reproduce" | "placebo"; label: string; ok: boolean | null; value: any };
export type Credibility = {
  state: "unchecked" | "pending" | "credible" | "doubtful"; label: string; checks: CredCheck[];
  noise: { range: [number, number] | null; median?: number | null; seeds: number | null; reported: number | null; deterministic?: boolean } | null;
};
export type Diagnostics = {
  run_id: string; round: string; market: Market; horizon: number; base_currency: string; backtest_note: string;
  cost: { gross_excess: number | null; net_excess: number | null; cost_drag: number | null; tax_drag: number | null; tax_share: number | null;
    excess_by_cost_multiple: Record<string, number | null>; breakeven_cost_multiple: number | null;
    turnover_daily: number | null; turnover_annual: number | null; holding_days: number | null };
  liquidity: { holdings_adv_weighted: number | null; low_liquidity_weight: number | null; avg_holdings: number | null;
    capacity_local: number | null; capacity_base: number | null; capacity_rule: string };
  fx: { base: string; local: string; same_currency: boolean; fx_contribution: number | null; portfolio_local?: number | null;
    portfolio_base?: number | null; excess_local?: number | null; excess_base?: number | null };
  exposure: { beta: number | null; style: Record<string, number | null>; sector_weights: Record<string, number>;
    max_sector_weight: number | null; sector_hhi: number | null; style_note: string };
  economic: { meaningful: boolean; reasons: string[]; label: string };
  signal: { rank_ic: number | null; rank_ic_t: number | null; neutral_rank_ic: number | null; neutral_rank_ic_t: number | null;
    neutral_retained: number | null; neutral_controls: string[]; ic_by_year: Record<string, number | null>;
    year_sign_consistency: number | null; ic_by_horizon: Record<string, number | null>;
    regime: { high_vol: number | null; low_vol: number | null; up_market: number | null; down_market: number | null };
    redundancy: Record<string, number | null> } | null;
};
export type Transfer = { label: string; statistical?: string; reason: string; threshold: number;
  markets: Record<string, { t_aligned: number | null; effective: boolean; economic: Diagnostics["economic"] | null }> };
export type Explanation = { sentences: { text: string; cites: string[] }[]; dropped: number; transfer_view: string;
  local_adjustments: string[]; facts: { id: string; market: Market; key: string; text: string }[];
  model: string; prompt_version: string; created_at: string; note: string };
export type StudyMarket = {
  market: Market; primary: boolean; state: JobState | "none" | "incomplete" | "hidden"; run_id: string | null; attempts: number; job: Job | null;
  cost_usd?: number; duration_s?: number | null; baseline?: Metrics | null;
  kind?: "rdagent" | "text"; insufficient?: string | null; score_direction?: number;
  price_source?: { dataset: string | null; simulated: boolean; label: string; benchmark: string } | null;
  text_dataset?: { dataset: string; source: string; simulated: boolean; signal_start: string; signal_end: string } | null;
  rounds: { loop: number; decision: boolean | null; rank_ic: number | null; rank_ic_t: number | null; return: number | null; drawdown: number | null; passed: boolean | null; hypothesis: string | null }[];
  focus: {
    loop: number; metrics: Metrics; checks: Check[]; passed: boolean | null; hypothesis: string | null; factors: string[];
    quantile: { spread_mean: number | null; spread_positive_share: number | null; tie_share: number | null; groups: number } | null;
    significance: Significance | null; credibility: Credibility; validation_job: Job | null;
    diagnostics: Diagnostics | null; baseline_diagnostics: Diagnostics | null;
    validation: (Pick<Validation, "status" | "periods" | "seeds" | "started_at" | "ended_at" | "errors" | "ai" | "baseline"> & {
      placebo: { n: number; share_ge_ai: number | null; share_ge_baseline: number | null; median: number | null } | null }) | null;
  } | null;
};
/** 人工终止研究：按研究编号终止，所有版本都不能再启动 Agent；version 只记录终止发生在哪个版本。 */
export type ResearchTermination = {
  research_id: string; version: number | null; at: string; by: string; reason: string;
};
/** 结果页「把新发现存入线索池」后，该研究版本已存在的来源线索。 */
export type SavedIdea = { id: string; title: string; run: string | null };
export type Study = {
  research_id: string; version: number; hypothesis: string; title: string | null;
  rule: { primary: Market; markets: Market[]; ric_sign: 1 | -1; sign_from_text: boolean; text: string };
  overall: { state: "pending" | "rejected" | "passed" | "insufficient"; label: string; reason: string };
  markets: Partial<Record<Market, StudyMarket>>;
  findings: { tone: "bad" | "warn" | "good"; text: string }[];
  transfer: Transfer; explanation: Explanation | null; terminated: ResearchTermination | null;
  saved_ideas: SavedIdea[];
  cross_market: { months: number; pairs: { a: Market; b: Market; corr: number | null }[]; note: string } | null;
};
export type RunnerStatus = { paused: { reason: string; at: string } | null; queued: number; running: number };

// ---------------------------------------------------------------- 研究迭代 Agent（WF-02）
export type AgentState = "queued" | "observing" | "diagnosing" | "planning" | "awaiting_human" | "acting"
  | "waiting_children" | "evaluating" | "done" | "stopped" | "failed";
export type AgentApproval = { decision: "approved" | "rejected"; by: string; at: string; run?: boolean;
  saved_version?: number; draft_sha256?: string; reason?: string };
export type AgentJob = Omit<Job, "kind" | "market" | "state"> & {
  kind?: "agent" | "validate" | "monitor" | "paper" | "text";
  market: string; state: JobState | "waiting_children" | "awaiting_human";
  agent_id?: string; child_jobs?: string[]; agent_state?: string;
  target_run?: string | null; loop?: number | null;
};
export type Agent = {
  agent_id: string; kind: string; state: AgentState; created_at: string; updated_at: string;
  root: { research_id: string; version: number; markets: Market[]; horizon: number };
  policy: Record<string, unknown>; current_round: number; current_version: number; parent_version: number;
  child_version: number | null; round_limit: number; dry_run: boolean; auto_approve: boolean;
  web_search?: boolean; deep_think?: boolean;
  approved: AgentApproval | null; cost_usd: number; costed_jobs: string[];
  usage: { prompt_tokens: number; completion_tokens: number }; child_jobs: string[];
  last_action: unknown; stop_reason: string | null; last_error: string | null; job_state?: string | null;
  research_title_zh?: string | null; hypothesis_zh?: string | null; idea_title?: string | null;
};
export type AgentFact = { id: string; key: string; market: Market | null; period: string; text: string; redacted: boolean };
export type AgentRound = {
  n: number; facts: { facts: AgentFact[]; summary: Record<string, unknown> } | null;
  external?: { query: string; provider?: string | null; model?: string | null; configured?: boolean; before?: string | null;
    results: ExternalEvidence[]; error: string | null; warning?: string | null } | null;
  diagnosis: any | null; plan: any | null; draft_action: any | null;
  next_version_draft: { draft: Record<string, any>; meta: Record<string, any> } | null;
  approval: AgentApproval | null; action: Record<string, any> | null; evaluation: Record<string, any> | null;
};
export type AgentTrace = { at: string; kind: string; role?: string; round?: number; model?: string; usage?: Record<string, unknown>;
  prompt_version?: string; prompt?: string; response?: string; from?: string; to?: string;
  tool?: string; args?: unknown; result?: unknown; count?: number; [key: string]: unknown };
export type AgentDetail = { agent: Agent; rounds: AgentRound[]; children: AgentJob[]; job: AgentJob | null; report: string | null;
  terminated: ResearchTermination | null };
export type ModelRoleKey = "ai_rd" | "pro" | "lite" | "critic";
export type ModelSettingsState = {
  roles: { key: ModelRoleKey; model: string; default: string; price: { in: number; out: number } | null }[];
  options: string[];
  prices: Record<string, { in: number; out: number } | null>;
  updated_at: string | null;
};
export type AgentOverlapPair = { key: string; title?: string | null; kind?: string | null; approved: boolean;
  corr: number | null; ic_corr: number | null; redundant: boolean };
export type AgentOverlapMarket = { ok: boolean; reason?: string;
  current?: { rank_ic?: number | null; ir?: number | null; t?: number | null; factors?: string[] } | null;
  pairs?: AgentOverlapPair[]; max_abs?: number | null; redundant?: boolean; complement?: string | null; note?: string };
export type AgentOverlap = { agent_id: string; research_id: string; version: number;
  markets: Partial<Record<Market, AgentOverlapMarket>> };
export type Preview = { market: Market; test_start: string; dates: Record<string, string>; text: string; chars: number };

type EventBase = { index: number; t: number; loop: number; step: string; has_prompt: boolean };
export type RunEvent = EventBase & (
  | { kind: "step"; name: string; phase: "start" | "end" }
  | { kind: "hypothesis"; text: string; reason: string }
  | { kind: "factors"; factors: { name: string; description: string; formulation?: string | null; variables?: Record<string, string> | null }[] }
  | { kind: "llm"; purpose: string; seconds: number | null; prompt_chars: number; response: string }
  | { kind: "check"; attempt: number; items: { name: string; ok: boolean; message: string }[] }
  | { kind: "coded"; passed: number; total: number }
  | { kind: "backtest"; metrics: Metrics | null }
  | { kind: "decision"; decision: boolean; observations: string; new_hypothesis: string }
  | { kind: "cost"; total_usd: number }
);


// ---------------------------------------------------------------- 情报台：多语言公告与文本信号
export type TextConcept = { concept: string; name?: string; direction: number; negated: boolean; confidence: number; evidence?: string };
export type TextFlag = { code: string; label: string };
export type TextEval = {
  horizon: number; n_days: number; rank_ic_mean: number | null; rank_ic_t: number | null; positive_ratio: number | null;
  tercile_spread_mean: number | null; tercile_spread_t: number | null; avg_coverage: number | null;
  events: { pessimistic: { n: number; mean_excess: number | null }; optimistic: { n: number; mean_excess: number | null };
    rank_corr: number | null; diff_t: number | null };
  ic_monthly: Record<string, number>;
};
export type TextDataset = {
  dataset: string; market: Market; market_zh: string; simulated: boolean; source: string; licence: string;
  processing_delay_min: number; ready: boolean; n_filings: number; n_companies: number; n_changes: number;
  hold_days: number | null; evaluation: TextEval | null;
  truth: { label: string; rule: string; expected: string; effect: number; effect_days: number; companies: number; filings: number } | null;
  sensitivity?: { rows: { delay_min: number; hold_days: number; rank_ic_mean: number | null; rank_ic_t: number | null; event_diff_t: number | null;
    n_days: number; verdict: string; baseline: boolean }[]; stable: boolean; verdicts: string[]; note: string } | null;
};
export type TextCompareRow = {
  dataset: string; market: Market; simulated: boolean; n_filings: number; n_companies: number;
  rank_ic_mean: number | null; rank_ic_t: number | null; tercile_spread_mean: number | null; n_days: number;
  event_pessimistic?: { n: number; mean_excess: number | null }; event_optimistic?: { n: number; mean_excess: number | null };
  event_diff_t?: number | null; verdict: string;
};
export type TextOverview = {
  datasets: TextDataset[]; compare: { horizon: number; markets: TextCompareRow[]; note: string; rule?: string } | null;
  glossary_version: string; review_counts: { pending: number; done: number; pending_real?: number; pending_simulated?: number; must_real?: number };
  concepts: { concept: string; zh: string; en: string; fr: string; terms: Record<string, string[]> }[];
  pipeline?: { screening: "glossary" | "full"; review: { sample_size: number; sample_unscreened: number; sample_seed: number; high_impact_top: number; must_flags: string[] } };
  glossary_additions?: GlossaryAddition[];
};
export type ReviewTier = "must" | "sample" | "impact" | "other";
export type ReviewCounts = { pending: number; done: number; tiers: Record<ReviewTier, { pending: number; done: number }> };
export type AccuracyRow = { group: string; group_zh: string; correct: number; reviewed: number; accuracy: number; ci95: [number, number] | null };
export type ReviewAccuracy = { dataset: string; sample_size: number; pool: number; reviewed: number; rows: AccuracyRow[];
  unscreened: { sample_size: number; reviewed: number; missed: number; miss_rate: number | null; ci95: [number, number] | null };
  screening: string; note: string };
export type GlossaryAddition = { concept: string; lang: string; term: string; by: string; at: string; candidate_id: string; note: string; edited: boolean };
export type GlossaryCandidate = { id: string; dataset: string; concept: string; concept_zh: string; lang: string; term: string; count: number;
  examples: { doc_id: string; i: number; text: string; direction: number }[]; status: "pending" | "approved" | "rejected";
  decided_by?: string; decided_at?: string; note?: string; final_term?: string | null; created_at: string };
export type GlossaryCandidates = { candidates: GlossaryCandidate[]; additions: GlossaryAddition[]; glossary_version: string;
  runs: { at: string; dataset: string; model: string; sampled: number; with_risk: number; candidates: number; added: number; usd: number; stopped: string | null }[] };
export type TextCitation = { i: number; concept: string; name: string; value: number; negated: boolean; evidence: string; review: string; text: string };
export type TextFiling = {
  id: string; instrument: string; company: string; title: string; language: string; subtype: string | null; url: string | null;
  business_date: string; published_at: string; available_at: string; effective_date: string | null; after_close: boolean;
  tone: Record<string, number>; tone_total: number; change: number | null; prev_id: string | null;
  changes: Record<string, number | null>; pending_review: number; model: string; glossary_version: string;
  prompt_version: string; citations: TextCitation[];
};
export type TextParagraph = {
  i: number; text: string; concepts: TextConcept[]; translation: Record<string, string>; translation_confidence: number | null;
  flags: TextFlag[]; review_status: string | null; method: string | null;
};
export type TextDoc = {
  dataset: string; simulated: boolean; meta: TextFiling | null; model: string | null; prompt_version: string | null;
  glossary_version: string | null; labelled_at: string | null; pages_total: number | null; pages_read: number | null;
  paragraphs: TextParagraph[];
};
export type TextHit = {
  dataset: string; simulated: boolean; source: string; licence: string; doc_id: string; paragraph: number; company: string;
  instrument: string; title: string; url: string | null; language: string; language_zh: string; business_date: string;
  published_at: string; available_at: string; effective_date: string | null; original: string;
  translation: Record<string, string>; translation_confidence: number | null; concepts: TextConcept[]; matched: string[];
  review_status: string; model: string; glossary_version: string;
};
export type TextSummary = {
  sentences: { text: string; cites: number[] }[]; dropped: number; model: string | null;
  citations: { n: number; dataset: string; doc_id: string; paragraph: number; company: string; title: string;
    published_at: string; available_at: string; simulated: boolean; url: string | null }[];
};
export type DigFact = {
  id: string; concept: string; name: string; direction: 1 | -1; statement: string; date: string | null;
  evidence: string; cites: number[]; refs: { doc_id: string; paragraph: number; title: string }[];
  review_status: string | null; at: string;
};
export type DigHit = {
  doc_id: string; paragraph: number; company: string; instrument: string; title: string; language: string;
  published_at: string | null; business_date: string | null; original: string; translation: Record<string, string>;
  concepts: { concept: string; name: string; direction: number; confidence: number }[]; matched: string[];
  review_status: string | null; simulated: boolean;
};
export type DigRound = {
  round: number;
  plan?: { action: string; rationale: { text: string; cites: string[] };
    args: { query?: string; annotate_first?: boolean; summarize_first?: boolean; reason?: string };
    model?: string; error?: string } | null;
  rewrite?: { query: string; terms: string[]; concepts: string[]; model: string | null; error?: string } | null;
  search?: { query: string; hits: DigHit[]; total: number; scoped_out: number; error?: string } | null;
  annotate?: { labelled: number; docs: number; model: string; skipped?: boolean; reason?: string; errors?: string[] } | null;
  summarize?: { query: string; sentences: { text: string; cites: number[] }[]; dropped: number; model: string | null; error?: string } | null;
  extract?: { added_facts: string[]; dropped: { reason: string; statement?: string }[]; model?: string;
    skipped?: boolean; reason?: string; error?: string } | null;
  conclusion?: { summary?: string; groups?: { concept: string; name: string; summary: string; cites: string[] }[];
    timeline?: { date: string; statement: string; cites: string[] }[]; signal_note?: string; follow_ups?: string[];
    give_up?: { reason: string; evidence_gaps: string[]; suggestion: string } } | null;
};
export type DigWeb = {
  configured: boolean | null; provider: string | null; model: string | null; warning: string | null;
  queries: { query: string; n: number; error: string | null }[];
  results: { title: string; url: string; snippet: string; published: string | null; source: string | null }[];
  error: string | null; at: string;
};
export type TextDig = {
  dig: {
    dig_id: string; dataset: string; instrument: string; company: string; state: string;
    created_at: string; updated_at: string;
    seed: { dataset: string; company: string; instrument: string; market: Market; simulated: boolean;
      n_filings: number | null; filing: Record<string, unknown> | null };
    round: number; max_rounds: number; facts: DigFact[];
    usage: { prompt_tokens: number; completion_tokens: number }; cost_usd: number;
    web_search: boolean; web: DigWeb | null;
    outcome: "done" | "insufficient" | null;
    conclusion: { summary?: string; groups?: { concept: string; name: string; summary: string; cites: string[] }[];
      timeline?: { date: string; statement: string; cites: string[] }[]; signal_note?: string; web_note?: string;
      follow_ups?: string[];
      give_up?: { reason: string; evidence_gaps: string[]; suggestion: string };
      model: string | null; at?: string; fallback?: boolean } | null;
    stop_reason: string | null; last_error: string | null; job_id?: string;
  };
  rounds: DigRound[];
};
// ---------------------------------------------------------------- 数据台：参考数据与时间点一致性
export type PitDomain = { key: string; name: string; used_in_backtest: boolean; business_date: string; published_at: string;
  available_at: string; status: "ok" | "warn"; note: string };
export type PitStatus = { built_at: string; point_in_time: boolean; label: string; reasons: string[]; domains: PitDomain[];
  membership: Record<string, string> };
export type Security = {
  symbol: string; market: Market; name: string; long_name: string | null; exchange: string; currency: string;
  figi: string | null; composite_figi: string | null; share_class_figi: string | null; security_type: string | null;
  isin: string | null; lei: string | null; legal_name: string | null; lei_method: string | null; jurisdiction: string | null;
  sector: string | null; industry: string | null; hq_country: string | null; reporting_currency: string | null;
  fiscal_year_end_month: number | null; accounting: string; accounting_basis: string; reporting: string;
  issuer_id: string; primary_listing: string | null; primary_listing_basis: string; is_primary: boolean | null;
  snapshot_at: string | null; multi_market: boolean;
};
export type Relation = { issuer_id: string; venue: string; venue_zh: string | null; ticker: string; name: string | null;
  security_type: string | null; relation: string; relation_zh: string; in_universe: boolean; status: string; note: string | null };
export type CorpAction = { symbol: string; market: Market; date: string; type: string; type_zh: string; value: number | null;
  detail: string; source: string };
export type RefSummary = {
  master: { securities: number; issuers: number; with_lei: number; with_figi: number; with_isin: number;
    relations: Record<string, number>; multi_market_issuers: number; primary_unresolved: number; built_at: string } | null;
  actions: { total: number; by_type: Record<string, number>; symbols_with_actions: number;
    adjustment_checks: { symbol: string; date: string; ratio: number; adjusted_return: number; raw_jump: number; ok: boolean }[];
    adjustment_failures: unknown[]; not_covered: string[]; vendor_rows?: number; built_at: string } | null;
  pit: PitStatus | null;
  vendor_imports?: { kind: "membership" | "actions"; vendor: string; market?: string; rows: number; at: string }[];
  vendor_templates?: string;
};
export type DictField = { name: string; zh: string; unit: string; source: string; adjustment: string; available: string; note?: string; group?: string; formula?: string };
export type MarketRule = {
  name: string; exchange: string; timezone: string; currency: string; close_local: string; eod_delay_min: number;
  reporting: string; accounting_default: string; trading_hours?: string; price_limits?: string; settlement?: string;
  short_selling?: string; lot_size?: string; disclosure_language?: string; benchmark?: string; holidays?: string;
};
export type RefDictionary = {
  fields: { version: string; fields: DictField[] };
  markets: { version: string; markets: Record<Market, MarketRule>; accounting_by_jurisdiction?: Record<string, string>;
    cross_listing_venues?: Record<string, string> };
  membership: Record<string, { rows: number; sources: Record<string, number>; point_in_time: boolean }>;
  text_delay_min?: Record<string, number>;
};
export type ReviewDecision = { key: string; action: string; reviewer: string; note: string; at: string; concepts: TextConcept[] | null; translation: Record<string, string> | null };
export type ReviewItem = {
  key: string; dataset: string; doc_id: string; i: number; simulated: boolean; company: string; instrument: string; title: string;
  published_at: string; language: string; language_zh: string; original: string; translation: Record<string, string>;
  translation_confidence: number | null; model: string; glossary_version: string; method: string;
  tier: ReviewTier; tier_zh: string; sample_kind: "screened" | "unscreened" | null;
  concepts: TextConcept[]; model_concepts: TextConcept[]; flags: TextFlag[]; decision: ReviewDecision | null; history: ReviewDecision[];
};
export type ReviewIn = { dataset: string; doc_id: string; i: number; action: string; reviewer: string; note?: string;
  concepts?: { concept: string; direction: number; negated?: boolean }[] | null; translation?: Record<string, string> | null };

// 地区规则包与预检（Spec 第 14.12 节；BR-19、20、21、39）
export type Severity = "block" | "warn" | "info";
export type RuleHit = {
  rule_id: string; title: string; severity: Severity; severity_zh: string; stage: string; stage_zh: string; market: string; market_zh: string;
  reason: string; evidence: Record<string, unknown>; pack: string; pack_version: string; pack_status: string; owner: string;
  source: string; impact: string; approvers: string[];
};
export type Precheck = {
  checked_at: string; stages: string[]; stages_zh: string[]; blocked: boolean; counts: Record<Severity, number>; hits: RuleHit[];
  packs: { pack: string; version: string; status: string; owner: string; file: string }[]; sources_version: string;
  approval_path: { steps: { role: string; reasons: string[] }[]; blocked: boolean; note: string }; disclaimer: string;
};
export type Rule = { id: string; title: string; severity: Severity; stages: string[]; check: Record<string, unknown> & { type: string };
  source: string; approvers: string[]; impact: string };
export type RulePack = { pack: string; market: string; version: string; owner: string; effective_date: string; last_review: string;
  status: string; file: string; rules: Rule[]; costs?: Record<"buy" | "sell", { tax: number; commission: number; note?: string }> };
export type DataSource = { name: string; status: string; licence: string; note?: string; regions?: string[]; cross_border?: boolean };
export type RulePacks = {
  packs: RulePack[]; disclaimer: string; severity_zh: Record<string, string>; stage_zh: Record<string, string>;
  category_zh: Record<string, string>; status_zh: Record<string, string>;
  sources: { version: string; owner: string; last_review: string; sources: Record<string, DataSource>;
    category_sources: Record<string, Partial<Record<Market, string>>>; always: string[] };
};
export type RuleHandling = {
  submission_id: string; status: string; status_zh: string; created_at: string; frozen: string[]; earlier_submissions: number;
  items: Record<string, { role: string; action: string | null; action_zh: string | null; note: string | null; at: string | null; by: string | null }[]>;
};
export type VersionRules = { research_id: string; version: number; setup: Precheck; portfolio: Precheck | null; portfolio_note: string | null;
  handling?: RuleHandling | null;
  focus: Record<string, { run_id: string | null; loop: number | string | null }>; overrides: Record<string, unknown>;
  portfolio_source?: Record<string, string> };

// 授权组合与报告（Spec 第 14.13 节；BR-03、14、32、40）
export type PerfStats = { return_ann: number; return_total: number; vol: number; sharpe: number | null; max_drawdown: number;
  bench_return_ann?: number; excess_ann?: number; tracking_error?: number; info_ratio?: number | null };
export type FeedbackSuggestion = { market: Market; action: string; action_zh: string; reasons: string[]; signal: { run_id: string | null; loop: number | string | null } };
export type FeedbackDecision = { market: Market; action: string; action_zh: string; note: string; by: string; at: string };
export type PortfolioSummary = {
  research_id: string; version: number; mandate: string; mandate_name: string; built_at: string; markets: Market[];
  base_currency: string; report_currency: string;
  benchmark: { weights: Record<string, number>; indices: Record<string, string>; label: string };
  period: { start: string; end: string; days: number; rebalances: number };
  terms: { max_tracking_error: number; max_turnover: number; holdings_per_market: number; max_stock_weight: number; long_only: boolean;
    market_limits: Record<string, number>; benchmark_weights: Record<string, number>; restricted: string[] };
  signals: Record<string, { run_id: string | null; loop: number | string | null; factors?: string[]; rank_ic_t?: number | null; note?: string }>;
  constraints: { name: string; value: string; source: string; status: string }[];
  metrics: { total: PerfStats; avg_turnover: number | null; markets: Record<string, { local: PerfStats; base: PerfStats; avg_weight: number; cost_ann: number }> };
  fx_split: Record<string, { local: number; fx: number; base: number; cross: number; identity_max_error: number }>;
  attribution: { total_excess: number; sum_of_effects: number; linking_error: number; daily_identity_max_error: number; method: string;
    markets: Record<string, { allocation: number; selection: number; fx_interaction: number }>;
    by_effect: { allocation: number; selection: number; fx_interaction: number }; fx_contribution_abs: Record<string, number>;
    local_contribution_abs: Record<string, number> };
  feedback: FeedbackSuggestion[]; backtest_note: string;
};
export type PortfolioResp = { summary: PortfolioSummary | null; feedback: FeedbackDecision[] };
export type PortfolioSeries = { dates: string[]; port: number[]; bench: number[]; weights: Record<string, number[]> };
// 调仓明细（PORT-04 运营视角）：相邻调仓的逐股持仓变化 + 执行参数（仅最近数次有）
export type RebalanceExec = { eligible?: number; scored?: number; alpha?: number; n_signal?: number; te_ex_ante?: number;
  te_ok?: boolean; turnover_target?: number; turnover_scale?: number; market_weight?: number; holdings?: number;
  cost?: number; max_weight?: number };
export type RebalanceChange = { symbol: string; action: "buy" | "sell"; old_w: number | null; new_w: number | null; delta: number };
export type RebalanceMarket = { exec: RebalanceExec | null; changes: RebalanceChange[]; n_buy: number; n_sell: number; n_hold: number };
export type Rebalance = { date: string; prev_date: string | null; markets: Record<string, RebalanceMarket> };
export type RebalancesResp = { rebalances: Rebalance[] };
export type ReportRef = { name: string; url: string; bytes: number; has_portfolio?: boolean };

// 跨地区审批与审计（Spec 第 14.14 节；BR-22、23、29、47）
export type ApprovalStep = { role: string; market?: Market; duty: string; hits: string[]; model_exceptions: string[]; state: string };
export type ApprovalSummary = { id: string; research_id: string; version: number; status: string; status_zh: string; markets: Market[];
  created_at: string; fingerprint: string; current_role: string | null; waiting_hours: number; step: number; steps: number;
  approved_markets: Market[] | null; title: string };
export type ApprovalEvent = { action: string; role: string; by: string; note: string; at: string; prev: string; hash: string; rule?: string;
  markets?: Market[]; thresholds?: Record<string, number>; step?: number };
export type Submission = {
  id: string; research_id: string; version: number; markets: Market[]; status: string; current: number; steps: ApprovalStep[];
  created_at: string; created_by: string; fingerprint: string; approved_markets: Market[] | null; conditions: { role: string; note: string }[];
  rule_decisions: Record<string, { rule: string; action: string; by: string; role: string; note: string; at: string }>;
  materials: { title: string; hypothesis: string; report: { name: string; sha256: string }; code_fingerprint: string;
    data_snapshot: Record<string, string | null>; rule_packs: Record<string, string>;
    results: Record<string, { run_id: string | null; loop: number | string | null; rank_ic: number | null; rank_ic_t: number | null; credibility: string | null;
      return_single?: number | null; return_median?: number | null; return_range?: [number, number] | null; ties?: number | null }>;
    prechecks: { setup: Precheck; portfolio: Precheck }; transfer: { label: string } | null };
  lock: null | { locked_at: string; deployment: Market[]; thresholds: Record<string, number>; applicability: Record<string, string>; by: string;
    labels?: { headline: string; flags: string[]; display: string; markets: Record<string, { label: string; tags: string[]; reasons: string[] }> };
    conditions: { role: string; note: string }[] };
};
export type ApprovalDetail = { submission: Submission; summary: ApprovalSummary; events: ApprovalEvent[];
  chain: { ok: boolean; events?: number; head?: string; broken_at?: number }; materials_current: boolean; materials_note: string | null;
  action_zh: Record<string, string> };
export type ApprovalAct = { role: string; action: string; note?: string; rule?: string; markets?: Market[]; thresholds?: Record<string, number> };

// 信号目录、监控与管理总览（Spec 第 14.15 节；BR-24、30、31、41、42、48）
export type SignalEntry = {
  signal_id: string; research_id: string; version: number; market: Market; market_zh: string; title: string; submission: string;
  state: string; state_zh: string; reason: string | null; production: boolean;
  resubmission?: { submission: string; status: string; status_zh: string; current_role: string | null; created_at: string; note: string } | null;
  labels: { languages: string[]; mandate: string; data_scope: { categories: string[]; universe: string; snapshot: string };
    rule_versions: string[]; last_validated: string | null; next_review: string | null; applicability?: string | null;
    regional?: { headline: string; display: string; tags: string[]; reasons: string[] } | null };
  mandate?: string | null; base_currency?: string | null; simulated?: boolean;
  run: { run_id: string | null; loop: number | string | null; rank_ic: number | null; rank_ic_t: number | null; credibility: string | null };
  thresholds: Record<string, number>; monitor: { computed_at: string; suggestion: string; suggestion_zh: string; alerts: number } | null;
  events: { action: string; role: string; note: string; at: string; hash: string }[]; monitor_job?: Job | null;
  paper?: { active: boolean; mode: string; nav_last: number | null; suggestion: string | null } | null;
  enrollable?: boolean; // 可接入模拟盘：生产中/已暂停 + 真实行情 + 有冻结因子与 score 信号数据
};
// 模拟盘报告（factopia/paper/report.py 写入 runtime/signals/<sid>/paper.json；详情接口返回完整报告）
export type PaperResult = {
  signal_id: string; market: Market; mode: string; active: boolean; computed_at: string;
  start: string | null; end: string | null; days: number; capital: number | null;
  nav: { last: number | null; first: number | null; total_return: number | null; ann_return: number | null;
    ann_vol: number | null; sharpe: number | null; max_drawdown: number | null;
    series: { dates: string[]; nav: number[]; benchmark: number[] } };
  excess: { ann: number | null; benchmark_ann: number | null; note: string };
  rank_ic: { mean: number | null; std: number | null; t: number | null; n: number; rolling_60d_last: number | null;
    monthly: Record<string, number> };
  trades: { fills: number; buy_value: number; sell_value: number; costs: number };
  positions: { count: number; cash: number; value: number; pending: number };
  portfolio?: {
    created: { date: string; symbols: number; buy_value: number } | null;
    rebalances: number;
    holdings: { symbol: string; name?: string; qty: number; avg_cost: number | null; price: number | null; value: number;
      weight: number | null; pnl: number | null; pnl_pct: number | null }[];
    contributions: { symbol: string; name?: string; realized: number | null; unrealized: number | null; cost: number | null;
      contribution: number | null; contribution_pct: number | null }[];
    note: string;
  };
  alerts: { kind: string; level: string; title: string; detail: string }[];
  suggestion: string; suggestion_zh: string; thresholds: Record<string, number>; note: string;
};
export type MonitorPeriod = { start: string; end: string; days: number; rank_ic: number | null; rank_ic_t: number | null;
  rolling_rank_ic_60d_last: number | null; rolling_rank_ic_60d_min: number | null; monthly_rank_ic: Record<string, number | null>;
  hit_rate_months: number | null; hit_rate_top: number | null; excess_gross_ann: number | null; cost_ann: number | null; excess_net_ann: number | null;
  max_drawdown_vs_universe: number | null; implementation_delay_ann: number | null; turnover_monthly: number | null;
  exposure: Record<string, number | null>; crowding: number | null; capacity_local: number | null;
  regime: { high_vol: number | null; low_vol: number | null; up_months: number | null; down_months: number | null } };
export type MonitorResult = { signal_id: string; market: Market; computed_at: string; horizon: number;
  factors: { name: string; sign: number; ref_rank_ic: number | null; coverage_ref: number | null; coverage_live: number | null }[];
  reference: MonitorPeriod; live: MonitorPeriod; decay: { reference: Record<string, number | null>; live: Record<string, number | null> };
  data_drift: { psi: number | null; missing_live: number | null }; alerts: { kind: string; level: string; title: string; detail: string }[];
  suggestion: string; suggestion_zh: string; diagnosis: string[]; thresholds: Record<string, number>;
  rolling: { dates: string[]; values: (number | null)[]; live_start: string }; note: string;
  currency?: { local: string; base: string; mandate: string | null; mandate_name: string | null;
    reference: CurrencyView; live: CurrencyView } | null };
export type CurrencyView = { top_local_ann?: number | null; top_base_ann?: number | null; fx_ann?: number | null;
  universe_local_ann?: number | null; universe_base_ann?: number | null; excess_local_ann?: number | null; excess_base_ann?: number | null;
  fx_rate_start?: number | null; fx_rate_end?: number | null; capacity_base?: number | null };
export type Management = {
  regions: Record<string, { runs: number; runs_done: number; adopted_rounds: number; cost_usd: number; avg_duration_min: number;
    jobs_failed: number; jobs_queued: number; validations: number }>;
  approvals: { total: number; by_status: Record<string, number>; status_zh: Record<string, string>;
    pending: { id: string; role: string; waiting_hours: number; title: string }[]; bottleneck: { role: string; decisions: number; avg_hours: number }[] };
  signal_health: Record<string, { active: number; paused: number; retired: number; alerts: number; pause_suggested: number; not_production: number }>;
  incidents: { signal_id: string; market: Market; suggestion_zh: string; alerts: string[]; detected_at: string; state_zh: string;
    handled: { action: string; role: string; at: string; note: string }[] }[];
  generated_at: string };

// 验收（Spec 第 14.16 节；BR-52、53）
export type Criterion = { no: number; text: string; ok: boolean; evidence: string; link: string };
export type RedTeam = { ran_at: string; passed: number; total: number; results: { id: string; title: string; attack: string; passed: boolean; evidence: string }[] };
export type Acceptance = {
  criteria: Criterion[]; redteam: RedTeam | null;
  targets: {
    computed_at: string;
    cycle: { baseline_hours: number; baseline_stages: Record<string, number>; platform_hours: number | null; reduction: number | null; target: number[];
      baseline_status: string; versions: { research_id: string; version: number; stages: Record<string, number | null>; total_hours: number | null; complete: boolean }[] };
    repeated_work: { manual_repeated_hours: number; platform_repeated_hours: number; reduction: number | null; target: number[]; baseline_status: string; note: string;
      tasks: { task: string; hours_each: number; manual_times: number; platform_human_times: number }[] };
    citation: { shown: number; cited: number; coverage: number | null; model_dropped: number; model_compliance: number | null; target: number; scope: string };
    reproducibility: { rate: number | null; target: number; criteria: string;
      items: { signal: string; ok: boolean; factor_match?: number; rank_ic?: (number | null)[]; return?: (number | null)[];
        deterministic?: boolean; tie_range?: (number | null)[]; tie_range_width?: number | null; reason: string | null }[] };
  };
};

// ---------------------------------------------------------------- 地区视角（第 14.20 节，演示用，不是登录鉴权）
export type AccessRole = { code: string; name: string; markets: Market[]; cross_region: boolean };
export type AccessInfo = { current: AccessRole; roles: AccessRole[]; version: string; status: string; scope: string[];
  denied_recent: { role: string; role_name: string; denied: string; market: string | null; at: string; hash: string }[] };
export function setRegion(role: AccessRole) {
  document.cookie = `factopia_region=${role.code}; path=/; SameSite=Lax`;
  try { localStorage.setItem("factopia-region-markets", JSON.stringify(role.markets)); } catch { /* 浏览器禁用存储时按全部市场显示 */ }
}
/** 当前地区角色可见的市场（页面布局用；数据过滤以后端为准）。 */
export function visibleMarkets(): Market[] {
  try {
    const v = JSON.parse(localStorage.getItem("factopia-region-markets") ?? "null");
    if (Array.isArray(v) && v.length && document.cookie.includes("factopia_region=")) return MARKETS.filter((m) => v.includes(m));
  } catch { /* 忽略 */ }
  return [...MARKETS];
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, init);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const detail = Array.isArray(body.detail) ? body.detail.map((d: { msg: string }) => d.msg).join(IS_ZH ? "；" : "; ") : body.detail;
    throw new Error(detail ?? tf("请求失败：{s} {p}", { s: res.status, p: path }));
  }
  return res.json() as Promise<T>;
}
const get = <T,>(path: string) => request<T>(path);
const post = <T,>(path: string, body: unknown) =>
  request<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const put = <T,>(path: string, body: unknown) =>
  request<T>(path, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

// ---------------------------------------------------------------- 研究线索池（Spec 第 17 章）
export type IdeaChannel = "hypothesis" | "paper" | "experience" | "feedback" | "monitor" | "paper_trading" | "portfolio" | "approval" | "agent";
export type IdeaStatus = "new" | "converted" | "duplicate" | "dismissed";
export type IdeaFactor = { key: string; name: string; description_zh: string; formula: string; logic_zh: string; data_needs: string[];
  availability: { ok: boolean; missing: string[]; needs_zh: string[] }; cites: number[]; quotes: { p: number; text: string }[] };
export type IdeaDocument = { name: string | null; sha256: string | null; bytes: number | null; pages: number | null; paragraphs: number;
  source: string; licence: string; licence_zh: string; licence_note: string; published: string | null; sample_start: string | null;
  sample_end: string | null; ai_filled?: string[] };
export type Idea = {
  id: string; channel: IdeaChannel; channel_zh: string; title: string; body: string; excerpt?: string; language: "zh" | "en" | "fr";
  markets: Market[]; submitted_by: string; role: string | null; source_ref: Record<string, string> | null; created_at: string;
  status: IdeaStatus; links: { research?: string[]; duplicate_of?: string }; fields: Record<string, string>;
  document?: IdeaDocument; leakage?: { overlap: boolean; known: boolean; note: string };
  extraction?: { factors: IdeaFactor[]; dropped_no_cite: number; paragraphs_used: number; paragraphs_total: number; summary_zh: string;
    model: string; prompt_version: string; at: string };
  similar?: { research: { kind: string; kind_zh: string; title: string; ref: string; score: number }[];
    ideas: { id: string; title: string; channel_zh: string; overlap: number }[]; note: string };
  extract_error?: string;
  deduped?: boolean;
  ai_suggested?: { id: string; title: string; body: string; model: string; prompt_version: string; angle: string; why_zh: string; grounds: (string | IdeaGround)[]; edited: boolean;
    selection?: string[]; seed?: string };
  ai_hypothesis?: IdeaAiHypothesis;
};
export type IdeaDetail = Idea & { events: { action: string; by: string; note?: string; at: string; hash: string; target?: string; research?: string }[];
  chain: { ok: boolean; events?: number }; action_zh: Record<string, string>; status_zh: Record<string, string>; paragraph_count: number };
export type IdeaList = { items: Idea[]; counts: { channel: Record<string, number>; status: Record<string, number> }; synced: number;
  channels: Record<IdeaChannel, string>; manual: IdeaChannel[]; status_zh: Record<IdeaStatus, string>; licences: Record<string, string>;
  feedback_roles: string[] };
export type BriefTool = "search_internal" | "search_external" | "evidence" | "draft" | "give_up";
export type BriefFact = { id: string; source: string; kind?: string; kind_zh?: string; title: string; text: string;
  url?: string; published?: string; ref?: string; at?: string };
export type BriefRound = { round: number; plan: { action: BriefTool; rationale: { text: string; cites: string[] };
    args: Record<string, unknown>; model: string; prompt_version: string; at?: string; error?: string } | null;
  action: { action: BriefTool; added_facts: string[]; summary?: Record<string, unknown>; error?: string; at?: string } | null;
  conclusion: { reason: string; evidence_gaps: string[]; suggestion: string; model: string | null; at?: string } | null };
export type IdeaBrief = { brief: { brief_id: string; idea_id: string; state: string; created_at: string; updated_at: string;
    idea: { title: string; body: string; channel: string; channel_zh?: string; markets: Market[]; hypothesis: string; direction: string };
    round: number; max_rounds: number; facts: BriefFact[]; cost_usd: number; usage: { prompt_tokens: number; completion_tokens: number };
    outcome: "draft" | "not_researchable" | null; stop_reason: string | null; last_error: string | null;
    job_id?: string;
    draft?: { inputs: Record<string, unknown>;
      draft: { id?: string; title_zh?: string; hypothesis: string; hypothesis_zh?: string; directions: string[];
        rationale?: { category: string; note: string }; data_needs?: { category: string; name: string }[];
        open_questions?: string[]; system_questions?: string[]; signal_source?: string; markets?: string[] };
      meta?: Record<string, unknown> };
    conclusion: { reason: string; evidence_gaps: string[]; suggestion: string; model: string | null; at?: string } | null };
  rounds: BriefRound[] };
export type IdeaInput = { channel: IdeaChannel; title: string; body: string; markets: Market[]; submitted_by: string; role?: string;
  confirm_no_client_data: boolean; direction?: string; period?: string; feedback_role?: string;
  document?: { name?: string; content_base64?: string; source: string; licence: string; licence_note?: string; published?: string;
    sample_start?: string; sample_end?: string };
  ai_suggestion?: IdeaSuggestion | null;
  source_ref?: { research?: string; run?: string; note?: string } };
export type IdeaUpdateInput = { title: string; body: string; markets: Market[]; submitted_by: string;
  confirm_no_client_data: boolean; direction?: string; period?: string; feedback_role?: string;
  document?: { name?: string; source?: string; licence?: string; licence_note?: string; published?: string;
    sample_start?: string; sample_end?: string } };
export type IdeaSuggestion = { id: string; channel: IdeaChannel; title: string; body: string; direction: string; period: string; feedback_role: string;
  markets: Market[]; why_zh: string; grounds: (string | IdeaGround)[]; angle: string; model: string; prompt_version: string; at: string;
  focus_market?: Market | null; selection?: string[]; candidates?: { angle: string; market: Market; score: number }[]; seed?: string; evidence_n?: number;
  evidence?: { id: string; kind: string; zh: string; en: string; cited: boolean }[];
  dimensions?: { key: string; label: string; rule: string }[];
  table?: { angle: string; market: Market; score: number; by_market: Partial<Record<Market, number>>; detail: Record<string, { points: number; note: string }>;
    counts: { studies: number; rounds: number; adopted: number; exclusions: number; ideas: number }; groups: string[]; keywords: string;
    skipped: boolean; top: boolean; chance: number | null; selected: boolean }[];
  inputs?: { used: { name: string; source: string; count: number; use: string; use_n?: number; items: string[] }[]; not_used: { name: string; why: string }[];
    avoid_n: number; session_avoid_n: number };
  prompt?: string };
export type IdeaGround = { kind: string; text: string };
export type IdeaAiHypothesis = { title: string; hypothesis: string; direction: string; why_zh: string; model: string; prompt_version: string; at: string };
export type IdeaCombo = { id: string; by: string; at: string; idea_ids: string[];
  base: { id: string; version: number; title: string; inherited: string[] } | null;
  sources: { tag: string; id: string; channel_zh: string; title: string; markets: Market[] }[];
  title: string; hypothesis_cited: string; hypothesis: string; direction: string; why_zh: string;
  uses: { tag: string; how_zh: string }[]; unused: string[]; conflicts: string[]; not_testable: string[];
  markets: Market[]; questions: string[]; model: string; prompt_version: string };
export type IdeaPrefill = { idea_id: string; hypothesis: string; direction: string; markets: Market[]; questions: string[]; channel_zh: string; title: string };
/** 线索池 AI 查询：embedding 匹配标题 + 概述；向量不可用时后端退回关键词。 */
export type IdeaSearchHit = { id: string; title: string; snippet: string; score: number };
export type IdeaSearch = { query: string; method: "embedding" | "keyword" | "none"; model: string | null;
  error: string | null; results: IdeaSearchHit[] };

// ---------------------------------------------------------------- 因子库与语义检索（BR-25、35）
export type LibraryItem = {
  id: string; name: string; source: "alpha158" | "approved" | "proprietary"; status: string; group: string | null;
  description: string | null; formulation: string | null; code: string | null; label: string | null; period_note: string | null; provenance: string;
  approved_markets?: Market[]; unapproved_markets?: Market[];
  markets: Partial<Record<Market, { rank_ic: number | null; t: number | null; credibility?: string | null; state?: string | null; approved?: boolean; simulated?: boolean }>>;
};
export type Library = { summary: { total: number; by_source: Record<string, number>; proprietary_dir: string }; items: LibraryItem[] };
export type KnowledgeHit = { kind: "factor" | "research" | "field" | "filing"; kind_zh: string; id: string; title: string; ref: string;
  meta: Record<string, unknown>; score: number; matched: string[]; snippet: string };
export type KnowledgeSearch = { query: string; method: string; corpus: Record<string, number>; results: KnowledgeHit[];
  expansion: { method: string; terms: Partial<Record<"en" | "zh" | "fr", string[]>>; intent: string } };
export type ICStats = { rank_ic: number | null; ir: number | null; t: number | null; days: number };
export type Complement = {
  market: Market; ok: boolean; reason?: string; horizon?: number; verdict?: string; note?: string; best_single?: string;
  price_source?: { simulated: boolean; label: string };
  period?: { start: string; end: string; fit: [string, string]; eval: [string, string] };
  signals?: { key: string; title: string; run_id: string; loop: number; factors: string[]; kind: string; credibility: string | null;
    weight: number; full: ICStats; first: ICStats; second: ICStats }[];
  ic_corr?: Record<string, Record<string, number | null>>; score_corr?: Record<string, number | null>;
  combined?: { optimal: { second: ICStats; full: ICStats }; equal: { second: ICStats; full: ICStats } };
  candidates: { key: string; title: string; kind: string; dataset: string | null; credibility: string | null; excluded?: string | null }[];
};
export type InternalEvidence = { kind: string; kind_zh: string; id: string; title: string; score: number; prompt: string; ref: string };

/** 一键接入演示线（研究 → 审批 → 信号目录 → 模拟盘）的结果：自动补材料、自动审批、按勾选市场接入/重置 */
export type PaperDemoResult = {
  submission: { id: string; status: string; status_zh: string; markets: string[]; thresholds: Record<string, number> };
  signals: { signal_id: string; market: string; market_zh: string; selected: boolean; enrolled: boolean; already?: boolean; reset?: boolean; error: string | null; job: Job | null }[];
  log: string[];
  report: string | null;
};

export const api = {
  access: () => get<AccessInfo>("/access"),
  library: () => get<Library>("/library"),
  complement: (m: Market, keys?: string[]) => get<Complement>(`/complement/${m}${keys && keys.length ? `?keys=${keys.join(",")}` : ""}`),
  knowledge: (q: string, llm = true) => get<KnowledgeSearch>(`/knowledge/search?q=${encodeURIComponent(q)}&llm=${llm}`),
  webSearch: (q: string) => get<WebSearch>(`/web/search?q=${encodeURIComponent(q)}`),
  regions: (markets: Market[], mandate?: string) => get<RegionDiff>(`/research/regions?markets=${markets.join(",")}${mandate ? `&mandate=${mandate}` : ""}`),
  pit: () => get<PitStatus>("/pit"),
  rulePacks: () => get<RulePacks>("/rules/packs"),
  acceptance: () => get<Acceptance>("/acceptance"),
  redteam: () => post<RedTeam>("/acceptance/redteam", {}),
  signals: () => get<{ items: SignalEntry[]; state_zh: Record<string, string> }>("/signals"),
  signal: (sid: string) => get<{ entry: SignalEntry; monitor: MonitorResult | null; job: Job | null; paper: PaperResult | null;
    paper_enrolled: { signal_id: string; mode: string; capital: number; active: boolean; enrolled_at: string; stopped_at: string | null } | null }>(`/signals/${sid}`),
  startMonitor: (sid: string) => post<Job>(`/signals/${sid}/monitor`, {}),
  signalAct: (sid: string, body: { action: string; role: string; note: string }) => post<SignalEntry>(`/signals/${sid}/actions`, body),
  enrollPaper: (sid: string, capital?: number) => post<{ enrolled: { signal_id: string; mode: string; capital: number }; job: Job }>(
    `/signals/${sid}/paper`, capital ? { capital } : {}),
  stopPaper: (sid: string, reason = "") => post<{ signal_id: string; active: boolean }>(`/signals/${sid}/paper/stop`, { reason }),
  advancePaper: (sid: string) => post<Job>(`/signals/${sid}/paper/advance`, {}),
  management: () => get<Management>("/overview/management"),
  approvals: (researchId?: string) => get<{ items: ApprovalSummary[]; roles: string[] }>(`/approvals${researchId ? `?research_id=${researchId}` : ""}`),
  approval: (sid: string) => get<ApprovalDetail>(`/approvals/${sid}`),
  submitApproval: (research_id: string, version: number, note: string) => post<Submission>("/approvals", { research_id, version, note }),
  approvalAct: (sid: string, body: ApprovalAct) => post<ApprovalDetail>(`/approvals/${sid}/actions`, body),
  submissionCheck: (id: string, v: number) => get<{ ready: boolean; missing: string[]; report: string | null; open: ApprovalSummary[] }>(
    `/research/${id}/versions/${v}/submission-check`),
  paperDemo: (id: string, v: number, body?: { capital?: number; markets?: Market[] }) => post<PaperDemoResult>(
    `/research/${id}/versions/${v}/paper-demo`, body ?? {}),
  portfolio: (id: string, v: number) => get<PortfolioResp>(`/research/${id}/versions/${v}/portfolio`),
  buildPortfolio: (id: string, v: number) => post<PortfolioResp>(`/research/${id}/versions/${v}/portfolio`, {}),
  portfolioSeries: (id: string, v: number) => get<PortfolioSeries>(`/research/${id}/versions/${v}/portfolio/series`),
  portfolioRebalances: (id: string, v: number) => get<RebalancesResp>(`/research/${id}/versions/${v}/portfolio/rebalances`),
  portfolioFeedback: (id: string, v: number, body: { market: Market; action: string; note: string }) =>
    post<FeedbackDecision[]>(`/research/${id}/versions/${v}/portfolio/feedback`, body),
  makeReport: (id: string, v: number) => post<ReportRef>(`/research/${id}/versions/${v}/report`, {}),
  reports: (id: string, v: number) => get<ReportRef[]>(`/research/${id}/versions/${v}/reports`),
  precheck: (spec: Partial<Spec>, overrides: Record<string, unknown> = {}) => post<Precheck>("/rules/precheck", { spec, overrides }),
  versionRules: (id: string, version: number, overrides?: Record<string, unknown>) => overrides
    ? post<VersionRules>(`/research/${id}/versions/${version}/rules`, { overrides })
    : get<VersionRules>(`/research/${id}/versions/${version}/rules`),
  refSummary: () => get<RefSummary>("/refdata/summary"),
  securities: (market?: Market) => get<{ securities: Security[]; relations: Relation[] }>(`/refdata/securities${market ? `?market=${market}` : ""}`),
  actions: (symbol?: string, type?: string) => {
    const p = new URLSearchParams({ limit: "800" });
    if (symbol) p.set("symbol", symbol);
    if (type) p.set("type", type);
    return get<{ total: number; counts: Record<string, number>; items: CorpAction[] }>(`/refdata/actions?${p}`);
  },
  dictionary: () => get<RefDictionary>("/refdata/dictionary"),
  textOverview: () => get<TextOverview>("/text/overview"),
  textFilings: (ds: string, instrument?: string) =>
    get<{ dataset: string; simulated: boolean; source: string; licence: string; total: number; items: TextFiling[];
      excluded?: { id: string; instrument: string; company: string; title: string; language: string; published_at: string; n_paragraphs: number; reason: string | { code: string; n?: number; min?: number } }[];
      cleaning?: { table_paragraphs: number; series_filter: { datasets: string[]; min_paragraphs: number; notice_max_paragraphs: number }; table_rows: { enabled: boolean; numeric_share: number } } }>(
      `/text/${ds}/filings${instrument ? `?instrument=${encodeURIComponent(instrument)}` : ""}`),
  textDoc: (ds: string, id: string) => get<TextDoc>(`/text/${ds}/filings/${id}`),
  textSearch: (q: string, datasets: string[] = [], concepts: string[] = []) => {
    const p = new URLSearchParams({ q, limit: "60" });
    datasets.forEach((d) => p.append("dataset", d));
    concepts.forEach((c) => p.append("concept", c));
    return get<{ query: string; concepts: { concept: string; name: string; terms: string[] }[]; results: TextHit[]; truncated: boolean }>(`/text/search?${p}`);
  },
  textSummary: (q: string, concepts: string[] = []) => post<TextSummary>("/text/summary", { q, concept: concepts.length ? concepts : null }),
  textDigCreate: (body: { dataset: string; instrument: string; company: string; filing_id?: string; web_search?: boolean }) =>
    post<{ dig_id: string; job_id: string; state: string; created_at: string }>("/text/dig", body),
  textDigs: (dataset: string, instrument: string) =>
    get<TextDig>(`/text/digs?dataset=${encodeURIComponent(dataset)}&instrument=${encodeURIComponent(instrument)}`),
  textReview: (status: "pending" | "done" | "all", dataset?: string, tier: ReviewTier | "all" = "all") =>
    get<{ items: ReviewItem[]; counts: ReviewCounts; actions: Record<string, string>; tiers_zh: Record<ReviewTier, string> }>(
      `/text/review?status=${status}&limit=60&tier=${tier}${dataset ? `&dataset=${dataset}` : ""}`),
  textAccuracy: () => get<{ datasets: ReviewAccuracy[] }>("/text/review/accuracy"),
  glossaryCandidates: () => get<GlossaryCandidates>("/text/glossary/candidates"),
  glossaryDecide: (id: string, body: { action: "approve" | "reject"; by: string; note?: string; term?: string | null }) =>
    post<GlossaryCandidate>(`/text/glossary/candidates/${id}`, body),
  textDecide: (body: ReviewIn) => post<ReviewDecision>("/text/review", body),
  overview: () => get<Overview>("/overview"),
  cube: (h: number) => get<Cube>(`/alpha158/${h}/cube`),
  surface: (h: number, m: Market) => get<Surface>(`/alpha158/${h}/surface?market=${m}`),
  runs: () => get<Run[]>("/runs"),
  run: (id: string) => get<{
    run: Run & { state: ProjectRun["state"] }; rounds: Round[]; job: Job | null; batch: Job[];
    verdicts: RoundVerdict[] | null; rule: VerdictRule | null;
    agent: { agent_id: string; state: string; current_version: number; research_id: string } | null;
  }>(`/runs/${id}`),
  validation: (runId: string) => get<{ items: Record<string, Validation>; jobs: Job[] }>(`/runs/${runId}/validation`),
  validate: (runId: string, loop?: number) => post<Job>(`/runs/${runId}/validate`, loop == null ? {} : { loop }),
  study: (id: string, version: number) => get<Study>(`/research/${id}/versions/${version}/study`),
  terminateResearch: (id: string, body: { version?: number | null; reason?: string; by?: string } = {}) =>
    post<{ terminated: ResearchTermination; agents: { agent_id: string; state: string }[] }>(`/research/${id}/terminate`, body),
  explain: (id: string, version: number) => post<Explanation>(`/research/${id}/versions/${version}/explain`, {}),
  backtest: (id: string) => get<Record<string, Columns>>(`/runs/${id}/backtest`),
  monthly: (id: string) => get<Record<string, Monthly>>(`/runs/${id}/monthly`),
  quantiles: (id: string) => get<Record<string, Quantiles>>(`/runs/${id}/quantiles`),
  positions: (id: string, key: string, step = 5) => get<Positions>(`/runs/${id}/positions/${key}?step=${step}`),
  projects: () => get<Project[]>("/projects"),
  projectSearch: (q: string) => get<ProjectSearch>(`/projects/search?q=${encodeURIComponent(q)}`),
  events: (id: string) => get<RunEvent[]>(`/runs/${id}/events`),
  prompt: (id: string, index: number) => get<{ system: string; user: string; response: string | null }>(`/runs/${id}/events/${index}/prompt`),
  researchExamples: () => get<ResearchSpec[]>("/research/examples"),
  mandates: () => get<Mandate[]>("/mandates"),
  draft: (body: DraftInput) => post<DraftResult>("/research/draft", body),
  seedCandidates: (markets: Market[], source?: string) =>
    get<SeedList>(`/research/seeds?markets=${markets.join(",")}${source ? `&source=${source}` : ""}`),
  seedPropose: (body: { seeds: string[]; mode: SeedMode; brief: string; markets: Market[]; horizon: number; n?: number }) =>
    post<SeedProposeResult>("/research/seeds/propose", body),
  preview: (spec: Partial<Spec>, market: Market) => post<Preview>("/research/preview", { spec, market }),
  lock: (spec: Spec) => post<Spec>("/research/versions", spec),
  versions: (id: string) => get<Spec[]>(`/research/${id}/versions`),
  researchTermination: (id: string) => get<{ terminated: ResearchTermination | null }>(`/research/${id}/termination`),
  startRuns: (id: string, version: number, body: { markets: Market[]; loops: number; budget_usd: number }) =>
    post<{ batch_id: string; jobs: Job[] }>(`/research/${id}/versions/${version}/runs`, body),
  agents: () => get<Agent[]>("/agents"),
  agent: (id: string) => get<AgentDetail>(`/agents/${id}`),
  agentTrace: (id: string) => get<{ items: AgentTrace[] }>(`/agents/${id}/trace`),
  agentReport: (id: string) => get<{ markdown: string }>(`/agents/${id}/report`),
  agentOverlap: (id: string) => get<AgentOverlap>(`/agents/${id}/overlap`),
  createAgent: (body: { research_id: string; version: number; rounds?: number; markets?: Market[]; budget_usd?: number;
    web_search?: boolean; deep_think?: boolean }) =>
    post<{ agent: Agent; job: AgentJob }>("/agents", body),
  approveAgent: (id: string, body: { draft?: Record<string, unknown>; run?: boolean; by?: string }) =>
    post<{ agent: Agent; saved: Spec; job: AgentJob | null }>(`/agents/${id}/approve`, body),
  rejectAgent: (id: string, body: { reason: string; by?: string }) =>
    post<{ agent: Agent; job: AgentJob | null }>(`/agents/${id}/reject`, body),
  stopAgent: (id: string, body: { reason?: string; by?: string } = {}) =>
    post<{ agent: Agent; jobs: AgentJob[] }>(`/agents/${id}/stop`, body),
  jobs: (batch?: string) => get<Job[]>(`/jobs${batch ? `?batch=${batch}` : ""}`),
  job: (id: string) => get<JobDetail>(`/jobs/${id}`),
  cancelJob: (id: string) => post<{ ok: boolean }>(`/jobs/${id}/cancel`, {}),
  jobLive: (id: string) => get<LiveState | Record<string, never>>(`/jobs/${id}/live`),
  resumeInfo: (id: string) => get<{ ok: boolean; reason?: string; complete?: number; remaining?: number; checkpoint?: string }>(`/jobs/${id}/resume`),
  resumeJob: (id: string, budget_usd?: number) => post<Job>(`/jobs/${id}/resume`, { budget_usd: budget_usd ?? null }),
  retryJob: (id: string) => post<{ batch_id: string; jobs: Job[] }>(`/jobs/${id}/retry`, {}),
  runner: () => get<RunnerStatus>("/runner"),
  resumeRunner: () => post<RunnerStatus>("/runner/resume", {}),
  context: (m: Market, lang: "zh" | "en" = "zh") => get<{ markdown: string }>(`/context/${m}?lang=${lang}`),
  ideas: (q: { channel?: string; status?: string; market?: string } = {}) =>
    get<IdeaList>(`/ideas?${new URLSearchParams(Object.entries(q).filter(([, v]) => v) as [string, string][]).toString()}`),
  idea: (id: string) => get<IdeaDetail>(`/ideas/${id}`),
  ideaSearch: (q: string) => get<IdeaSearch>(`/ideas/search?q=${encodeURIComponent(q)}`),
  createIdea: (body: IdeaInput) => post<Idea>("/ideas", body),
  updateIdea: (id: string, body: IdeaUpdateInput) =>
    request<IdeaDetail>(`/ideas/${id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  extractIdea: (id: string, by: string) => post<Idea>(`/ideas/${id}/extract?by=${encodeURIComponent(by)}`, {}),
  ideaAct: (id: string, body: { action: string; by: string; note?: string; target?: string }) => post<Idea>(`/ideas/${id}/act`, body),
  ideaPrefill: (id: string, factors: string[]) => post<IdeaPrefill>(`/ideas/${id}/convert`, { factors }),
  ideaSuggest: (channel: IdeaChannel, markets: Market[], avoid: string[], seed = "", skip_angle: string | null = null) =>
    post<IdeaSuggestion>("/ideas/suggest", { channel, markets, avoid, seed, skip_angle }),
  ideaCombine: (ids: string[], by: string, base: string | null) => post<IdeaCombo>("/ideas/combine", { ids, by, base }),
  ideaAiHypothesis: (id: string) => post<Idea>(`/ideas/${id}/ai-hypothesis`, {}),
  ideaBriefCreate: (id: string) => post<{ brief_id: string; job_id: string; state: string; created_at: string }>(`/ideas/${id}/brief`, {}),
  ideaBrief: (id: string) => get<IdeaBrief>(`/ideas/${id}/brief`),
  settingsModels: () => get<ModelSettingsState>("/settings/models"),
  saveSettingsModels: (models: Partial<Record<ModelRoleKey, string>>) => put<ModelSettingsState>("/settings/models", { models }),
};
