export type MetricCategory = 'vitals' | 'sleep' | 'activity' | 'body' | 'other';

export type ChartKind = 'line' | 'bar' | 'hypnogram' | 'blood_pressure';

export type SleepStage = 'awake' | 'rem' | 'light' | 'deep';

export type SourceInfo = {
  id: string;
  label: string;
  color?: string;
  lastReadingAt: string;
  deviceHint?: string;
  unidentified?: boolean;
};

export type DataPoint = {
  ts: string; // UTC timestamp
  value: number;
  periodStart?: string;
  periodEnd?: string;
  /** Optional secondary value */
  valueSecondary?: number;
  /** Optional sleep stage */
  stage?: SleepStage;
  /** Optional explicit duration in minutes for sleep stage segments */
  durationMinutes?: number;
};

export type MetricSeries = {
  metric: string;
  /** Optional display label */
  label?: string;
  /** Unit string */
  unit?: string;
  sourceId: string;
  points: DataPoint[];
  /** Missing identity cannot support a source-specific total or comparison. */
  unidentified?: boolean;
  issue?: string;
};

export type DashboardPayload = {
  patientId: string;
  patientLabel?: string;
  rangeDays: number;
  sources: SourceInfo[];
  series: MetricSeries[];
  generatedAt: string;
  window?: [number, number];
};
