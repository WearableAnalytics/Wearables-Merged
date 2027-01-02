import { Inbox, Search, Shield, Users, UserX, X } from 'lucide-react';
import type { AccessPolicyMode } from '@/api/defaultApi';
import type { ViewMode } from './types';

type AdminApprovalsViewControlsProps = {
  loading: boolean;
  pendingRequestsCount: number;
  approvedUsersCount: number;
  deniedUsersCount: number;
  accessPolicyMode?: AccessPolicyMode | null;
  accessGroupsCount?: number | null;
  view: ViewMode;
  onViewChange: (view: ViewMode) => void;
  search: string;
  onSearchChange: (value: string) => void;
  filteredCount?: number;
  totalCount?: number;
};

type SectionTabMeta = {
  id: ViewMode;
  label: string;
  description: string;
  icon: typeof Inbox;
  badgeText: string;
  badgeClassName: string;
};

export function AdminApprovalsViewControls({
  loading,
  pendingRequestsCount,
  approvedUsersCount,
  deniedUsersCount,
  accessPolicyMode,
  accessGroupsCount,
  view,
  onViewChange,
  search,
  onSearchChange,
  filteredCount,
  totalCount,
}: AdminApprovalsViewControlsProps) {
  const accessBadgeText =
    accessPolicyMode === 'patient_grants'
      ? 'Restricted'
      : accessPolicyMode === 'approved_staff'
        ? 'All staff'
        : accessGroupsCount != null
          ? `${accessGroupsCount} ${accessGroupsCount === 1 ? 'group' : 'groups'}`
          : 'Policy';

  const accessBadgeClassName =
    accessPolicyMode === 'patient_grants'
      ? 'border-sky-500/35 bg-sky-500/15 text-sky-700 dark:text-sky-300'
      : accessPolicyMode === 'approved_staff'
        ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
        : 'border-border bg-muted/60 text-muted-foreground';

  const accessDescription =
    accessGroupsCount != null
      ? accessGroupsCount === 0
        ? 'No groups yet'
        : `${accessGroupsCount} ${accessGroupsCount === 1 ? 'group' : 'groups'} configured`
      : 'Policy, groups and direct access';

  const tabs: SectionTabMeta[] = [
    {
      id: 'requests',
      label: 'Requests',
      description: 'Sign-ups and role requests',
      icon: Inbox,
      badgeText: loading ? '...' : String(pendingRequestsCount),
      badgeClassName:
        !loading && pendingRequestsCount > 0
          ? 'border-amber-500/40 bg-amber-500/15 text-amber-700 dark:text-amber-300'
          : 'border-border bg-muted/60 text-muted-foreground',
    },
    {
      id: 'users',
      label: 'Current users',
      description: 'Roles and account status',
      icon: Users,
      badgeText: loading ? '...' : String(approvedUsersCount),
      badgeClassName: 'border-border bg-muted/60 text-foreground',
    },
    {
      id: 'denied',
      label: 'Denied users',
      description: 'Denied or disabled accounts',
      icon: UserX,
      badgeText: loading ? '...' : String(deniedUsersCount),
      badgeClassName:
        !loading && deniedUsersCount > 0
          ? 'border-rose-500/35 bg-rose-500/15 text-rose-700 dark:text-rose-300'
          : 'border-border bg-muted/60 text-muted-foreground',
    },
    {
      id: 'access',
      label: 'Access & groups',
      description: accessDescription,
      icon: Shield,
      badgeText: loading && !accessPolicyMode ? '...' : accessBadgeText,
      badgeClassName: accessBadgeClassName,
    },
  ];

  const isFiltering = Boolean(search.trim());

  return (
    <>
      <div className="mb-4 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-section-title">Admin console</h2>
        {loading ? (
          <p className="m-0 text-xs text-muted-foreground">Loading...</p>
        ) : null}
      </div>

      <div
        role="tablist"
        aria-label="Admin console sections"
        className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4"
      >
        {tabs.map((tab) => {
          const Icon = tab.icon;
          const isActive = view === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={isActive}
              onClick={() => onViewChange(tab.id)}
              className={`group flex flex-col items-start gap-1.5 rounded-xl border px-3.5 py-2.5 text-left transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/50 ${
                isActive
                  ? 'border-primary bg-primary/10 ring-1 ring-primary/30'
                  : 'border-border/70 bg-muted/20 hover:border-border hover:bg-muted/40'
              }`}
            >
              <div className="flex w-full items-center justify-between gap-2">
                <span className="inline-flex min-w-0 items-center gap-2 text-sm font-semibold text-foreground">
                  <Icon
                    className={`h-4 w-4 shrink-0 ${
                      isActive
                        ? 'text-primary'
                        : 'text-muted-foreground group-hover:text-foreground'
                    }`}
                  />
                  <span className="truncate">{tab.label}</span>
                </span>
                <span
                  className={`inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold ${tab.badgeClassName}`}
                >
                  {tab.badgeText}
                </span>
              </div>
              <span className="text-xs text-muted-foreground">
                {tab.description}
              </span>
            </button>
          );
        })}
      </div>

      {view !== 'access' ? (
        <div className="mt-5 flex flex-col gap-2 border-t border-border/60 pt-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="relative w-full sm:max-w-xs">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
            <input
              type="text"
              placeholder="Search by email or name"
              value={search}
              onChange={(event) => onSearchChange(event.target.value)}
              className="field-input w-full pl-8 pr-8"
            />
            {isFiltering ? (
              <button
                type="button"
                aria-label="Clear search"
                onClick={() => onSearchChange('')}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:text-foreground"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            ) : null}
          </div>
          {isFiltering && filteredCount != null && totalCount != null ? (
            <span className="text-xs text-muted-foreground">
              Showing {filteredCount} of {totalCount}
            </span>
          ) : null}
        </div>
      ) : (
        <div className="mt-5 border-t border-border/60 pt-4" />
      )}
    </>
  );
}
