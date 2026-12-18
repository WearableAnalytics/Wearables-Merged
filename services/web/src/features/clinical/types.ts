// Shapes of the chat and scheduler APIs (llm-worker), as the BFF passes them through under /clinical.
// The llm-worker fixtures in tests/fixtures/api are the reference; the tests here load them.

export type Verdict = 'deviates' | 'no_data' | 'not_evaluable' | 'as_expected';
export type TaskStatus = 'pending' | 'processing' | 'finished' | 'failed' | 'expired' | 'superseded';

export type Patient = { patient_id: string; display_name: string | null; last_night: string | null };

export type Source = { source_key: string; label: string; platform: string };

export type TaskSummary = {
  task_id: number;
  template: 'patient_explain' | 'shift_review';
  trigger: 'chat' | 'schedule';
  status: TaskStatus;
  priority: number;
  params: Record<string, unknown>;
  submitted_by: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
};

// --- patient_explain

export type ExplainParams = { patient_id: string; start: string; end: string };

export type MetricDay = {
  day: string;
  value: number | null;
  z: number | null;
  baseline: number | null;
  coverage: number;
  verdict: Verdict | null;
  evidence_id: string | null;
};

export type MetricRow = {
  metric: string;
  label: string;
  unit: string;
  /** null: no device of the patient measures it */
  kind: 'series' | 'summary' | null;
  source_key: string | null;
  caveat: string | null;
  days: MetricDay[];
};

export type Excerpt = {
  evidence_id: string;
  signal: string;
  label: string;
  unit: string;
  day: string;
  start_at: string;
  end_at: string;
  source_key: string;
  points: { at: string; mean: number; min: number; max: number }[];
};

export type Evidence = { id: string; kind: 'daily' | 'series' | 'context'; day: string | null; text: string };

export type AiSummary = {
  text: string;
  cited_ids: string[];
  invalid_cited_ids: string[];
  model: string | null;
  tier: string;
  operators: string[];
  fallback: boolean;
};

export type ExplainOutput = {
  kind: 'patient_explain';
  patient_id: string;
  start: string;
  end: string;
  timezone: string;
  last_complete_night: string | null;
  sources: Source[];
  days_with_data: number;
  days: number;
  counts: Record<Verdict, number>;
  metrics: MetricRow[];
  excerpts: Excerpt[];
  evidence: Evidence[];
  summary: AiSummary | null;
  note: string | null;
};

export type ExplainTask = Omit<TaskSummary, 'params'> & {
  params: ExplainParams;
  prompt: string;
  output: ExplainOutput | null;
};

export type ChatCreated = { task_id: number; template: string; params: ExplainParams; notice: string | null };

// --- shift_review and the scheduler

export type Condition = {
  signal: string;
  op: '>=' | '<=';
  z: number | null;
  value: number | null;
  persistence_nights: number;
};

export type Reason = Condition & { days: string[]; values: number[]; zs: (number | null)[]; text: string };

export type ReviewPatient = {
  patient_id: string;
  verdict: Verdict | null;
  reasons: Reason[];
  missing: Record<string, string[]>;
  not_evaluable: string[];
  note: string | null;
  last_complete_night: string | null;
  sources: Source[];
  metrics: MetricRow[];
  notified: boolean;
  not_notified: string | null;
};

export type ReviewOutput = {
  kind: 'shift_review';
  rule_id: number;
  version: number;
  rule_name: string;
  timezone: string;
  slot_at: string;
  as_of: string;
  data_as_of: string | null;
  stale: boolean;
  nights: string[];
  metrics: string[];
  expectations: string[];
  match: 'any' | 'all';
  counts: Record<Verdict, number>;
  patients: ReviewPatient[];
};

export type Report = Omit<TaskSummary, 'params'> & {
  params: { rule_id: number; version: number; slot_at: string };
  output: ReviewOutput | null;
};

export type RuleStatus = 'draft' | 'active' | 'paused' | 'archived';

export type Rule = {
  rule_id: number;
  name: string;
  status: RuleStatus;
  current_version: number;
  cohort_id: number | null;
  muted_until: string | null;
  activated_at: string | null;
  next_slot_at: string | null;
};

/** What activate / pause / archive answer: the new status only. */
export type RuleStatusChange = { rule_id: number; status: RuleStatus };

/** Who changed a rule's state, oldest first. Versions record their own author. */
export type RuleEvent = {
  action: RuleStatus | 'mute' | 'unmute' | 'run_now';
  actor: string;
  detail: { until?: string; task_id?: number };
  at: string;
};

export type RuleSpec = {
  kind: 'watch_rule';
  schema_version: 1;
  name: string;
  cohort_id: number;
  window_nights: number;
  metrics: string[];
  expect: { match: 'any' | 'all'; conditions: Condition[]; min_coverage: number } | null;
  outputs: { report: boolean; chart: boolean; notify: boolean };
  schedule: { timezone: string; shifts: string[]; lead_minutes: number };
  cooldown_hours: number;
};

export type RuleDetail = Rule & { spec: RuleSpec };

export type Cohort = { cohort_id: number; name: string; owner: string; patient_ids: string[] };

export type Notification = {
  notification_id: number;
  task_id: number;
  rule_id: number;
  patient_id: string;
  night_date: string;
  verdict: Verdict;
  explanation: string | null;
  slot_at: string;
  reasons: Reason[];
  created_at: string;
};
