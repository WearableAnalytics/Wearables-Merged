import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Clock,
  Pencil,
  Plus,
  Search,
  Shield,
  Trash2,
  UserCheck,
  Users,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import {
  defaultApi,
  type AccessGroupItem,
  type AccessPolicyMode,
  type PatientGrantItem,
} from '@/api/defaultApi';
import { StatusCallout } from '@/components/custom/StatusCallout';
import { Button } from '@/components/ui/button';
import type { AdminUser } from './types';

export type PatientOption = {
  id: string;
  label: string;
};

export type AdminAccessApiAdapter = Pick<
  typeof defaultApi,
  | 'getAccessPolicy'
  | 'updateAccessPolicy'
  | 'listAccessGroups'
  | 'createAccessGroup'
  | 'updateAccessGroup'
  | 'deleteAccessGroup'
  | 'addAccessGroupMember'
  | 'removeAccessGroupMember'
  | 'addAccessGroupPatient'
  | 'removeAccessGroupPatient'
  | 'listPatientGrants'
  | 'createPatientGrant'
  | 'revokePatientGrant'
> & {
  patientsGet?: typeof defaultApi.patientsGet;
};

export type AdminAccessManagementViewProps = {
  approvedUsers: AdminUser[];
  apiAdapter?: AdminAccessApiAdapter;
  initialPatients?: PatientOption[];
  onSummaryChange?: (summary: {
    policyMode: AccessPolicyMode;
    groupCount: number;
  }) => void;
};

type RoleBadgeMeta = {
  label: 'Admin' | 'Practitioner' | 'Researcher' | 'Practitioner + Researcher';
  className: string;
};

function getRoleBadgeMeta(user: AdminUser): RoleBadgeMeta {
  if (user.isAdmin) {
    return {
      label: 'Admin',
      className:
        'border-primary/40 bg-primary/15 text-primary',
    };
  }
  const roles = new Set(user.roles ?? []);
  const hasPractitioner = roles.has('practitioner');
  const hasResearcher = roles.has('researcher');

  if (hasPractitioner && hasResearcher) {
    return {
      label: 'Practitioner + Researcher',
      className:
        'border-sky-500/35 bg-sky-500/12 text-sky-700 dark:text-sky-300',
    };
  }
  if (hasResearcher) {
    return {
      label: 'Researcher',
      className:
        'border-violet-500/35 bg-violet-500/12 text-violet-700 dark:text-violet-300',
    };
  }
  return {
    label: 'Practitioner',
    className:
      'border-emerald-500/35 bg-emerald-500/12 text-emerald-700 dark:text-emerald-300',
  };
}

function formatDate(value?: string | null): string {
  if (!value) return 'Never';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleDateString('en-GB', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
  });
}

function isGrantExpired(expiresAt?: string | null): boolean {
  if (!expiresAt) return false;
  const ts = new Date(expiresAt).getTime();
  return !Number.isNaN(ts) && ts <= Date.now();
}

function getTodayIsoDate(): string {
  const now = new Date();
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

type ComboboxOption = {
  value: string;
  label: string;
  sublabel?: string;
  badge?: string;
  searchText?: string;
};

type SearchableSelectProps = {
  options: ComboboxOption[];
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  emptyText?: string;
  ariaLabel: string;
  disabled?: boolean;
  className?: string;
};

function SearchableSelect({
  options,
  value,
  onChange,
  placeholder,
  emptyText = 'No options available',
  ariaLabel,
  disabled = false,
  className,
}: SearchableSelectProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);

  const selectedOption = useMemo(
    () => options.find((opt) => opt.value === value) ?? null,
    [options, value],
  );

  const filteredOptions = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return options;
    return options.filter((opt) => {
      const haystack =
        `${opt.label} ${opt.sublabel ?? ''} ${opt.badge ?? ''} ${opt.value} ${opt.searchText ?? ''}`.toLowerCase();
      return haystack.includes(q);
    });
  }, [options, query]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query, open]);

  useEffect(() => {
    if (!open) return;
    const handlePointerDown = (event: MouseEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(event.target as Node)
      ) {
        setOpen(false);
        setQuery('');
      }
    };
    document.addEventListener('mousedown', handlePointerDown);
    return () => document.removeEventListener('mousedown', handlePointerDown);
  }, [open]);

  const selectOption = (opt: ComboboxOption) => {
    onChange(opt.value);
    setQuery('');
    setOpen(false);
  };

  const handleClear = (event: React.MouseEvent) => {
    event.preventDefault();
    event.stopPropagation();
    onChange('');
    setQuery('');
    inputRef.current?.focus();
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Escape') {
      if (open) {
        event.preventDefault();
        setOpen(false);
        setQuery('');
      }
      return;
    }
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      if (!open) {
        setOpen(true);
        return;
      }
      if (filteredOptions.length > 0) {
        setActiveIndex((idx) => (idx + 1) % filteredOptions.length);
      }
      return;
    }
    if (event.key === 'ArrowUp') {
      event.preventDefault();
      if (!open) {
        setOpen(true);
        return;
      }
      if (filteredOptions.length > 0) {
        setActiveIndex(
          (idx) => (idx - 1 + filteredOptions.length) % filteredOptions.length,
        );
      }
      return;
    }
    if (event.key === 'Enter' && open) {
      if (filteredOptions.length > 0) {
        event.preventDefault();
        const chosen = filteredOptions[activeIndex] ?? filteredOptions[0];
        if (chosen) {
          selectOption(chosen);
        }
      }
    }
  };

  return (
    <div ref={containerRef} className={`relative ${className ?? ''}`}>
      <div className="relative flex items-center">
        <Search className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-muted-foreground" />
        <input
          ref={inputRef}
          type="text"
          role="combobox"
          aria-expanded={open}
          aria-autocomplete="list"
          aria-label={ariaLabel}
          disabled={disabled}
          value={open ? query : (selectedOption?.label ?? '')}
          placeholder={
            open && selectedOption ? selectedOption.label : placeholder
          }
          onFocus={() => {
            setOpen(true);
          }}
          onClick={() => {
            if (!open) setOpen(true);
          }}
          onChange={(event) => {
            setQuery(event.target.value);
            if (!open) setOpen(true);
          }}
          onKeyDown={handleKeyDown}
          className="field-input w-full pl-8 pr-12 text-xs"
        />
        <div className="absolute right-2 flex items-center gap-1">
          {value || query ? (
            <button
              type="button"
              tabIndex={-1}
              aria-label={`Clear ${ariaLabel}`}
              onMouseDown={(event) => event.preventDefault()}
              onClick={handleClear}
              className="rounded p-0.5 text-muted-foreground hover:text-foreground"
            >
              <X className="h-3 w-3" />
            </button>
          ) : null}
          <button
            type="button"
            tabIndex={-1}
            aria-label={`Toggle ${ariaLabel}`}
            disabled={disabled}
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => {
              setOpen((prev) => {
                const next = !prev;
                if (next) {
                  inputRef.current?.focus();
                } else {
                  setQuery('');
                }
                return next;
              });
            }}
            className="rounded p-0.5 text-muted-foreground hover:text-foreground"
          >
            <ChevronDown
              className={`h-3.5 w-3.5 transition-transform ${open ? 'rotate-180' : ''}`}
            />
          </button>
        </div>
      </div>

      {open ? (
        <div
          role="listbox"
          className="absolute left-0 right-0 z-30 mt-1 max-h-56 overflow-y-auto rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-lg"
        >
          {options.length === 0 ? (
            <div className="px-2.5 py-2 text-xs text-muted-foreground">
              {emptyText}
            </div>
          ) : filteredOptions.length === 0 ? (
            <div className="px-2.5 py-2 text-xs text-muted-foreground">
              No matches found
            </div>
          ) : (
            filteredOptions.map((opt, idx) => {
              const isSelected = opt.value === value;
              const isActive = idx === activeIndex;
              return (
                <button
                  key={opt.value}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  onMouseDown={(event) => event.preventDefault()}
                  onMouseEnter={() => setActiveIndex(idx)}
                  onClick={() => selectOption(opt)}
                  className={`flex w-full items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-xs transition ${
                    isActive
                      ? 'bg-accent text-accent-foreground'
                      : 'hover:bg-accent/60'
                  }`}
                >
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium">{opt.label}</div>
                    {opt.sublabel ? (
                      <div className="truncate text-[11px] text-muted-foreground">
                        {opt.sublabel}
                      </div>
                    ) : null}
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    {opt.badge ? (
                      <span className="rounded-full border border-border/70 bg-muted/50 px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground">
                        {opt.badge}
                      </span>
                    ) : null}
                    {isSelected ? (
                      <Check className="h-3.5 w-3.5 text-primary" />
                    ) : null}
                  </div>
                </button>
              );
            })
          )}
        </div>
      ) : null}
    </div>
  );
}

function toUserComboboxOption(user: AdminUser): ComboboxOption {
  const roleLabel = getRoleBadgeMeta(user).label;
  return {
    value: user.id,
    label: user.name || user.email,
    sublabel: user.name ? user.email : undefined,
    badge: user.isAdmin ? 'Admin - unrestricted' : roleLabel,
    searchText: `${user.name ?? ''} ${user.email ?? ''} ${roleLabel} ${user.isAdmin ? 'admin unrestricted' : ''}`,
  };
}

function toPatientComboboxOption(patient: PatientOption): ComboboxOption {
  return {
    value: patient.id,
    label: patient.label,
    searchText: `${patient.label} ${patient.id}`,
  };
}

export function AdminAccessManagementView({
  approvedUsers,
  apiAdapter,
  initialPatients,
  onSummaryChange,
}: AdminAccessManagementViewProps) {
  const api = apiAdapter ?? defaultApi;
  const onSummaryChangeRef = useRef(onSummaryChange);
  useEffect(() => {
    onSummaryChangeRef.current = onSummaryChange;
  }, [onSummaryChange]);

  const [policyMode, setPolicyMode] = useState<AccessPolicyMode>('approved_staff');
  const [groups, setGroups] = useState<AccessGroupItem[]>([]);
  const [grants, setGrants] = useState<PatientGrantItem[]>([]);
  const [patients, setPatients] = useState<PatientOption[]>(() =>
    initialPatients
      ? [...initialPatients].sort((a, b) => a.label.localeCompare(b.label))
      : [],
  );
  const [loading, setLoading] = useState(true);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [patientsWarning, setPatientsWarning] = useState<string | null>(null);

  const [showPolicyPicker, setShowPolicyPicker] = useState(false);
  const [pendingPolicyTarget, setPendingPolicyTarget] =
    useState<AccessPolicyMode | null>(null);
  const [confirmDeleteGroupId, setConfirmDeleteGroupId] = useState<string | null>(
    null,
  );

  const [overviewSearch, setOverviewSearch] = useState('');
  const [roleFilter, setRoleFilter] = useState<
    'all' | 'admin' | 'practitioner' | 'researcher'
  >('all');
  const [onlyZeroAccess, setOnlyZeroAccess] = useState(false);
  const [expandedOverviewCells, setExpandedOverviewCells] = useState<
    Record<string, boolean>
  >({});

  const [groupSearch, setGroupSearch] = useState('');
  const [expandedGroupIds, setExpandedGroupIds] = useState<Record<string, boolean>>({});
  const [groupItemFilter, setGroupItemFilter] = useState<Record<string, string>>({});
  const [groupChipsExpanded, setGroupChipsExpanded] = useState<Record<string, boolean>>({});
  const [groupPickerOpen, setGroupPickerOpen] = useState<Record<string, boolean>>({});

  const [showCreateGroupForm, setShowCreateGroupForm] = useState(false);
  const [newGroupName, setNewGroupName] = useState('');
  const [newGroupDescription, setNewGroupDescription] = useState('');
  const [editingGroupId, setEditingGroupId] = useState<string | null>(null);
  const [editGroupName, setEditGroupName] = useState('');
  const [editGroupDescription, setEditGroupDescription] = useState('');
  const [groupMemberPick, setGroupMemberPick] = useState<Record<string, string>>({});
  const [groupPatientPick, setGroupPatientPick] = useState<Record<string, string>>({});

  const [showCreateGrantForm, setShowCreateGrantForm] = useState(false);
  const [grantSearch, setGrantSearch] = useState('');
  const [grantUserId, setGrantUserId] = useState('');
  const [grantPatientId, setGrantPatientId] = useState('');
  const [grantExpiresDate, setGrantExpiresDate] = useState('');

  const loadAll = useCallback(
    async (silent = false) => {
      if (!silent) {
        setLoading(true);
      }
      setError(null);
      try {
        const patientPromise = initialPatients
          ? Promise.resolve<{ ok: true; items: null } | { ok: false; message: string }>({
              ok: true,
              items: null,
            })
          : api.patientsGet
            ? api
                .patientsGet()
                .then((items) => ({ ok: true as const, items }))
                .catch((err: unknown) => ({
                  ok: false as const,
                  message:
                    err instanceof Error
                      ? err.message
                      : 'Unable to load patients.',
                }))
            : Promise.resolve({ ok: true as const, items: [] });

        const [policyRes, groupsRes, grantsRes, patientResult] = await Promise.all([
          api.getAccessPolicy(),
          api.listAccessGroups(),
          api.listPatientGrants(),
          patientPromise,
        ]);

        setPolicyMode(policyRes.mode);
        setGroups(groupsRes.groups);
        setGrants(grantsRes.grants);

        if (initialPatients) {
          setPatientsWarning(null);
          setPatients(
            [...initialPatients].sort((a, b) => a.label.localeCompare(b.label)),
          );
        } else if (!patientResult.ok) {
          setPatientsWarning(
            `Unable to load patients for assignment pickers (${patientResult.message}). Existing groups and direct access entries are still shown.`,
          );
        } else if (patientResult.items !== null) {
          setPatientsWarning(null);
          const opts: PatientOption[] = (patientResult.items ?? [])
            .map((p) => {
              const full = [p.firstName, p.lastName].filter(Boolean).join(' ').trim();
              return {
                id: p.patientId,
                label: full ? `${full} (${p.patientId.slice(0, 8)})` : p.patientId,
              };
            })
            .sort((a, b) => a.label.localeCompare(b.label));
          setPatients(opts);
        }
      } catch (err) {
        setError(
          err instanceof Error ? err.message : 'Unable to load access settings.',
        );
      } finally {
        if (!silent) {
          setLoading(false);
        }
      }
    },
    [api, initialPatients],
  );

  useEffect(() => {
    void loadAll(false);
  }, [loadAll]);

  useEffect(() => {
    if (!loading) {
      onSummaryChangeRef.current?.({
        policyMode,
        groupCount: groups.length,
      });
    }
  }, [loading, policyMode, groups.length]);

  const staffUsers = useMemo(() => {
    const roleRank = (u: AdminUser): number => {
      if (u.isAdmin) return 0;
      const roles = new Set(u.roles ?? []);
      const hasP = roles.has('practitioner');
      const hasR = roles.has('researcher');
      if (hasP && !hasR) return 1;
      if (hasP && hasR) return 2;
      if (hasR) return 3;
      return 1;
    };
    return [...approvedUsers].sort((a, b) => {
      const diff = roleRank(a) - roleRank(b);
      if (diff !== 0) return diff;
      return (a.name || a.email || '').localeCompare(b.name || b.email || '');
    });
  }, [approvedUsers]);

  const userPickerOptions = useMemo(
    () => staffUsers.map(toUserComboboxOption),
    [staffUsers],
  );

  const patientPickerOptions = useMemo(
    () => patients.map(toPatientComboboxOption),
    [patients],
  );

  // Build effective per-user access rows from current policy, groups, and direct grants
  const effectiveUserRows = useMemo(() => {
    return staffUsers.map((user) => {
      const roleBadge = getRoleBadgeMeta(user);
      const userGroups = groups.filter((group) =>
        group.members.some((m) => m.user_id === user.id),
      );
      const userDirectGrants = grants.filter((g) => g.user_id === user.id);

      const effectivePatientsMap = new Map<string, string>();
      for (const group of userGroups) {
        for (const p of group.patients) {
          effectivePatientsMap.set(p.patient_id, p.name);
        }
      }
      for (const grant of userDirectGrants) {
        if (!isGrantExpired(grant.expires_at)) {
          effectivePatientsMap.set(grant.patient_id, grant.patient_name);
        }
      }

      const effectivePatientNames = Array.from(effectivePatientsMap.values()).sort(
        (a, b) => a.localeCompare(b),
      );
      const effectiveCount = effectivePatientsMap.size;
      const isUnrestricted = Boolean(user.isAdmin) || policyMode === 'approved_staff';
      const hasZeroAssignedNonAdmin = !user.isAdmin && effectiveCount === 0;
      const hasZeroAccessInRestrictedMode =
        policyMode === 'patient_grants' && hasZeroAssignedNonAdmin;

      return {
        user,
        roleBadge,
        userGroups,
        userDirectGrants,
        effectivePatientNames,
        effectiveCount,
        isUnrestricted,
        hasZeroAssignedNonAdmin,
        hasZeroAccessInRestrictedMode,
      };
    });
  }, [staffUsers, groups, grants, policyMode]);

  const zeroAssignedNonAdminCount = useMemo(
    () =>
      effectiveUserRows.filter((row) => row.hasZeroAssignedNonAdmin).length,
    [effectiveUserRows],
  );

  const zeroAccessCount = useMemo(
    () =>
      effectiveUserRows.filter((row) => row.hasZeroAccessInRestrictedMode).length,
    [effectiveUserRows],
  );

  useEffect(() => {
    if ((policyMode !== 'patient_grants' || zeroAccessCount === 0) && onlyZeroAccess) {
      setOnlyZeroAccess(false);
    }
  }, [policyMode, zeroAccessCount, onlyZeroAccess]);

  const filteredEffectiveRows = useMemo(() => {
    const query = overviewSearch.trim().toLowerCase();
    return effectiveUserRows.filter((row) => {
      if (roleFilter === 'admin' && !row.user.isAdmin) return false;
      if (roleFilter === 'practitioner') {
        const roles = new Set(row.user.roles ?? []);
        if (row.user.isAdmin || (!roles.has('practitioner') && roles.has('researcher'))) {
          return false;
        }
      }
      if (roleFilter === 'researcher') {
        const roles = new Set(row.user.roles ?? []);
        if (row.user.isAdmin || !roles.has('researcher')) return false;
      }
      if (onlyZeroAccess && !row.hasZeroAccessInRestrictedMode) {
        return false;
      }
      if (!query) return true;

      const userMatch =
        (row.user.email ?? '').toLowerCase().includes(query) ||
        (row.user.name ?? '').toLowerCase().includes(query) ||
        row.roleBadge.label.toLowerCase().includes(query);
      if (userMatch) return true;

      const groupMatch = row.userGroups.some(
        (group) =>
          group.name.toLowerCase().includes(query) ||
          group.patients.some(
            (p) =>
              p.name.toLowerCase().includes(query) ||
              p.patient_id.toLowerCase().includes(query),
          ),
      );
      if (groupMatch) return true;

      const directGrantMatch = row.userDirectGrants.some(
        (grant) =>
          grant.patient_name.toLowerCase().includes(query) ||
          grant.patient_id.toLowerCase().includes(query),
      );
      return directGrantMatch;
    });
  }, [effectiveUserRows, overviewSearch, roleFilter, onlyZeroAccess]);

  const nonAdminUserCount = useMemo(
    () => staffUsers.filter((u) => !u.isAdmin).length,
    [staffUsers],
  );

  const filteredGroups = useMemo(() => {
    const query = groupSearch.trim().toLowerCase();
    if (!query) return groups;
    return groups.filter((group) => {
      if (
        group.name.toLowerCase().includes(query) ||
        (group.description ?? '').toLowerCase().includes(query)
      ) {
        return true;
      }
      if (
        group.members.some(
          (m) =>
            (m.name ?? '').toLowerCase().includes(query) ||
            (m.email ?? '').toLowerCase().includes(query),
        )
      ) {
        return true;
      }
      return group.patients.some(
        (p) =>
          p.name.toLowerCase().includes(query) ||
          p.patient_id.toLowerCase().includes(query),
      );
    });
  }, [groups, groupSearch]);

  const filteredGrants = useMemo(() => {
    const query = grantSearch.trim().toLowerCase();
    if (!query) return grants;
    return grants.filter(
      (g) =>
        (g.user_name ?? '').toLowerCase().includes(query) ||
        (g.user_email ?? '').toLowerCase().includes(query) ||
        g.patient_name.toLowerCase().includes(query) ||
        g.patient_id.toLowerCase().includes(query),
    );
  }, [grants, grantSearch]);

  const allVisibleGroupsExpanded =
    filteredGroups.length > 0 &&
    filteredGroups.every((g) => Boolean(expandedGroupIds[g.id]));

  const toggleGroupExpanded = (groupId: string) => {
    setExpandedGroupIds((prev) => ({ ...prev, [groupId]: !prev[groupId] }));
  };

  const toggleAllGroupsExpanded = () => {
    const nextValue = !allVisibleGroupsExpanded;
    setExpandedGroupIds((prev) => {
      const next = { ...prev };
      for (const g of filteredGroups) {
        next[g.id] = nextValue;
      }
      return next;
    });
  };

  const todayIso = getTodayIsoDate();

  const handlePolicyClick = (mode: AccessPolicyMode) => {
    if (mode === policyMode) {
      setPendingPolicyTarget(null);
      return;
    }
    setPendingPolicyTarget(mode);
  };

  const handlePolicyChange = async (mode: AccessPolicyMode) => {
    if (mode === policyMode) return;
    setBusyKey('policy');
    setError(null);
    try {
      const res = await api.updateAccessPolicy(mode);
      setPolicyMode(res.mode);
      setPendingPolicyTarget(null);
      setShowPolicyPicker(false);
      toast.success(
        res.mode === 'patient_grants'
          ? 'Switched to groups & direct access mode'
          : 'Switched to unrestricted approved users mode',
      );
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to update access policy.',
      );
    } finally {
      setBusyKey(null);
    }
  };

  const handleCreateGroup = async (event: React.FormEvent) => {
    event.preventDefault();
    const name = newGroupName.trim();
    if (!name) return;
    setBusyKey('create-group');
    setError(null);
    try {
      const created = await api.createAccessGroup(name, newGroupDescription.trim());
      setNewGroupName('');
      setNewGroupDescription('');
      setShowCreateGroupForm(false);
      if (created?.id) {
        setExpandedGroupIds((prev) => ({ ...prev, [created.id]: true }));
      }
      toast.success(`Group "${name}" created`);
      await loadAll(true);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to create access group.',
      );
    } finally {
      setBusyKey(null);
    }
  };

  const startEditGroup = (group: AccessGroupItem) => {
    setEditingGroupId(group.id);
    setEditGroupName(group.name);
    setEditGroupDescription(group.description ?? '');
  };

  const cancelEditGroup = () => {
    setEditingGroupId(null);
    setEditGroupName('');
    setEditGroupDescription('');
  };

  const handleSaveGroupEdit = async (
    event: React.FormEvent,
    groupId: string,
  ) => {
    event.preventDefault();
    const name = editGroupName.trim();
    if (!name) return;
    setBusyKey(`edit-group:${groupId}`);
    setError(null);
    try {
      await api.updateAccessGroup(groupId, {
        name,
        description: editGroupDescription.trim(),
      });
      cancelEditGroup();
      toast.success(`Group "${name}" updated`);
      await loadAll(true);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to update access group.',
      );
    } finally {
      setBusyKey(null);
    }
  };

  const handleDeleteGroup = async (group: AccessGroupItem) => {
    setBusyKey(`delete-group:${group.id}`);
    setError(null);
    try {
      await api.deleteAccessGroup(group.id);
      if (editingGroupId === group.id) {
        cancelEditGroup();
      }
      if (confirmDeleteGroupId === group.id) {
        setConfirmDeleteGroupId(null);
      }
      toast.success(`Group "${group.name}" deleted`);
      await loadAll(true);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to delete access group.',
      );
    } finally {
      setBusyKey(null);
    }
  };

  const handleAddGroupMember = async (groupId: string) => {
    const userId = groupMemberPick[groupId];
    if (!userId) return;
    setBusyKey(`add-member:${groupId}`);
    setError(null);
    try {
      await api.addAccessGroupMember(groupId, userId);
      setGroupMemberPick((prev) => ({ ...prev, [groupId]: '' }));
      await loadAll(true);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to add group member.',
      );
    } finally {
      setBusyKey(null);
    }
  };

  const handleRemoveGroupMember = async (groupId: string, userId: string) => {
    setBusyKey(`rm-member:${groupId}:${userId}`);
    setError(null);
    try {
      await api.removeAccessGroupMember(groupId, userId);
      await loadAll(true);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to remove group member.',
      );
    } finally {
      setBusyKey(null);
    }
  };

  const handleAddGroupPatient = async (groupId: string) => {
    const patientId = groupPatientPick[groupId];
    if (!patientId) return;
    setBusyKey(`add-patient:${groupId}`);
    setError(null);
    try {
      await api.addAccessGroupPatient(groupId, patientId);
      setGroupPatientPick((prev) => ({ ...prev, [groupId]: '' }));
      await loadAll(true);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to assign patient to group.',
      );
    } finally {
      setBusyKey(null);
    }
  };

  const handleRemoveGroupPatient = async (groupId: string, patientId: string) => {
    setBusyKey(`rm-patient:${groupId}:${patientId}`);
    setError(null);
    try {
      await api.removeAccessGroupPatient(groupId, patientId);
      await loadAll(true);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to remove patient from group.',
      );
    } finally {
      setBusyKey(null);
    }
  };

  const handleCreateGrant = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!grantUserId || !grantPatientId) return;
    setBusyKey('create-grant');
    setError(null);
    try {
      const expiresAt = grantExpiresDate
        ? new Date(`${grantExpiresDate}T23:59:59Z`).toISOString()
        : null;
      await api.createPatientGrant(grantUserId, grantPatientId, expiresAt);
      setGrantUserId('');
      setGrantPatientId('');
      setGrantExpiresDate('');
      setShowCreateGrantForm(false);
      toast.success('Direct patient access saved');
      await loadAll(true);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to save direct patient access.',
      );
    } finally {
      setBusyKey(null);
    }
  };

  const handleRevokeGrant = async (userId: string, patientId: string) => {
    setBusyKey(`revoke:${userId}:${patientId}`);
    setError(null);
    try {
      await api.revokePatientGrant(userId, patientId);
      toast.success('Direct patient access revoked');
      await loadAll(true);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to revoke direct patient access.',
      );
    } finally {
      setBusyKey(null);
    }
  };

  if (loading) {
    return (
      <div className="surface-subtle mt-4 px-3 py-3 font-semibold text-foreground">
        Loading access settings…
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {error ? <StatusCallout tone="error" message={error} /> : null}
      {patientsWarning ? (
        <StatusCallout tone="warning" message={patientsWarning} />
      ) : null}

      {/* Section 1: Global access policy */}
      <div className="rounded-xl border border-border/70 bg-muted/20 p-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <Shield className="h-4 w-4 shrink-0 text-primary" />
              <h3 className="text-sm font-semibold text-foreground">
                Patient access policy
              </h3>
              {policyMode === 'patient_grants' ? (
                <span className="inline-flex items-center rounded-full border border-sky-500/35 bg-sky-500/15 px-2 py-0.5 text-[11px] font-semibold text-sky-700 dark:text-sky-300">
                  Groups &amp; direct access
                </span>
              ) : (
                <span className="inline-flex items-center rounded-full border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 dark:text-emerald-300">
                  All approved users (unrestricted)
                </span>
              )}
            </div>
            <p className="mt-1 text-xs text-muted-foreground">
              {policyMode === 'patient_grants'
                ? 'Non-admin users only see patients assigned directly or via a shared group (e.g. ICU). Admins always keep full access.'
                : 'Every approved user (practitioners and researchers) can access all patients across web dashboards, Grafana, APIs and exports.'}
            </p>
          </div>
          <Button
            size="sm"
            variant="outline"
            disabled={busyKey === 'policy'}
            className="shrink-0 self-start sm:self-center"
            onClick={() => {
              setShowPolicyPicker((prev) => {
                const next = !prev;
                if (!next) setPendingPolicyTarget(null);
                return next;
              });
            }}
          >
            {showPolicyPicker ? 'Close' : 'Change policy'}
          </Button>
        </div>

        {showPolicyPicker ? (
          <div className="mt-3 border-t border-border/60 pt-3">
            <div className="grid gap-3 md:grid-cols-2">
              <button
                type="button"
                disabled={busyKey === 'policy'}
                onClick={() => handlePolicyClick('patient_grants')}
                className={`rounded-lg border p-3 text-left transition ${
                  policyMode === 'patient_grants'
                    ? 'border-primary bg-primary/10'
                    : pendingPolicyTarget === 'patient_grants'
                      ? 'border-amber-500/60 bg-amber-500/10'
                      : 'border-border/70 bg-background/60 hover:border-border'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-semibold text-foreground">
                    Groups &amp; direct access
                  </span>
                  {policyMode === 'patient_grants' ? (
                    <span className="rounded-full bg-primary/20 px-2 py-0.5 text-[11px] font-semibold text-primary">
                      Active
                    </span>
                  ) : null}
                </div>
                <p className="mt-1 text-xs text-muted-foreground">
                  Non-admin users only see patients assigned directly or via a shared group (e.g. ICU). Admins always keep full access.
                </p>
              </button>

              <button
                type="button"
                disabled={busyKey === 'policy'}
                onClick={() => handlePolicyClick('approved_staff')}
                className={`rounded-lg border p-3 text-left transition ${
                  policyMode === 'approved_staff'
                    ? 'border-primary bg-primary/10'
                    : pendingPolicyTarget === 'approved_staff'
                      ? 'border-destructive/60 bg-destructive/10'
                      : 'border-border/70 bg-background/60 hover:border-border'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-semibold text-foreground">
                    All approved users (unrestricted)
                  </span>
                  {policyMode === 'approved_staff' ? (
                    <span className="rounded-full bg-primary/20 px-2 py-0.5 text-[11px] font-semibold text-primary">
                      Active
                    </span>
                  ) : null}
                </div>
                <p className="mt-1 text-xs text-muted-foreground">
                  Every approved user (practitioners and researchers) can access all patients across web dashboards, Grafana, APIs and exports.
                </p>
              </button>
            </div>

            {pendingPolicyTarget === 'patient_grants' &&
            policyMode !== 'patient_grants' ? (
              <div className="mt-3 flex flex-col gap-2.5 rounded-lg border border-amber-500/45 bg-amber-500/10 p-3 text-xs sm:flex-row sm:items-center sm:justify-between">
                <div className="flex items-start gap-2 text-amber-800 dark:text-amber-200">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>
                    {zeroAssignedNonAdminCount > 0 ? (
                      <>
                        Switching to <strong>Groups &amp; direct access</strong> will immediately leave{' '}
                        <strong>
                          {zeroAssignedNonAdminCount}{' '}
                          {zeroAssignedNonAdminCount === 1
                            ? 'approved non-admin user'
                            : 'approved non-admin users'}
                        </strong>{' '}
                        with 0 accessible patients until assigned via a group or direct access.
                      </>
                    ) : (
                      <>
                        Confirm switching to <strong>Groups &amp; direct access</strong>? Non-admin users will only see patients assigned via groups or direct access.
                      </>
                    )}
                  </span>
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  <Button
                    size="sm"
                    disabled={busyKey === 'policy'}
                    onClick={() => void handlePolicyChange('patient_grants')}
                  >
                    Confirm switch
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busyKey === 'policy'}
                    onClick={() => setPendingPolicyTarget(null)}
                  >
                    Cancel
                  </Button>
                </div>
              </div>
            ) : null}

            {pendingPolicyTarget === 'approved_staff' &&
            policyMode !== 'approved_staff' ? (
              <div className="mt-3 flex flex-col gap-2.5 rounded-lg border border-destructive/50 bg-destructive/10 p-3 text-xs sm:flex-row sm:items-center sm:justify-between">
                <div className="flex items-start gap-2 text-destructive dark:text-rose-200">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>
                    Switching to <strong>All approved users (unrestricted)</strong> will immediately grant{' '}
                    <strong>
                      all {nonAdminUserCount}{' '}
                      {nonAdminUserCount === 1
                        ? 'approved non-admin user'
                        : 'approved non-admin users'}
                    </strong>{' '}
                    access to every patient across web dashboards, Grafana, APIs and exports.
                  </span>
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  <Button
                    size="sm"
                    variant="destructive"
                    disabled={busyKey === 'policy'}
                    onClick={() => void handlePolicyChange('approved_staff')}
                  >
                    Confirm unrestricted access
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busyKey === 'policy'}
                    onClick={() => setPendingPolicyTarget(null)}
                  >
                    Cancel
                  </Button>
                </div>
              </div>
            ) : null}
          </div>
        ) : null}
      </div>

      {/* Section 2: Effective access by user */}
      <div className="rounded-xl border border-border/70 bg-muted/20 p-4">
        <div className="mb-3 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <div className="flex items-center gap-2">
              <UserCheck className="h-4 w-4 text-primary" />
              <h3 className="text-sm font-semibold text-foreground">
                Effective access by user ({filteredEffectiveRows.length}/{staffUsers.length})
              </h3>
            </div>
            <p className="mt-0.5 text-xs text-muted-foreground">
              Live summary of what each approved user can access based on policy, groups and direct patient access.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {policyMode === 'patient_grants' && zeroAccessCount > 0 ? (
              <button
                type="button"
                onClick={() => setOnlyZeroAccess((prev) => !prev)}
                className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                  onlyZeroAccess
                    ? 'border-amber-500/60 bg-amber-500/20 text-amber-800 dark:text-amber-200'
                    : 'border-amber-500/35 bg-amber-500/10 text-amber-700 hover:bg-amber-500/15 dark:text-amber-300'
                }`}
              >
                <AlertTriangle className="h-3.5 w-3.5" />
                {zeroAccessCount} with 0 patients
              </button>
            ) : null}

            <div className="relative w-full sm:w-64">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
              <input
                type="search"
                value={overviewSearch}
                onChange={(e) => setOverviewSearch(e.target.value)}
                placeholder="Filter user, group or patient…"
                aria-label="Filter effective access by user, group or patient"
                className="field-input w-full pl-8 text-xs"
              />
            </div>
          </div>
        </div>

        <div className="mb-3 flex flex-wrap items-center gap-1.5">
          {(
            [
              { id: 'all', label: 'All roles' },
              { id: 'admin', label: 'Admin' },
              { id: 'practitioner', label: 'Practitioner' },
              { id: 'researcher', label: 'Researcher' },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setRoleFilter(item.id)}
              className={`rounded-full border px-2.5 py-1 text-[11px] font-medium transition ${
                roleFilter === item.id
                  ? 'border-primary bg-primary/15 text-primary'
                  : 'border-border/70 bg-background/60 text-muted-foreground hover:text-foreground'
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>

        {staffUsers.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border/70 px-3 py-4 text-xs text-muted-foreground">
            No approved users found.
          </div>
        ) : filteredEffectiveRows.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border/70 px-3 py-4 text-xs text-muted-foreground">
            No approved users match this filter.
          </div>
        ) : (
          <div className="max-h-[420px] overflow-auto rounded-lg border border-border/70 bg-background/70">
            <table className="w-full text-left text-xs">
              <thead className="sticky top-0 z-10 bg-card/95 backdrop-blur">
                <tr className="border-b border-border/70 text-muted-foreground">
                  <th className="px-3 py-2.5 font-semibold">User</th>
                  <th className="px-3 py-2.5 font-semibold">Role</th>
                  <th className="px-3 py-2.5 font-semibold">Effective access</th>
                  <th className="px-3 py-2.5 font-semibold">Groups</th>
                  <th className="px-3 py-2.5 font-semibold">Direct access</th>
                </tr>
              </thead>
              <tbody>
                {filteredEffectiveRows.map(
                  ({
                    user,
                    roleBadge,
                    userGroups,
                    userDirectGrants,
                    effectivePatientNames,
                    effectiveCount,
                    hasZeroAccessInRestrictedMode,
                  }) => {
                    const groupsCellKey = `groups:${user.id}`;
                    const grantsCellKey = `grants:${user.id}`;
                    const groupsExpanded = Boolean(
                      expandedOverviewCells[groupsCellKey],
                    );
                    const grantsExpanded = Boolean(
                      expandedOverviewCells[grantsCellKey],
                    );
                    const visibleUserGroups = groupsExpanded
                      ? userGroups
                      : userGroups.slice(0, 3);
                    const hiddenGroupsCount =
                      userGroups.length - visibleUserGroups.length;
                    const visibleUserGrants = grantsExpanded
                      ? userDirectGrants
                      : userDirectGrants.slice(0, 3);
                    const hiddenGrantsCount =
                      userDirectGrants.length - visibleUserGrants.length;

                    return (
                      <tr
                        key={user.id}
                        className="border-b border-border/40 align-top last:border-b-0"
                      >
                        <td className="px-3 py-2.5">
                          <div className="font-medium text-foreground">
                            {user.name || user.email}
                          </div>
                          {user.name ? (
                            <div className="text-[11px] text-muted-foreground">
                              {user.email}
                            </div>
                          ) : null}
                        </td>

                        <td className="px-3 py-2.5">
                          <span
                            className={`inline-flex whitespace-nowrap rounded-full border px-2 py-0.5 text-[11px] font-semibold ${roleBadge.className}`}
                          >
                            {roleBadge.label}
                          </span>
                        </td>

                        <td className="px-3 py-2.5">
                          {user.isAdmin ? (
                            <span className="inline-flex whitespace-nowrap rounded-full border border-primary/35 bg-primary/12 px-2 py-0.5 text-[11px] font-semibold text-primary">
                              All patients (Admin)
                            </span>
                          ) : policyMode === 'approved_staff' ? (
                            <span className="inline-flex whitespace-nowrap rounded-full border border-border/70 bg-muted/50 px-2 py-0.5 text-[11px] font-medium text-foreground">
                              All patients (unrestricted policy)
                            </span>
                          ) : hasZeroAccessInRestrictedMode ? (
                            <span
                              title="This user cannot view any patients while groups & direct access mode is active."
                              className="inline-flex items-center gap-1 whitespace-nowrap rounded-full border border-amber-500/45 bg-amber-500/15 px-2 py-0.5 text-[11px] font-semibold text-amber-700 dark:text-amber-300"
                            >
                              <AlertTriangle className="h-3 w-3" />
                              0 patients
                            </span>
                          ) : (
                            <span
                              title={effectivePatientNames.join(', ')}
                              className="inline-flex whitespace-nowrap rounded-full border border-emerald-500/35 bg-emerald-500/12 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 dark:text-emerald-300"
                            >
                              {effectiveCount}{' '}
                              {effectiveCount === 1 ? 'patient' : 'patients'}
                            </span>
                          )}
                        </td>

                        <td className="px-3 py-2.5">
                          {userGroups.length === 0 ? (
                            user.isAdmin ? (
                              <span className="text-[11px] italic text-muted-foreground">
                                Not needed (Admin)
                              </span>
                            ) : (
                              <span className="text-muted-foreground">-</span>
                            )
                          ) : (
                            <div className="flex flex-wrap gap-1">
                              {visibleUserGroups.map((group) => (
                                <span
                                  key={group.id}
                                  title={
                                    group.patients.length > 0
                                      ? `Patients: ${group.patients.map((p) => p.name).join(', ')}`
                                      : 'No patients assigned to this group yet'
                                  }
                                  className="inline-flex items-center gap-1 rounded-full border border-border/70 bg-muted/40 px-2 py-0.5 text-[11px] text-foreground"
                                >
                                  {group.name}
                                  <span className="text-[10px] text-muted-foreground">
                                    ({group.patients.length})
                                  </span>
                                </span>
                              ))}
                              {hiddenGroupsCount > 0 ? (
                                <button
                                  type="button"
                                  title={userGroups
                                    .slice(3)
                                    .map((g) => `${g.name} (${g.patients.length})`)
                                    .join(', ')}
                                  onClick={() =>
                                    setExpandedOverviewCells((prev) => ({
                                      ...prev,
                                      [groupsCellKey]: true,
                                    }))
                                  }
                                  className="inline-flex items-center rounded-full border border-primary/35 bg-primary/10 px-2 py-0.5 text-[11px] font-medium text-primary hover:bg-primary/15"
                                >
                                  +{hiddenGroupsCount} more
                                </button>
                              ) : groupsExpanded && userGroups.length > 3 ? (
                                <button
                                  type="button"
                                  onClick={() =>
                                    setExpandedOverviewCells((prev) => ({
                                      ...prev,
                                      [groupsCellKey]: false,
                                    }))
                                  }
                                  className="inline-flex items-center rounded-full border border-border/70 px-2 py-0.5 text-[11px] text-muted-foreground hover:text-foreground"
                                >
                                  Show less
                                </button>
                              ) : null}
                            </div>
                          )}
                        </td>

                        <td className="px-3 py-2.5">
                          {userDirectGrants.length === 0 ? (
                            user.isAdmin ? (
                              <span className="text-[11px] italic text-muted-foreground">
                                Not needed (Admin)
                              </span>
                            ) : (
                              <span className="text-muted-foreground">-</span>
                            )
                          ) : (
                            <div className="flex flex-wrap gap-1">
                              {visibleUserGrants.map((grant) => {
                                const expired = isGrantExpired(grant.expires_at);
                                const expiryTitle = grant.expires_at
                                  ? expired
                                    ? `Expired on ${formatDate(grant.expires_at)}`
                                    : `Expires ${formatDate(grant.expires_at)}`
                                  : 'No expiry';
                                return (
                                  <span
                                    key={`${grant.user_id}:${grant.patient_id}`}
                                    title={expiryTitle}
                                    className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] ${
                                      expired
                                        ? 'border-amber-500/40 bg-amber-500/10 text-amber-700 line-through dark:text-amber-300'
                                        : 'border-border/70 bg-muted/40 text-foreground'
                                    }`}
                                  >
                                    <span>{grant.patient_name}</span>
                                    {grant.expires_at ? (
                                      <span
                                        className={`inline-flex items-center gap-0.5 text-[10px] ${
                                          expired
                                            ? 'text-amber-700 dark:text-amber-300'
                                            : 'text-muted-foreground'
                                        }`}
                                      >
                                        <Clock className="h-2.5 w-2.5" />
                                        {expired
                                          ? 'Expired'
                                          : formatDate(grant.expires_at)}
                                      </span>
                                    ) : null}
                                  </span>
                                );
                              })}
                              {hiddenGrantsCount > 0 ? (
                                <button
                                  type="button"
                                  title={userDirectGrants
                                    .slice(3)
                                    .map((g) => g.patient_name)
                                    .join(', ')}
                                  onClick={() =>
                                    setExpandedOverviewCells((prev) => ({
                                      ...prev,
                                      [grantsCellKey]: true,
                                    }))
                                  }
                                  className="inline-flex items-center rounded-full border border-primary/35 bg-primary/10 px-2 py-0.5 text-[11px] font-medium text-primary hover:bg-primary/15"
                                >
                                  +{hiddenGrantsCount} more
                                </button>
                              ) : grantsExpanded && userDirectGrants.length > 3 ? (
                                <button
                                  type="button"
                                  onClick={() =>
                                    setExpandedOverviewCells((prev) => ({
                                      ...prev,
                                      [grantsCellKey]: false,
                                    }))
                                  }
                                  className="inline-flex items-center rounded-full border border-border/70 px-2 py-0.5 text-[11px] text-muted-foreground hover:text-foreground"
                                >
                                  Show less
                                </button>
                              ) : null}
                            </div>
                          )}
                        </td>
                      </tr>
                    );
                  },
                )}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Section 3: Groups */}
      <div className="rounded-xl border border-border/70 bg-muted/20 p-4">
        <div className="mb-3">
          <div className="flex items-center gap-2">
            <Users className="h-4 w-4 shrink-0 text-primary" />
            <h3 className="text-sm font-semibold text-foreground">
              Access groups (
              {groupSearch.trim()
                ? `${filteredGroups.length}/${groups.length}`
                : groups.length}
              )
            </h3>
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground">
            Users in a group automatically receive access to all patients assigned to that group.
          </p>
        </div>

        <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          {groups.length > 0 ? (
            <div className="relative w-full sm:w-72">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
              <input
                type="search"
                value={groupSearch}
                onChange={(e) => setGroupSearch(e.target.value)}
                placeholder="Filter groups, users or patients..."
                aria-label="Filter access groups"
                className="field-input w-full pl-8 text-xs"
              />
            </div>
          ) : (
            <div />
          )}
          <div className="flex shrink-0 items-center gap-2 self-start sm:self-center">
            {filteredGroups.length > 0 ? (
              <Button
                size="sm"
                variant="outline"
                onClick={toggleAllGroupsExpanded}
              >
                {allVisibleGroupsExpanded ? 'Collapse all' : 'Expand all'}
              </Button>
            ) : null}
            {!showCreateGroupForm ? (
              <Button
                size="sm"
                onClick={() => setShowCreateGroupForm(true)}
              >
                <Plus className="mr-1 h-4 w-4" />
                Create group
              </Button>
            ) : null}
          </div>
        </div>

        {showCreateGroupForm ? (
          <form
            onSubmit={(e) => void handleCreateGroup(e)}
            className="mb-3 flex flex-col gap-2 rounded-lg border border-primary/35 bg-primary/[0.04] p-3 sm:flex-row sm:items-center"
          >
            <input
              type="text"
              value={newGroupName}
              onChange={(e) => setNewGroupName(e.target.value)}
              placeholder="Group name (e.g. ICU, Cardiology)"
              className="field-input flex-1 text-xs"
              maxLength={120}
              required
              autoFocus
            />
            <input
              type="text"
              value={newGroupDescription}
              onChange={(e) => setNewGroupDescription(e.target.value)}
              placeholder="Description (optional)"
              className="field-input flex-1 text-xs"
              maxLength={500}
            />
            <div className="flex shrink-0 items-center gap-1.5">
              <Button
                type="submit"
                size="sm"
                disabled={busyKey === 'create-group' || !newGroupName.trim()}
              >
                <Plus className="mr-1 h-4 w-4" />
                Create
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => {
                  setShowCreateGroupForm(false);
                  setNewGroupName('');
                  setNewGroupDescription('');
                }}
              >
                Cancel
              </Button>
            </div>
          </form>
        ) : null}

        {groups.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border/70 px-3 py-4 text-xs text-muted-foreground">
            No access groups created yet.
          </div>
        ) : filteredGroups.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border/70 px-3 py-4 text-xs text-muted-foreground">
            No access groups match this filter.
          </div>
        ) : (
          <div className="space-y-2">
            {filteredGroups.map((group) => {
              const memberIds = new Set(group.members.map((m) => m.user_id));
              const patientIds = new Set(group.patients.map((p) => p.patient_id));
              const availableStaff = staffUsers.filter((u) => !memberIds.has(u.id));
              const availablePatients = patients.filter((p) => !patientIds.has(p.id));
              const isEditing = editingGroupId === group.id;
              const isExpanded =
                Boolean(expandedGroupIds[group.id]) || isEditing;

              const memberFilterKey = `members:${group.id}`;
              const patientFilterKey = `patients:${group.id}`;
              const memberFilterQuery = (groupItemFilter[memberFilterKey] ?? '')
                .trim()
                .toLowerCase();
              const patientFilterQuery = (groupItemFilter[patientFilterKey] ?? '')
                .trim()
                .toLowerCase();

              const filteredMembers = memberFilterQuery
                ? group.members.filter(
                    (m) =>
                      (m.name ?? '').toLowerCase().includes(memberFilterQuery) ||
                      (m.email ?? '').toLowerCase().includes(memberFilterQuery),
                  )
                : group.members;
              const filteredPatients = patientFilterQuery
                ? group.patients.filter(
                    (p) =>
                      p.name.toLowerCase().includes(patientFilterQuery) ||
                      p.patient_id.toLowerCase().includes(patientFilterQuery),
                  )
                : group.patients;

              const membersListExpanded =
                Boolean(groupChipsExpanded[memberFilterKey]) ||
                Boolean(memberFilterQuery);
              const patientsListExpanded =
                Boolean(groupChipsExpanded[patientFilterKey]) ||
                Boolean(patientFilterQuery);

              const visibleMembers = membersListExpanded
                ? filteredMembers
                : filteredMembers.slice(0, 8);
              const hiddenMembersCount =
                filteredMembers.length - visibleMembers.length;
              const visiblePatients = patientsListExpanded
                ? filteredPatients
                : filteredPatients.slice(0, 8);
              const hiddenPatientsCount =
                filteredPatients.length - visiblePatients.length;

              return (
                <div
                  key={group.id}
                  className="rounded-lg border border-border/70 bg-background/70"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5">
                    {isEditing ? (
                      <form
                        onSubmit={(e) => void handleSaveGroupEdit(e, group.id)}
                        className="flex flex-1 flex-col gap-2 sm:flex-row sm:items-center"
                      >
                        <input
                          type="text"
                          value={editGroupName}
                          onChange={(e) => setEditGroupName(e.target.value)}
                          placeholder="Group name"
                          aria-label="Edit group name"
                          className="field-input flex-1 text-xs"
                          maxLength={120}
                          required
                          autoFocus
                          onKeyDown={(e) => {
                            if (e.key === 'Escape') cancelEditGroup();
                          }}
                        />
                        <input
                          type="text"
                          value={editGroupDescription}
                          onChange={(e) => setEditGroupDescription(e.target.value)}
                          placeholder="Description (optional)"
                          aria-label="Edit group description"
                          className="field-input flex-1 text-xs"
                          maxLength={500}
                          onKeyDown={(e) => {
                            if (e.key === 'Escape') cancelEditGroup();
                          }}
                        />
                        <div className="flex items-center gap-1.5">
                          <Button
                            type="submit"
                            size="sm"
                            disabled={
                              busyKey === `edit-group:${group.id}` ||
                              !editGroupName.trim()
                            }
                          >
                            <Check className="mr-1 h-3.5 w-3.5" />
                            Save
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            onClick={cancelEditGroup}
                          >
                            Cancel
                          </Button>
                        </div>
                      </form>
                    ) : (
                      <>
                        <button
                          type="button"
                          aria-expanded={isExpanded}
                          onClick={() => toggleGroupExpanded(group.id)}
                          className="group flex min-w-0 flex-1 items-center gap-2.5 text-left"
                        >
                          {isExpanded ? (
                            <ChevronDown className="h-4 w-4 shrink-0 text-primary" />
                          ) : (
                            <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground group-hover:text-foreground" />
                          )}
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="text-sm font-semibold text-foreground">
                                {group.name}
                              </span>
                              <span className="inline-flex items-center rounded-full border border-border/70 bg-muted/40 px-2 py-0.5 text-[11px] font-medium text-muted-foreground">
                                {group.members.length}{' '}
                                {group.members.length === 1 ? 'member' : 'members'}
                              </span>
                              <span className="inline-flex items-center rounded-full border border-border/70 bg-muted/40 px-2 py-0.5 text-[11px] font-medium text-muted-foreground">
                                {group.patients.length}{' '}
                                {group.patients.length === 1 ? 'patient' : 'patients'}
                              </span>
                            </div>
                            {group.description ? (
                              <div className="truncate text-xs text-muted-foreground">
                                {group.description}
                              </div>
                            ) : null}
                          </div>
                        </button>
                        <div className="flex shrink-0 items-center gap-1.5">
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => {
                              setConfirmDeleteGroupId(null);
                              startEditGroup(group);
                            }}
                          >
                            <Pencil className="mr-1 h-3.5 w-3.5" />
                            Edit
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={busyKey === `delete-group:${group.id}`}
                            onClick={() => setConfirmDeleteGroupId(group.id)}
                          >
                            <Trash2 className="mr-1 h-3.5 w-3.5" />
                            Delete
                          </Button>
                        </div>
                      </>
                    )}
                  </div>

                  {confirmDeleteGroupId === group.id ? (
                    <div className="mx-3.5 mb-3 flex flex-col gap-2 rounded-lg border border-destructive/40 bg-destructive/10 p-2.5 text-xs sm:flex-row sm:items-center sm:justify-between">
                      <span className="text-destructive">
                        Delete group <strong>{group.name}</strong>? Its{' '}
                        {group.members.length}{' '}
                        {group.members.length === 1 ? 'member' : 'members'} will lose
                        group-inherited access to {group.patients.length}{' '}
                        {group.patients.length === 1 ? 'patient' : 'patients'}.
                      </span>
                      <div className="flex shrink-0 items-center gap-1.5">
                        <Button
                          size="sm"
                          variant="destructive"
                          disabled={busyKey === `delete-group:${group.id}`}
                          onClick={() => void handleDeleteGroup(group)}
                        >
                          Confirm delete
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busyKey === `delete-group:${group.id}`}
                          onClick={() => setConfirmDeleteGroupId(null)}
                        >
                          Cancel
                        </Button>
                      </div>
                    </div>
                  ) : null}

                  {isExpanded ? (
                    <div className="grid gap-4 border-t border-border/60 px-3.5 pb-3.5 pt-3 md:grid-cols-2">
                      {/* Members column */}
                      <div>
                        <div className="mb-1.5 flex items-center justify-between gap-2">
                          <span className="text-xs font-semibold text-muted-foreground">
                            Members ({group.members.length})
                          </span>
                          <div className="flex items-center gap-1.5">
                            {group.members.length > 8 ? (
                              <input
                                type="search"
                                value={groupItemFilter[memberFilterKey] ?? ''}
                                onChange={(e) =>
                                  setGroupItemFilter((prev) => ({
                                    ...prev,
                                    [memberFilterKey]: e.target.value,
                                  }))
                                }
                                placeholder={`Filter ${group.members.length}...`}
                                aria-label={`Filter members in ${group.name}`}
                                className="h-6 w-32 rounded-md border border-border/70 bg-background px-2 text-[11px] text-foreground placeholder:text-muted-foreground focus:border-primary focus:outline-none"
                              />
                            ) : null}
                            <button
                              type="button"
                              onClick={() =>
                                setGroupPickerOpen((prev) => ({
                                  ...prev,
                                  [memberFilterKey]: !prev[memberFilterKey],
                                }))
                              }
                              className={`inline-flex h-6 items-center gap-1 rounded-md border px-2 text-[11px] font-medium transition ${
                                groupPickerOpen[memberFilterKey]
                                  ? 'border-border bg-muted/60 text-foreground'
                                  : 'border-primary/40 bg-primary/10 text-primary hover:bg-primary/15'
                              }`}
                            >
                              {groupPickerOpen[memberFilterKey] ? (
                                'Done'
                              ) : (
                                <>
                                  <Plus className="h-3 w-3" />
                                  Add
                                </>
                              )}
                            </button>
                          </div>
                        </div>
                        <div
                          className={`flex flex-wrap gap-1.5 ${
                            groupPickerOpen[memberFilterKey] ? 'mb-2' : ''
                          } ${
                            membersListExpanded && filteredMembers.length > 8
                              ? 'max-h-36 overflow-y-auto pr-1'
                              : ''
                          }`}
                        >
                          {group.members.length === 0 ? (
                            <span className="text-xs text-muted-foreground">
                              None assigned
                            </span>
                          ) : filteredMembers.length === 0 ? (
                            <span className="text-xs text-muted-foreground">
                              No members match this filter
                            </span>
                          ) : (
                            <>
                              {visibleMembers.map((m) => (
                                <span
                                  key={m.user_id}
                                  title={
                                    m.name ? `${m.name} (${m.email})` : m.email
                                  }
                                  className="inline-flex items-center gap-1 rounded-full border border-border/70 bg-muted/40 px-2.5 py-0.5 text-xs text-foreground"
                                >
                                  <span>{m.name || m.email}</span>
                                  {m.status && m.status !== 'approved' ? (
                                    <span
                                      title={`User account status: ${m.status}`}
                                      className="rounded-full border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.2 text-[10px] font-semibold capitalize text-amber-700 dark:text-amber-300"
                                    >
                                      {m.status}
                                    </span>
                                  ) : null}
                                  <button
                                    type="button"
                                    aria-label={`Remove ${m.email}`}
                                    disabled={
                                      busyKey ===
                                      `rm-member:${group.id}:${m.user_id}`
                                    }
                                    onClick={() =>
                                      void handleRemoveGroupMember(
                                        group.id,
                                        m.user_id,
                                      )
                                    }
                                    className="ml-0.5 text-muted-foreground hover:text-destructive"
                                  >
                                    <X className="h-3 w-3" />
                                  </button>
                                </span>
                              ))}
                              {hiddenMembersCount > 0 ? (
                                <button
                                  type="button"
                                  onClick={() =>
                                    setGroupChipsExpanded((prev) => ({
                                      ...prev,
                                      [memberFilterKey]: true,
                                    }))
                                  }
                                  className="inline-flex items-center rounded-full border border-primary/35 bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary hover:bg-primary/15"
                                >
                                  +{hiddenMembersCount} more
                                </button>
                              ) : membersListExpanded &&
                                !memberFilterQuery &&
                                filteredMembers.length > 8 ? (
                                <button
                                  type="button"
                                  onClick={() =>
                                    setGroupChipsExpanded((prev) => ({
                                      ...prev,
                                      [memberFilterKey]: false,
                                    }))
                                  }
                                  className="inline-flex items-center rounded-full border border-border/70 px-2 py-0.5 text-xs text-muted-foreground hover:text-foreground"
                                >
                                  Show less
                                </button>
                              ) : null}
                            </>
                          )}
                        </div>
                        {groupPickerOpen[memberFilterKey] ? (
                          <div className="flex gap-1.5">
                            <SearchableSelect
                              className="flex-1"
                              options={availableStaff.map(toUserComboboxOption)}
                              value={groupMemberPick[group.id] ?? ''}
                              onChange={(nextUserId) =>
                                setGroupMemberPick((prev) => ({
                                  ...prev,
                                  [group.id]: nextUserId,
                                }))
                              }
                              placeholder="Search and add user..."
                              emptyText="All approved users are already in this group"
                              ariaLabel={`Add user to ${group.name}`}
                            />
                            <Button
                              size="sm"
                              variant="outline"
                              disabled={
                                !groupMemberPick[group.id] ||
                                busyKey === `add-member:${group.id}`
                              }
                              onClick={() => void handleAddGroupMember(group.id)}
                            >
                              Add
                            </Button>
                          </div>
                        ) : null}
                      </div>

                      {/* Patients column */}
                      <div>
                        <div className="mb-1.5 flex items-center justify-between gap-2">
                          <span className="text-xs font-semibold text-muted-foreground">
                            Assigned patients ({group.patients.length})
                          </span>
                          <div className="flex items-center gap-1.5">
                            {group.patients.length > 8 ? (
                              <input
                                type="search"
                                value={groupItemFilter[patientFilterKey] ?? ''}
                                onChange={(e) =>
                                  setGroupItemFilter((prev) => ({
                                    ...prev,
                                    [patientFilterKey]: e.target.value,
                                  }))
                                }
                                placeholder={`Filter ${group.patients.length}...`}
                                aria-label={`Filter patients in ${group.name}`}
                                className="h-6 w-32 rounded-md border border-border/70 bg-background px-2 text-[11px] text-foreground placeholder:text-muted-foreground focus:border-primary focus:outline-none"
                              />
                            ) : null}
                            <button
                              type="button"
                              onClick={() =>
                                setGroupPickerOpen((prev) => ({
                                  ...prev,
                                  [patientFilterKey]: !prev[patientFilterKey],
                                }))
                              }
                              className={`inline-flex h-6 items-center gap-1 rounded-md border px-2 text-[11px] font-medium transition ${
                                groupPickerOpen[patientFilterKey]
                                  ? 'border-border bg-muted/60 text-foreground'
                                  : 'border-primary/40 bg-primary/10 text-primary hover:bg-primary/15'
                              }`}
                            >
                              {groupPickerOpen[patientFilterKey] ? (
                                'Done'
                              ) : (
                                <>
                                  <Plus className="h-3 w-3" />
                                  Add
                                </>
                              )}
                            </button>
                          </div>
                        </div>
                        <div
                          className={`flex flex-wrap gap-1.5 ${
                            groupPickerOpen[patientFilterKey] ? 'mb-2' : ''
                          } ${
                            patientsListExpanded && filteredPatients.length > 8
                              ? 'max-h-36 overflow-y-auto pr-1'
                              : ''
                          }`}
                        >
                          {group.patients.length === 0 ? (
                            <span className="text-xs text-muted-foreground">
                              None assigned
                            </span>
                          ) : filteredPatients.length === 0 ? (
                            <span className="text-xs text-muted-foreground">
                              No patients match this filter
                            </span>
                          ) : (
                            <>
                              {visiblePatients.map((p) => (
                                <span
                                  key={p.patient_id}
                                  className="inline-flex items-center gap-1 rounded-full border border-border/70 bg-muted/40 px-2.5 py-0.5 text-xs text-foreground"
                                >
                                  {p.name}
                                  <button
                                    type="button"
                                    aria-label={`Remove ${p.name}`}
                                    disabled={
                                      busyKey ===
                                      `rm-patient:${group.id}:${p.patient_id}`
                                    }
                                    onClick={() =>
                                      void handleRemoveGroupPatient(
                                        group.id,
                                        p.patient_id,
                                      )
                                    }
                                    className="ml-0.5 text-muted-foreground hover:text-destructive"
                                  >
                                    <X className="h-3 w-3" />
                                  </button>
                                </span>
                              ))}
                              {hiddenPatientsCount > 0 ? (
                                <button
                                  type="button"
                                  onClick={() =>
                                    setGroupChipsExpanded((prev) => ({
                                      ...prev,
                                      [patientFilterKey]: true,
                                    }))
                                  }
                                  className="inline-flex items-center rounded-full border border-primary/35 bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary hover:bg-primary/15"
                                >
                                  +{hiddenPatientsCount} more
                                </button>
                              ) : patientsListExpanded &&
                                !patientFilterQuery &&
                                filteredPatients.length > 8 ? (
                                <button
                                  type="button"
                                  onClick={() =>
                                    setGroupChipsExpanded((prev) => ({
                                      ...prev,
                                      [patientFilterKey]: false,
                                    }))
                                  }
                                  className="inline-flex items-center rounded-full border border-border/70 px-2 py-0.5 text-xs text-muted-foreground hover:text-foreground"
                                >
                                  Show less
                                </button>
                              ) : null}
                            </>
                          )}
                        </div>
                        {groupPickerOpen[patientFilterKey] ? (
                          <div className="flex gap-1.5">
                            <SearchableSelect
                              className="flex-1"
                              options={availablePatients.map(
                                toPatientComboboxOption,
                              )}
                              value={groupPatientPick[group.id] ?? ''}
                              onChange={(nextPatientId) =>
                                setGroupPatientPick((prev) => ({
                                  ...prev,
                                  [group.id]: nextPatientId,
                                }))
                              }
                              placeholder="Search and assign patient..."
                              emptyText="All patients are already assigned to this group"
                              ariaLabel={`Assign patient to ${group.name}`}
                            />
                            <Button
                              size="sm"
                              variant="outline"
                              disabled={
                                !groupPatientPick[group.id] ||
                                busyKey === `add-patient:${group.id}`
                              }
                              onClick={() => void handleAddGroupPatient(group.id)}
                            >
                              Add
                            </Button>
                          </div>
                        ) : null}
                      </div>
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Section 4: Direct patient access */}
      <div className="rounded-xl border border-border/70 bg-muted/20 p-4">
        <div className="mb-3">
          <h3 className="text-sm font-semibold text-foreground">
            Direct patient access (
            {grantSearch.trim()
              ? `${filteredGrants.length}/${grants.length}`
              : grants.length}
            )
          </h3>
          <p className="mt-0.5 text-xs text-muted-foreground">
            Give an individual user access to a specific patient (independent of groups).
          </p>
        </div>

        <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          {grants.length > 0 ? (
            <div className="relative w-full sm:w-72">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
              <input
                type="search"
                value={grantSearch}
                onChange={(e) => setGrantSearch(e.target.value)}
                placeholder="Filter by user or patient..."
                aria-label="Filter direct patient access"
                className="field-input w-full pl-8 text-xs"
              />
            </div>
          ) : (
            <div />
          )}
          {!showCreateGrantForm ? (
            <Button
              size="sm"
              className="shrink-0 self-start sm:self-center"
              onClick={() => setShowCreateGrantForm(true)}
            >
              <Plus className="mr-1 h-4 w-4" />
              Add direct access
            </Button>
          ) : null}
        </div>

        {showCreateGrantForm ? (
          <div className="mb-3 rounded-lg border border-primary/35 bg-primary/[0.04] p-3">
            <form
              onSubmit={(e) => void handleCreateGrant(e)}
              className="grid gap-2 md:grid-cols-[1fr_1fr_auto_auto]"
            >
              <SearchableSelect
                options={userPickerOptions}
                value={grantUserId}
                onChange={setGrantUserId}
                placeholder="Search user..."
                emptyText="No approved users available"
                ariaLabel="Select user for direct access"
              />

              <SearchableSelect
                options={patientPickerOptions}
                value={grantPatientId}
                onChange={setGrantPatientId}
                placeholder="Search patient..."
                emptyText="No patients available"
                ariaLabel="Select patient for direct access"
              />

              <input
                type="date"
                min={todayIso}
                value={grantExpiresDate}
                onChange={(e) => setGrantExpiresDate(e.target.value)}
                aria-label="Optional expiry date (23:59 UTC)"
                title="Optional expiry date (expires at 23:59 UTC on the selected date)"
                className="field-input text-xs"
              />

              <div className="flex shrink-0 items-center gap-1.5">
                <Button
                  type="submit"
                  size="sm"
                  disabled={
                    busyKey === 'create-grant' ||
                    !grantUserId ||
                    !grantPatientId
                  }
                >
                  <Plus className="mr-1 h-4 w-4" />
                  Add
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setShowCreateGrantForm(false);
                    setGrantUserId('');
                    setGrantPatientId('');
                    setGrantExpiresDate('');
                  }}
                >
                  Cancel
                </Button>
              </div>
            </form>
            <p className="mt-1.5 text-[11px] text-muted-foreground">
              Optional expiry dates take effect at 23:59 UTC on the selected day (leave blank for no expiry).
            </p>
          </div>
        ) : null}

        {grants.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border/70 px-3 py-4 text-xs text-muted-foreground">
            No active direct patient access entries.
          </div>
        ) : filteredGrants.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border/70 px-3 py-4 text-xs text-muted-foreground">
            No direct patient access entries match this filter.
          </div>
        ) : (
          <div className="max-h-80 overflow-auto rounded-lg border border-border/70 bg-background/70">
            <table className="w-full text-left text-xs">
              <thead className="sticky top-0 z-10 bg-card/95 backdrop-blur">
                <tr className="border-b border-border/70 text-muted-foreground">
                  <th className="px-3 py-2 font-semibold">User</th>
                  <th className="px-3 py-2 font-semibold">Patient</th>
                  <th className="px-3 py-2 font-semibold">Added</th>
                  <th className="px-3 py-2 font-semibold">Expires</th>
                  <th className="px-3 py-2 text-right font-semibold">Action</th>
                </tr>
              </thead>
              <tbody>
                {filteredGrants.map((g) => {
                  const expired = isGrantExpired(g.expires_at);
                  return (
                    <tr
                      key={`${g.user_id}:${g.patient_id}`}
                      className="border-b border-border/40 last:border-b-0"
                    >
                      <td className="px-3 py-2">
                        {g.user_name ? (
                          <>
                            <div className="font-medium text-foreground">
                              {g.user_name}
                            </div>
                            <div className="text-[11px] text-muted-foreground">
                              {g.user_email}
                            </div>
                          </>
                        ) : (
                          <span className="font-medium text-foreground">
                            {g.user_email}
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-foreground">{g.patient_name}</td>
                      <td className="px-3 py-2 text-muted-foreground">
                        {formatDate(g.created_at)}
                      </td>
                      <td className="px-3 py-2 text-muted-foreground">
                        <span className="inline-flex items-center gap-1.5">
                          <span>{formatDate(g.expires_at)}</span>
                          {expired ? (
                            <span className="rounded-full border border-amber-500/40 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700 dark:text-amber-300">
                              Expired
                            </span>
                          ) : null}
                        </span>
                      </td>
                      <td className="px-3 py-2 text-right">
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busyKey === `revoke:${g.user_id}:${g.patient_id}`}
                          onClick={() =>
                            void handleRevokeGrant(g.user_id, g.patient_id)
                          }
                        >
                          Revoke
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
