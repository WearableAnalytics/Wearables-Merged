import { useState } from 'react';
import { fmtClock, fmtNumber, fmtShortDay } from '../lib/format';
import type { Excerpt } from '../types';

const W = 360, H = 150, L = 34, R = 18, T = 8, B = 20;

function niceTicks(lo: number, hi: number, count: number): number[] {
  const step0 = (hi - lo) / count;
  const mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= step0) ?? step0;
  const ticks: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) ticks.push(Number(v.toFixed(6)));
  return ticks;
}

/** 5-minute means during the main sleep with the min–max band; the baseline dashed and labelled. */
export function SeriesChart({ excerpt, timeZone, baseline }: { excerpt: Excerpt; timeZone: string; baseline: number | null }) {
  const [hover, setHover] = useState<number | null>(null);
  const pts = excerpt.points.map((p) => ({ ...p, t: new Date(p.at).getTime() }));
  const t0 = new Date(excerpt.start_at).getTime();
  const t1 = new Date(excerpt.end_at).getTime();
  const values = pts.flatMap((p) => [p.min, p.max]).concat(baseline ?? []);
  let lo = Math.min(...values);
  let hi = Math.max(...values);
  const pad = (hi - lo) * 0.1 || 1;
  lo -= pad;
  hi += pad;
  const x = (t: number) => L + ((t - t0) / (t1 - t0)) * (W - L - R);
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const hours: number[] = [];
  for (let h = Math.ceil(t0 / 3_600_000) * 3_600_000; h <= t1; h += 7_200_000) hours.push(h);
  const band = pts.map((p) => `${x(p.t)},${y(p.max)}`).concat([...pts].reverse().map((p) => `${x(p.t)},${y(p.min)}`));
  const at = hover === null ? null : pts[hover];

  const onMove = (event: React.MouseEvent<SVGRectElement>) => {
    const box = event.currentTarget.ownerSVGElement!.getBoundingClientRect();
    const t = t0 + (((event.clientX - box.left) / box.width) * W - L) / (W - L - R) * (t1 - t0);
    let best = 0;
    pts.forEach((p, i) => { if (Math.abs(p.t - t) < Math.abs(pts[best].t - t)) best = i; });
    setHover(best);
  };

  return (
    <figure id={`ev-${excerpt.evidence_id}`} className="cited-target m-0 grid gap-1 rounded-lg">
      <figcaption className="text-sm font-medium">
        {excerpt.label} ({excerpt.unit}), night to {fmtShortDay(excerpt.day)}
      </figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" className="h-auto w-full"
        aria-label={`${excerpt.label} every 5 minutes during the main sleep, night to ${fmtShortDay(excerpt.day)}`}>
        {niceTicks(lo, hi, 3).map((v) => (
          <g key={v}>
            <line className="series-grid" x1={L} x2={W - R} y1={y(v)} y2={y(v)} />
            <text className="series-text" x={L - 4} y={y(v) + 4} textAnchor="end">{fmtNumber(v)}</text>
          </g>
        ))}
        {hours.map((h) => (
          <text key={h} className="series-text" x={x(h)} y={H - 5} textAnchor="middle">
            {fmtClock(new Date(h).toISOString(), timeZone)}
          </text>
        ))}
        <polygon className="series-band" points={band.join(' ')} />
        {baseline !== null ? (
          <g>
            <line className="series-baseline" x1={L} x2={W - R} y1={y(baseline)} y2={y(baseline)} />
            <text className="series-text" x={W - R} y={y(baseline) - 4} textAnchor="end">Baseline {fmtNumber(baseline)}</text>
          </g>
        ) : null}
        <polyline className="series-line" points={pts.map((p) => `${x(p.t)},${y(p.mean)}`).join(' ')} />
        {at ? <line className="series-grid" x1={x(at.t)} x2={x(at.t)} y1={T} y2={H - B} /> : null}
        <rect x={L} y={T} width={W - L - R} height={H - T - B} fill="transparent" onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
      </svg>
      <p className="m-0 h-4 text-xs tabular-nums text-muted-foreground" aria-live="polite">
        {at ? `${fmtClock(at.at, timeZone)}: ${fmtNumber(at.mean)} ${excerpt.unit} (${fmtNumber(at.min)}–${fmtNumber(at.max)})` : ''}
      </p>
    </figure>
  );
}
