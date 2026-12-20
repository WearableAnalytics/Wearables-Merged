import { NavLink } from 'react-router-dom';
import { cn } from '@/lib/utils';

const TABS = [
  { to: '/clinical/handover', label: 'Handover' },
  { to: '/clinical/rules', label: 'Watch rules' },
  { to: '/clinical/groups', label: 'Patient groups' },
];

/** The shift handover and what feeds it: the rules and the groups they watch. */
export function ClinicalTabs({ title }: { title: string }) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <h1 className="text-page-title">{title}</h1>
      <nav aria-label="Shift handover" className="flex gap-1 rounded-xl border border-border bg-muted/40 p-1">
        {TABS.map((t) => (
          <NavLink key={t.to} to={t.to}
            className={({ isActive }) => cn(
              'rounded-lg px-3 py-1.5 text-sm font-medium text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
              isActive && 'bg-background text-foreground shadow-sm',
            )}>
            {t.label}
          </NavLink>
        ))}
      </nav>
    </header>
  );
}
