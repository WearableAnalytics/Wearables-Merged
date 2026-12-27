import { useEffect, useRef, useState } from 'react';
import { Clock } from 'lucide-react';

const HOURS_24 = Array.from({ length: 24 }, (_, i) => String(i).padStart(2, '0'));
const MINUTES_60 = Array.from({ length: 60 }, (_, i) => String(i).padStart(2, '0'));

export function DateTimeSplitInput({
  value,
  minDate,
  maxDate,
  disabled,
  onChange,
}: {
  value: string;
  minDate?: string;
  maxDate?: string;
  disabled?: boolean;
  onChange: (next: string) => void;
}) {
  const [timeOpen, setTimeOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const activeHourRef = useRef<HTMLButtonElement | null>(null);
  const activeMinRef = useRef<HTMLButtonElement | null>(null);
  const [datePart = '', timePart = '00:00'] = value.split('T');
  const [hourPart = '00', minutePart = '00'] = timePart.split(':');

  useEffect(() => {
    if (disabled) setTimeOpen(false);
  }, [disabled]);

  useEffect(() => {
    if (!timeOpen) return;
    activeHourRef.current?.scrollIntoView({ block: 'center' });
    activeMinRef.current?.scrollIntoView({ block: 'center' });
  }, [timeOpen]);

  useEffect(() => {
    if (!timeOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setTimeOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setTimeOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [timeOpen]);

  const update = (nextDate: string, nextTime: string) => {
    if (!nextDate || !nextTime) return;
    onChange(`${nextDate}T${nextTime}`);
  };

  return (
    <div
      ref={containerRef}
      className={`relative inline-flex items-center rounded-lg border border-border bg-background px-2 py-1 text-xs text-foreground ${disabled ? 'opacity-50' : ''
        }`}
    >
      <input
        type="date"
        value={datePart}
        min={minDate}
        max={maxDate}
        disabled={disabled}
        onChange={(e) => update(e.target.value, `${hourPart}:${minutePart}`)}
        className="bg-transparent text-xs text-foreground outline-none"
      />
      <span className="mx-1.5 h-3.5 w-px bg-border/80" aria-hidden="true" />
      <input
        type="time"
        value={`${hourPart}:${minutePart}`}
        disabled={disabled}
        onChange={(e) => update(datePart, e.target.value)}
        className="w-[46px] bg-transparent text-xs text-foreground outline-none [&::-webkit-calendar-picker-indicator]:hidden"
      />
      <button
        type="button"
        disabled={disabled}
        title="Select time"
        aria-label="Select time"
        onClick={() => setTimeOpen((v) => !v)}
        className="ml-1 inline-flex h-5 w-5 items-center justify-center rounded text-muted-foreground hover:bg-muted/70 hover:text-foreground disabled:pointer-events-none"
      >
        <Clock className="h-3.5 w-3.5" />
      </button>

      {timeOpen ? (
        <div className="absolute right-0 top-full z-40 mt-1.5 w-36 rounded-lg border border-border bg-popover p-2 text-popover-foreground shadow-lg">
          <div className="mb-1 grid grid-cols-2 gap-1 text-center text-[10px] font-medium uppercase tracking-wider text-muted-foreground">
            <span>Hr</span>
            <span>Min</span>
          </div>
          <div className="grid grid-cols-2 gap-1.5">
            <div className="max-h-44 overflow-y-auto space-y-0.5 [&::-webkit-scrollbar]:w-1 [&::-webkit-scrollbar-track]:bg-transparent [&::-webkit-scrollbar-button]:hidden [&::-webkit-scrollbar-thumb]:rounded-full [&::-webkit-scrollbar-thumb]:bg-transparent hover:[&::-webkit-scrollbar-thumb]:bg-muted-foreground/40">
              {HOURS_24.map((h) => {
                const active = h === hourPart;
                return (
                  <button
                    key={h}
                    ref={active ? activeHourRef : null}
                    type="button"
                    onClick={() => update(datePart, `${h}:${minutePart}`)}
                    className={`w-full rounded px-1.5 py-1 text-center text-xs transition-colors ${active
                      ? 'bg-primary text-primary-foreground font-semibold'
                      : 'hover:bg-muted/70 text-foreground'
                      }`}
                  >
                    {h}
                  </button>
                );
              })}
            </div>
            <div className="max-h-44 overflow-y-auto space-y-0.5 [&::-webkit-scrollbar]:w-1 [&::-webkit-scrollbar-track]:bg-transparent [&::-webkit-scrollbar-button]:hidden [&::-webkit-scrollbar-thumb]:rounded-full [&::-webkit-scrollbar-thumb]:bg-transparent hover:[&::-webkit-scrollbar-thumb]:bg-muted-foreground/40">
              {MINUTES_60.map((m) => {
                const active = m === minutePart;
                return (
                  <button
                    key={m}
                    ref={active ? activeMinRef : null}
                    type="button"
                    onClick={() => update(datePart, `${hourPart}:${m}`)}
                    className={`w-full rounded px-1.5 py-1 text-center text-xs transition-colors ${active
                      ? 'bg-primary text-primary-foreground font-semibold'
                      : 'hover:bg-muted/70 text-foreground'
                      }`}
                  >
                    {m}
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
