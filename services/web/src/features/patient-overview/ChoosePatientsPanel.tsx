import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { ArrowDown, ArrowUp, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { formatBirthDate } from '@/lib/date';
import { cn } from '@/lib/utils';
import { MAX_PATIENTS } from './savedSelection';
import type { OverviewCase } from './types';

type StatusFilter = 'all' | 'active' | 'inactive';

const STATUS_FILTERS: { value: StatusFilter; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'active', label: 'Active' },
  { value: 'inactive', label: 'Inactive' },
];

const getName = (item: OverviewCase | undefined) =>
  item?.patient ? `${item.patient.firstName} ${item.patient.lastName}` : 'Unknown patient';

const compareByLastName = (left: OverviewCase, right: OverviewCase) =>
  (left.patient?.lastName ?? '').localeCompare(right.patient?.lastName ?? '') ||
  (left.patient?.firstName ?? '').localeCompare(right.patient?.firstName ?? '') ||
  left.caseId.localeCompare(right.caseId);

function matches(item: OverviewCase, query: string, status: StatusFilter): boolean {
  if (status !== 'all' && item.status !== status) return false;
  return [item.patient ? getName(item) : '', item.hospitalCaseId ?? '', item.caseId].some((text) =>
    text.toLowerCase().includes(query),
  );
}

type ChoosePatientsPanelProps = {
  /** All registered cases, or null while they load. */
  cases: OverviewCase[] | null;
  selected: string[];
  onChange: (caseIds: string[]) => void;
  onClose: () => void;
  className?: string;
};

export function ChoosePatientsPanel({
  cases,
  selected,
  onChange,
  onClose,
  className,
}: ChoosePatientsPanelProps) {
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState<StatusFilter>('all');
  const panelRef = useRef<HTMLElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  // A ticked row moves to the other list. Without this, the keyboard focus would be lost.
  const nextFocus = useRef<string | null>(null);
  useLayoutEffect(() => {
    if (nextFocus.current === null) return;
    const rows = panelRef.current?.querySelectorAll<HTMLElement>('[data-focus-key]') ?? [];
    const target = [...rows].find((row) => row.dataset.focusKey === nextFocus.current);
    (target ?? searchRef.current)?.focus();
    nextFocus.current = null;
  }, [selected]);

  useEffect(() => searchRef.current?.focus(), []);

  const caseById = useMemo(() => new Map(cases?.map((item) => [item.caseId, item])), [cases]);
  const sortedCases = useMemo(() => [...(cases ?? [])].sort(compareByLastName), [cases]);

  const query = search.trim().toLowerCase();
  const isSelected = new Set(selected);
  const found = sortedCases.filter(
    (item) => !isSelected.has(item.caseId) && matches(item, query, status),
  );
  const free = MAX_PATIENTS - selected.length;

  const change = (caseIds: string[], focusKey: string) => {
    nextFocus.current = focusKey;
    onChange(caseIds);
  };

  const neighbour = (list: string[], index: number) => list[index + 1] ?? list[index - 1] ?? '';

  const add = (index: number) => {
    const ids = found.map((item) => item.caseId);
    change([...selected, ids[index]], `add ${neighbour(ids, index)}`);
  };

  const remove = (index: number) =>
    change(
      selected.filter((caseId) => caseId !== selected[index]),
      `remove ${neighbour(selected, index)}`,
    );

  const move = (index: number, step: -1 | 1) => {
    const target = index + step;
    if (target < 0 || target >= selected.length) return;
    const next = [...selected];
    [next[index], next[target]] = [next[target], next[index]];
    change(next, `${step === -1 ? 'up' : 'down'} ${selected[index]}`);
  };

  return (
    <aside
      ref={panelRef}
      aria-label="Choose patients"
      className={cn('flex min-h-0 flex-col bg-card', className)}
    >
      <div className="space-y-3 border-b border-border p-4">
        <div className="flex items-center gap-2">
          <h3 className="m-0 text-base font-semibold">Choose patients</h3>
          <span aria-live="polite" className="ml-auto text-sm tabular-nums text-muted-foreground">
            {selected.length} of {MAX_PATIENTS}
          </span>
          <Button size="icon" variant="ghost" aria-label="Close “Choose patients”" onClick={onClose}>
            <X aria-hidden />
          </Button>
        </div>
        <input
          ref={searchRef}
          type="search"
          aria-label="Search name or case ID"
          placeholder="Search name or case ID"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          className="field-input w-full focus-visible:ring-2 focus-visible:ring-ring"
        />
        <div
          role="group"
          aria-label="Status"
          className="flex gap-1 rounded-xl border border-border bg-muted/40 p-1"
        >
          {STATUS_FILTERS.map(({ value, label }) => (
            <Button
              key={value}
              size="sm"
              variant={status === value ? 'default' : 'ghost'}
              className="h-8 flex-1"
              aria-pressed={status === value}
              onClick={() => setStatus(value)}
            >
              {label}
            </Button>
          ))}
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-2 pb-4">
        {selected.length > 0 ? (
          <section aria-label="Shown">
            <ListHeader title="Shown">
              <Button
                size="sm"
                variant="outline"
                className="h-8"
                onClick={() => change([], 'search')}
              >
                Clear all
              </Button>
            </ListHeader>
            <ul className="m-0 list-none p-0">
              {selected.map((caseId, index) => {
                const item = caseById.get(caseId);
                const name = getName(item);
                return (
                  <li key={caseId} className="flex items-center rounded-lg hover:bg-muted/40">
                    <PatientCheckbox
                      checked
                      focusKey={`remove ${caseId}`}
                      name={name}
                      detail={item || !cases ? getDetail(item) : 'No longer available'}
                      onToggle={() => remove(index)}
                    />
                    {([-1, 1] as const).map((step) => {
                      const Icon = step === -1 ? ArrowUp : ArrowDown;
                      const atEnd = index + step < 0 || index + step >= selected.length;
                      return (
                        <Button
                          key={step}
                          size="icon"
                          variant="ghost"
                          // Not `disabled`: that would drop the keyboard focus at the end of the list
                          aria-disabled={atEnd}
                          className={cn('h-8 w-8 shrink-0', atEnd && 'opacity-30')}
                          data-focus-key={`${step === -1 ? 'up' : 'down'} ${caseId}`}
                          aria-label={`Move ${name} ${step === -1 ? 'up' : 'down'}`}
                          onClick={() => move(index, step)}
                        >
                          <Icon aria-hidden />
                        </Button>
                      );
                    })}
                  </li>
                );
              })}
            </ul>
          </section>
        ) : null}

        <section aria-label="All registered">
          <ListHeader title="All registered">
            {found.length > 0 && free > 0 ? (
              <Button
                size="sm"
                variant="outline"
                className="h-8"
                onClick={() =>
                  change([...selected, ...found.slice(0, free).map((item) => item.caseId)], 'search')
                }
              >
                {found.length > free
                  ? `Add first ${free} of ${found.length} found`
                  : `Add all ${found.length} found`}
              </Button>
            ) : null}
          </ListHeader>
          {free <= 0 ? (
            <p className="mx-2 mb-2 mt-0 text-sm text-muted-foreground">
              The limit of {MAX_PATIENTS} patients is reached. Remove one to add another.
            </p>
          ) : null}
          {!cases ? (
            <p className="mx-2 my-0 text-sm text-muted-foreground">Loading patients…</p>
          ) : found.length === 0 ? (
            <p className="mx-2 my-0 text-sm text-muted-foreground">No other patients found.</p>
          ) : (
            <ul className="m-0 list-none p-0">
              {found.map((item, index) => (
                <li key={item.caseId} className="flex rounded-lg hover:bg-muted/40">
                  <PatientCheckbox
                    checked={false}
                    disabled={free <= 0}
                    focusKey={`add ${item.caseId}`}
                    name={getName(item)}
                    detail={getDetail(item)}
                    onToggle={() => add(index)}
                  />
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </aside>
  );
}

function getDetail(item: OverviewCase | undefined): string {
  if (!item) return '';
  return [
    item.patient?.birthDate ? formatBirthDate(item.patient.birthDate) : 'Birth date unknown',
    `Case ${item.hospitalCaseId ?? item.caseId}`,
    ...(item.status === 'inactive' ? ['Inactive'] : []),
  ].join(' · ');
}

function ListHeader({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="sticky top-0 z-10 flex min-h-12 items-center justify-between gap-2 bg-card px-2 py-2">
      <h4 className="m-0 text-xs font-semibold uppercase tracking-[0.06em] text-muted-foreground">
        {title}
      </h4>
      {children}
    </div>
  );
}

function PatientCheckbox({
  checked,
  disabled,
  focusKey,
  name,
  detail,
  onToggle,
}: {
  checked: boolean;
  disabled?: boolean;
  focusKey: string;
  name: string;
  detail: string;
  onToggle: () => void;
}) {
  return (
    <label
      className={cn(
        'flex min-w-0 flex-1 cursor-pointer items-center gap-3 rounded-lg px-2 py-1.5',
        'has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-inset has-[:focus-visible]:ring-ring',
        disabled && 'cursor-not-allowed opacity-50',
      )}
    >
      <input
        type="checkbox"
        className="h-4 w-4 shrink-0 accent-[hsl(var(--primary))] outline-none"
        checked={checked}
        disabled={disabled}
        data-focus-key={focusKey}
        onChange={onToggle}
      />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-medium" title={name}>
          {name}
        </span>
        <span className="block truncate text-xs text-muted-foreground" title={detail}>
          {detail}
        </span>
      </span>
    </label>
  );
}
