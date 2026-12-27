export type MetricCategory = 'vitals' | 'sleep' | 'activity' | 'body' | 'other';

export type ChartKind = 'line' | 'bar' | 'hypnogram' | 'blood_pressure' | 'workout_timeline';

export type SleepStage = 'awake' | 'rem' | 'light' | 'deep';

export type SourceAuthStatus = 'ok' | 'reauth_required';

export type SourceInfo = {
  id: string;
  label: string;
  color?: string;
  lastSyncedAt: string;
  deviceHint?: string;
  authStatus?: SourceAuthStatus;
  authError?: string | null;
  authFailedAt?: string | null;
};

export type CloudConnectionInfo = {
  provider: string;
  authStatus: SourceAuthStatus;
  authError: string | null;
  authFailedAt: string | null;
  lastSyncedAt: string | null;
  linkedAt: string | null;
  expiresAt: number | null;
};

export type DataPoint = {
  ts: string; // UTC timestamp
  value: number;
  /** Optional secondary value*/
  valueSecondary?: number;
  /** Optional sleep stage */
  stage?: SleepStage;
  /** Optional explicit duration in minutes for sleep stage segments */
  durationMinutes?: number;
  /** Optional workout/activity type (e.g. RUNNING, WALKING, CYCLING) */
  activityType?: string;
  /** Optional concise recording device/model name for this point (e.g. Gen 5, Garmin Forerunner 970) */
  deviceHint?: string;
};

export type MetricSeries = {
  metric: string;
  /** Optional display label */
  label?: string;
  /** Unit string */
  unit?: string;
  sourceId: string;
  points: DataPoint[];
  /** Optional personal 14 day baseline mean */
  baselineMean?: number;
};

export type DashboardPayload = {
  patientId: string;
  patientLabel?: string;
  rangeDays: number;
  sources: SourceInfo[];
  series: MetricSeries[];
  generatedAt: string;
};
