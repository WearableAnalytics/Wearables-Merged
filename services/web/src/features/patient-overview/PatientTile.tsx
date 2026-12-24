import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Button } from '@/components/ui/button';
import { formatRelativeSync } from '@/features/dashboard/charts/dashboardFormatters';
import { formatBirthDate } from '@/lib/date';
import { cn } from '@/lib/utils';
import { isOlderThanOneHour, type NewestVital, type NewestVitals, type VitalKey } from './newestVitals';
import { Sparkline } from './Sparkline';
import type { TileSize } from './tileLayout';
import type { OverviewCase } from './types';

// Common colours of ICU monitors, darker on a light background. There is no binding standard.
const VITAL_META: Record<VitalKey, { label: string; unit: string; color: string }> = {
  heartRate: { label: 'Heart rate', unit: 'bpm', color: 'text-green-700 dark:text-green-400' },
  spo2: { label: 'SpO₂', unit: '%', color: 'text-cyan-700 dark:text-cyan-300' },
  breathing: { label: 'Breathing', unit: '/min', color: 'text-yellow-700 dark:text-yellow-300' },
  temperature: { label: 'Temp', unit: '°C', color: 'text-violet-700 dark:text-violet-300' },
  bloodPressure: { label: 'BP', unit: 'mmHg', color: 'text-red-700 dark:text-red-400' },
};

// Together with two lines for the name and five vitals, these must fit into MIN_TILE.
const SIZE_CLASS: Record<
  TileSize,
  Record<'card' | 'name' | 'detail' | 'vitals' | 'heartRate' | 'line' | 'vital', string>
> = {
  large: {
    card: 'p-4',
    name: 'text-lg leading-[22px]',
    detail: 'text-sm leading-5',
    vitals: 'mt-2',
    heartRate: 'text-4xl leading-9',
    line: 'h-7',
    vital: 'text-base leading-[22px]',
  },
  medium: {
    card: 'p-3',
    name: 'text-base leading-[18px]',
    detail: 'text-xs leading-4',
    vitals: 'mt-1.5',
    heartRate: 'text-3xl leading-8',
    line: 'h-6',
    vital: 'text-sm leading-[18px]',
  },
  small: {
    card: 'p-2.5',
    name: 'text-sm leading-4',
    detail: 'text-xs leading-4',
    vitals: 'mt-1',
    heartRate: 'text-2xl leading-6',
    line: 'h-[18px]',
    vital: 'text-xs leading-4',
  },
};

const GREY = 'text-[hsl(var(--slate-600))] dark:text-[hsl(var(--slate-400))]';

type PatientTileProps = {
  caseId: string;
  /** Missing if the case is not registered any more, or while the cases load. */
  overviewCase: OverviewCase | undefined;
  casesLoading: boolean;
  /** Missing while loading. */
  newest: NewestVitals | 'not_found' | undefined;
  connectionLost: boolean;
  size: TileSize;
  now: number;
  /** For patients with more than one tile. */
  showCaseId: boolean;
  onRemove: () => void;
};

export function PatientTile({
  caseId,
  overviewCase,
  casesLoading,
  newest,
  connectionLost,
  size,
  now,
  showCaseId,
  onRemove,
}: PatientTileProps) {
  const sizeClass = SIZE_CLASS[size];
  const patient = overviewCase?.patient;
  const name = patient
    ? `${patient.firstName} ${patient.lastName}`
    : casesLoading
      ? 'Loading…'
      : 'Unknown patient';
  const available = (casesLoading || overviewCase !== undefined) && newest !== 'not_found';
  const devices = newest && newest !== 'not_found' ? newest.devices : [];

  let content: ReactNode;
  if (!available) {
    content = (
      <div className={cn('mt-2 space-y-2', sizeClass.vital)}>
        <p className="m-0">This case is no longer available</p>
        <Button
          size="sm"
          variant="outline"
          className="h-8"
          aria-label={`Remove ${name}`}
          onClick={onRemove}
        >
          Remove
        </Button>
      </div>
    );
  } else if (!newest && connectionLost) {
    content = <p className={cn('mb-0 mt-3', GREY, sizeClass.vital)}>No values received yet</p>;
  } else if (!newest) {
    content = (
      <div aria-hidden className="mt-3 animate-pulse space-y-2 motion-reduce:animate-none">
        <div className="h-7 w-1/2 rounded bg-muted" />
        <div className="h-3 w-4/5 rounded bg-muted" />
        <div className="h-3 w-3/5 rounded bg-muted" />
      </div>
    );
  } else if (newest.vitals.length === 0) {
    content = <p className={cn('mb-0 mt-3', GREY, sizeClass.vital)}>No vitals in the last 7 days</p>;
  } else {
    content = (
      <dl className={cn('mb-0', sizeClass.vitals)}>
        {newest.vitals.map((vital) => (
          <VitalRow
            key={vital.key}
            vital={vital}
            now={now}
            // In a small tile, the unit would push out the name of a second device
            hideUnit={size === 'small' && vital.device !== devices[0]}
            className={sizeClass.vital}
            heartRateClassName={sizeClass.heartRate}
            lineClassName={sizeClass.line}
            showDevice={vital.device !== devices[0]}
          />
        ))}
      </dl>
    );
  }

  return (
    <article
      aria-busy={available && !newest && !connectionLost}
      className={cn(
        'surface-card relative flex h-full min-w-0 flex-col shadow-sm',
        available &&
          'transition-colors hover:border-ring has-[a:focus-visible]:ring-2 has-[a:focus-visible]:ring-ring',
        sizeClass.card,
      )}
    >
      <h3
        className={cn('m-0 line-clamp-2 shrink-0 break-words font-semibold', sizeClass.name)}
        title={[name, ...devices].join('\n')}
      >
        {available ? (
          <Link
            to={`/cases/${encodeURIComponent(caseId)}/dashboard`}
            className="text-foreground outline-none after:absolute after:inset-0 after:rounded-2xl hover:text-foreground"
          >
            {name}
          </Link>
        ) : (
          name
        )}
      </h3>
      {overviewCase ? (
        <p className={cn('m-0 truncate text-muted-foreground', sizeClass.detail)}>
          {patient?.birthDate ? `born ${formatBirthDate(patient.birthDate)}` : 'Birth date unknown'}
          {showCaseId ? `, Case ${overviewCase.hospitalCaseId ?? caseId}` : null}
        </p>
      ) : casesLoading ? null : (
        <p className={cn('m-0 truncate text-muted-foreground', sizeClass.detail)}>
          Case {caseId}
        </p>
      )}
      {devices.length > 0 ? (
        <p className={cn('m-0 truncate text-muted-foreground', sizeClass.detail)}>
          {devices.join(', ')}
        </p>
      ) : null}
      {content}
    </article>
  );
}

function VitalRow({
  vital,
  now,
  hideUnit,
  className,
  heartRateClassName,
  lineClassName,
  showDevice,
}: {
  vital: NewestVital;
  now: number;
  hideUnit: boolean;
  className: string;
  heartRateClassName: string;
  lineClassName: string;
  showDevice: boolean;
}) {
  const { label, unit, color } = VITAL_META[vital.key];
  const isHeartRate = vital.key === 'heartRate';
  const old = isOlderThanOneHour(vital.measuredAt, now);

  return (
    <div
      data-old={old || undefined}
      className={cn('flex items-baseline gap-1.5 whitespace-nowrap', className, old && GREY)}
    >
      <dt className={cn(isHeartRate && 'sr-only', !old && color)}>{label}</dt>
      <dd className="m-0 flex min-w-0 flex-1 items-baseline gap-1.5">
        <span className={cn('shrink-0', !old && color)}>
          <span
            className={cn('font-semibold tabular-nums', isHeartRate && ['font-bold', heartRateClassName])}
          >
            {vital.value}
          </span>{' '}
          <span className={cn(hideUnit && 'sr-only')}>{unit}</span>
        </span>
        {vital.lastHour && !old ? (
          <Sparkline
            readings={vital.lastHour}
            endMs={now}
            className={cn('min-w-0 flex-1 self-center', color, lineClassName)}
          />
        ) : null}
        {showDevice ? (
          <span className="min-w-0 truncate opacity-90">{vital.device}</span>
        ) : null}
        <time
          dateTime={vital.measuredAt}
          className="ml-auto shrink-0 tabular-nums"
        >
          {formatRelativeSync(vital.measuredAt)}
        </time>
      </dd>
    </div>
  );
}
