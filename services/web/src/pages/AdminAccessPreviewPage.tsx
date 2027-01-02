import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { FlaskConical, RotateCcw } from 'lucide-react';
import { toast } from 'sonner';
import type {
  AccessGroupItem,
  AccessPolicyMode,
  NonAdminRole,
  PatientGrantItem,
} from '@/api/defaultApi';
import { PageHeader } from '@/components/custom/PageHeader';
import { Button } from '@/components/ui/button';
import {
  AdminAccessManagementView,
  type AdminAccessApiAdapter,
  type PatientOption,
} from './admin-approvals/components/AdminAccessManagementView';
import { AdminApprovalsDeniedTable } from './admin-approvals/components/AdminApprovalsDeniedTable';
import { AdminApprovalsRequestsView } from './admin-approvals/components/AdminApprovalsRequestsView';
import { AdminApprovalsUsersTable } from './admin-approvals/components/AdminApprovalsUsersTable';
import { AdminApprovalsViewControls } from './admin-approvals/components/AdminApprovalsViewControls';
import type {
  AccessProfile,
  AccessRequestType,
  AdminUser,
  UserDraft,
  UserDraftEdits,
  UserStatus,
  ViewMode,
} from './admin-approvals/components/types';

type MockPatient = {
  id: string;
  name: string;
};

type MockStore = {
  policyMode: AccessPolicyMode;
  groups: AccessGroupItem[];
  grants: PatientGrantItem[];
};

const SIGNED_IN_MOCK_USER_ID = 'user-admin-clara';

const VALID_TABS: ViewMode[] = ['requests', 'users', 'denied', 'access'];

function buildInitialApprovedUsers(): AdminUser[] {
  return [
    {
      id: SIGNED_IN_MOCK_USER_ID,
      revision: 1,
      email: 'clara.neumann@charite.de',
      name: 'Dr. Clara Neumann',
      isAdmin: true,
      roles: [],
      status: 'approved',
    },
    {
      id: 'user-icu-lukas',
      revision: 1,
      email: 'lukas.weber@charite.de',
      name: 'Dr. Lukas Weber',
      isAdmin: false,
      roles: ['practitioner'],
      status: 'approved',
    },
    {
      id: 'user-cardio-hannah',
      revision: 1,
      email: 'hannah.richter@charite.de',
      name: 'Dr. Hannah Richter',
      isAdmin: false,
      roles: ['practitioner'],
      status: 'approved',
    },
    {
      id: 'user-dual-jonas',
      revision: 1,
      email: 'jonas.becker@charite.de',
      name: 'Dr. Jonas Becker',
      isAdmin: false,
      roles: ['practitioner', 'researcher'],
      status: 'approved',
    },
    {
      id: 'user-res-mira',
      revision: 1,
      email: 'mira.hoffmann@charite.de',
      name: 'Mira Hoffmann',
      isAdmin: false,
      roles: ['researcher'],
      status: 'approved',
    },
    {
      id: 'user-unassigned-tobias',
      revision: 1,
      email: 'tobias.klein@charite.de',
      name: 'Dr. Tobias Klein',
      isAdmin: false,
      roles: ['practitioner'],
      status: 'approved',
    },
  ];
}

function daysAgoIso(days: number): string {
  return new Date(Date.now() - days * 24 * 60 * 60 * 1000).toISOString();
}

function buildInitialPendingUsers(): AdminUser[] {
  return [
    {
      id: 'user-pending-sarah',
      revision: 1,
      email: 'sarah.winter@charite.de',
      name: 'Dr. Sarah Winter',
      isAdmin: false,
      roles: ['practitioner'],
      status: 'pending',
      createdAt: daysAgoIso(2),
    },
    {
      id: 'user-pending-jan',
      revision: 1,
      email: 'jan.meyer@charite.de',
      name: 'Jan Meyer',
      isAdmin: false,
      roles: ['researcher'],
      status: 'pending',
      createdAt: daysAgoIso(1),
    },
  ];
}

function buildInitialPendingAccessRequests(): AdminUser[] {
  return [
    {
      id: 'user-cardio-hannah',
      revision: 1,
      email: 'hannah.richter@charite.de',
      name: 'Dr. Hannah Richter',
      isAdmin: false,
      roles: ['practitioner'],
      status: 'approved',
      requestType: 'researcher',
      requestedAt: daysAgoIso(1),
    },
    {
      id: 'user-icu-lukas',
      revision: 1,
      email: 'lukas.weber@charite.de',
      name: 'Dr. Lukas Weber',
      isAdmin: false,
      roles: ['practitioner'],
      status: 'approved',
      requestType: 'admin',
      requestedAt: daysAgoIso(3),
    },
  ];
}

function buildInitialDeniedUsers(): AdminUser[] {
  return [
    {
      id: 'user-denied-external',
      revision: 1,
      email: 'external.test@example.org',
      name: 'External Test',
      isAdmin: false,
      roles: ['practitioner'],
      status: 'denied',
      deniedAt: daysAgoIso(5),
    },
    {
      id: 'user-denied-intern',
      revision: 1,
      email: 'former.intern@charite.de',
      name: 'Former Intern',
      isAdmin: false,
      roles: ['researcher'],
      status: 'denied',
      deniedAt: daysAgoIso(12),
    },
  ];
}

const MOCK_PATIENTS: MockPatient[] = [
  { id: '01a1c042-683f-7566-a6ec-8a1a4b303cf6', name: 'Max Mustermann' },
  { id: '01a1c042-119b-7012-9b14-2c8e1f009a11', name: 'Anna Keller' },
  { id: '01a1c042-510d-7411-b09a-9f12a44c8e20', name: 'Klaus Schneider' },
  { id: '01a1c042-630a-7991-c31e-5b77d2109c88', name: 'Maria Hoffmann' },
  { id: '01a1c042-784e-7120-a11c-3d40f8892b51', name: 'Felix Wagner' },
  { id: '01a1c042-901f-7833-b44d-6e11c0027d90', name: 'Sofia Braun' },
  { id: '01a1c042-910a-7211-a011-112233445501', name: 'Paul Fischer' },
  { id: '01a1c042-910a-7211-a011-112233445502', name: 'Laura Schulz' },
  { id: '01a1c042-910a-7211-a011-112233445503', name: 'Markus Meyer' },
  { id: '01a1c042-910a-7211-a011-112233445504', name: 'Nina Hartmann' },
  { id: '01a1c042-910a-7211-a011-112233445505', name: 'Stefan Krueger' },
  { id: '01a1c042-910a-7211-a011-112233445506', name: 'Julia Wolf' },
];

const MOCK_PATIENT_OPTIONS: PatientOption[] = MOCK_PATIENTS.map((p) => ({
  id: p.id,
  label: `${p.name} (${p.id.slice(0, 8)})`,
}));

function toAccessProfile(entry: AdminUser): AccessProfile {
  if (entry.isAdmin) return 'admin';
  const roles = new Set(entry.roles ?? []);
  const hasPractitioner = roles.has('practitioner');
  const hasResearcher = roles.has('researcher');
  if (hasPractitioner && hasResearcher) return 'practitioner_researcher';
  if (hasResearcher) return 'researcher';
  return 'practitioner';
}

function toProfilePayload(
  profile: AccessProfile,
): { isAdmin: boolean; roles: NonAdminRole[] } {
  switch (profile) {
    case 'admin':
      return { isAdmin: true, roles: [] };
    case 'researcher':
      return { isAdmin: false, roles: ['researcher'] };
    case 'practitioner_researcher':
      return { isAdmin: false, roles: ['practitioner', 'researcher'] };
    case 'practitioner':
    default:
      return { isAdmin: false, roles: ['practitioner'] };
  }
}

function buildInitialStore(initialApprovedUsers: AdminUser[]): MockStore {
  const now = new Date().toISOString();
  const inThirtyDays = new Date(
    Date.now() + 30 * 24 * 60 * 60 * 1000,
  ).toISOString();
  const byUserId = new Map(initialApprovedUsers.map((u) => [u.id, u]));
  const byPatientId = new Map(MOCK_PATIENTS.map((p) => [p.id, p]));

  const toMember = (userId: string) => {
    const u = byUserId.get(userId)!;
    return {
      user_id: u.id,
      email: u.email,
      name: u.name ?? null,
      is_admin: Boolean(u.isAdmin),
      roles: [...(u.roles ?? [])],
      status: u.status ?? 'approved',
      added_at: now,
    };
  };

  const toPatient = (patientId: string) => {
    const p = byPatientId.get(patientId)!;
    return {
      patient_id: p.id,
      name: p.name,
      added_at: now,
    };
  };

  return {
    policyMode: 'patient_grants',
    groups: [
      {
        id: 'grp-icu',
        name: 'ICU',
        description: 'Intensive care unit ward A telemetry team',
        created_at: now,
        members: [toMember('user-icu-lukas'), toMember('user-dual-jonas')],
        patients: [
          toPatient(MOCK_PATIENTS[0].id),
          toPatient(MOCK_PATIENTS[1].id),
          toPatient(MOCK_PATIENTS[2].id),
          toPatient(MOCK_PATIENTS[6].id),
          toPatient(MOCK_PATIENTS[7].id),
          toPatient(MOCK_PATIENTS[8].id),
          toPatient(MOCK_PATIENTS[9].id),
          toPatient(MOCK_PATIENTS[10].id),
          toPatient(MOCK_PATIENTS[11].id),
          toPatient(MOCK_PATIENTS[4].id),
        ],
      },
      {
        id: 'grp-cardiology',
        name: 'Cardiology',
        description: 'Outpatient cardiology & arrhythmia follow-up',
        created_at: now,
        members: [toMember('user-cardio-hannah')],
        patients: [
          toPatient(MOCK_PATIENTS[2].id),
          toPatient(MOCK_PATIENTS[3].id),
        ],
      },
      {
        id: 'grp-sleep-study',
        name: 'Sleep Study',
        description: 'Overnight Oura/Garmin sleep cohort',
        created_at: now,
        members: [toMember('user-dual-jonas'), toMember('user-res-mira')],
        patients: [
          toPatient(MOCK_PATIENTS[4].id),
          toPatient(MOCK_PATIENTS[5].id),
        ],
      },
    ],
    grants: [
      {
        user_id: 'user-icu-lukas',
        user_email: 'lukas.weber@charite.de',
        user_name: 'Dr. Lukas Weber',
        patient_id: MOCK_PATIENTS[3].id,
        patient_name: MOCK_PATIENTS[3].name,
        granted_by: SIGNED_IN_MOCK_USER_ID,
        created_at: now,
        expires_at: null,
      },
      {
        user_id: 'user-res-mira',
        user_email: 'mira.hoffmann@charite.de',
        user_name: 'Mira Hoffmann',
        patient_id: MOCK_PATIENTS[1].id,
        patient_name: MOCK_PATIENTS[1].name,
        granted_by: SIGNED_IN_MOCK_USER_ID,
        created_at: now,
        expires_at: inThirtyDays,
      },
    ],
  };
}

function cloneGroups(groups: AccessGroupItem[]): AccessGroupItem[] {
  return groups.map((g) => ({
    ...g,
    members: g.members.map((m) => ({ ...m, roles: [...m.roles] })),
    patients: g.patients.map((p) => ({ ...p })),
  }));
}

function cloneGrants(grants: PatientGrantItem[]): PatientGrantItem[] {
  return grants.map((g) => ({ ...g }));
}

export function AdminAccessPreviewPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const initialTabParam = searchParams.get('tab') as ViewMode | null;
  const initialView: ViewMode =
    initialTabParam && VALID_TABS.includes(initialTabParam)
      ? initialTabParam
      : 'requests';

  const [approvedUsers, setApprovedUsers] = useState<AdminUser[]>(() =>
    buildInitialApprovedUsers(),
  );
  const [pendingUsers, setPendingUsers] = useState<AdminUser[]>(() =>
    buildInitialPendingUsers(),
  );
  const [pendingAccessRequests, setPendingAccessRequests] = useState<
    AdminUser[]
  >(() => buildInitialPendingAccessRequests());
  const [deniedUsers, setDeniedUsers] = useState<AdminUser[]>(() =>
    buildInitialDeniedUsers(),
  );
  const [draftEdits, setDraftEdits] = useState<UserDraftEdits>({});
  const [view, setView] = useState<ViewMode>(initialView);
  const [search, setSearch] = useState('');

  const storeRef = useRef<MockStore>(
    buildInitialStore(buildInitialApprovedUsers()),
  );
  const nextGroupSeqRef = useRef(4);
  const [resetCount, setResetCount] = useState(0);
  const [accessPolicyMode, setAccessPolicyMode] =
    useState<AccessPolicyMode>(storeRef.current.policyMode);
  const [accessGroupsCount, setAccessGroupsCount] = useState<number>(
    storeRef.current.groups.length,
  );

  const approvedUsersRef = useRef<AdminUser[]>(approvedUsers);
  useEffect(() => {
    approvedUsersRef.current = approvedUsers;
  }, [approvedUsers]);

  const handleViewChange = (nextView: ViewMode) => {
    setView(nextView);
    setSearchParams({ tab: nextView }, { replace: true });
  };

  const syncUserInGroups = useCallback((updatedUser: AdminUser) => {
    storeRef.current.groups = storeRef.current.groups.map((group) => ({
      ...group,
      members: group.members.map((member) =>
        member.user_id === updatedUser.id
          ? {
              ...member,
              email: updatedUser.email,
              name: updatedUser.name ?? null,
              is_admin: Boolean(updatedUser.isAdmin),
              roles: [...(updatedUser.roles ?? [])],
              status: updatedUser.status ?? 'approved',
            }
          : member,
      ),
    }));
  }, []);

  const mockAdapter = useMemo<AdminAccessApiAdapter>(() => {
    const byPatientId = new Map(MOCK_PATIENTS.map((p) => [p.id, p]));
    const findUser = (userId: string) =>
      approvedUsersRef.current.find((u) => u.id === userId);

    return {
      getAccessPolicy: async () => ({
        mode: storeRef.current.policyMode,
      }),
      updateAccessPolicy: async (mode) => {
        storeRef.current.policyMode = mode;
        return { mode };
      },
      listAccessGroups: async () => ({
        groups: cloneGroups(storeRef.current.groups),
      }),
      createAccessGroup: async (name, description = '') => {
        const normalized = name.trim();
        if (
          storeRef.current.groups.some(
            (g) => g.name.toLowerCase() === normalized.toLowerCase(),
          )
        ) {
          throw new Error(`A group named "${normalized}" already exists.`);
        }
        const created: AccessGroupItem = {
          id: `grp-local-${nextGroupSeqRef.current++}`,
          name: normalized,
          description: description.trim(),
          created_at: new Date().toISOString(),
          members: [],
          patients: [],
        };
        storeRef.current.groups = [...storeRef.current.groups, created];
        return { ...created, members: [], patients: [] };
      },
      updateAccessGroup: async (groupId, updates) => {
        const target = storeRef.current.groups.find((g) => g.id === groupId);
        if (!target) {
          throw new Error('Access group not found.');
        }
        const nextName = (updates.name ?? target.name).trim();
        if (
          storeRef.current.groups.some(
            (g) =>
              g.id !== groupId &&
              g.name.toLowerCase() === nextName.toLowerCase(),
          )
        ) {
          throw new Error(`A group named "${nextName}" already exists.`);
        }
        target.name = nextName;
        if (updates.description !== undefined) {
          target.description = updates.description.trim();
        }
        return {
          ...target,
          members: target.members.map((m) => ({ ...m, roles: [...m.roles] })),
          patients: target.patients.map((p) => ({ ...p })),
        };
      },
      deleteAccessGroup: async (groupId) => {
        storeRef.current.groups = storeRef.current.groups.filter(
          (g) => g.id !== groupId,
        );
        return { ok: true };
      },
      addAccessGroupMember: async (groupId, userId) => {
        const group = storeRef.current.groups.find((g) => g.id === groupId);
        const user = findUser(userId);
        if (!group || !user) {
          throw new Error('Group or user not found.');
        }
        if (!group.members.some((m) => m.user_id === userId)) {
          group.members = [
            ...group.members,
            {
              user_id: user.id,
              email: user.email,
              name: user.name ?? null,
              is_admin: Boolean(user.isAdmin),
              roles: [...(user.roles ?? [])],
              status: user.status ?? 'approved',
              added_at: new Date().toISOString(),
            },
          ];
        }
        return { ok: true };
      },
      removeAccessGroupMember: async (groupId, userId) => {
        const group = storeRef.current.groups.find((g) => g.id === groupId);
        if (group) {
          group.members = group.members.filter((m) => m.user_id !== userId);
        }
        return { ok: true };
      },
      addAccessGroupPatient: async (groupId, patientId) => {
        const group = storeRef.current.groups.find((g) => g.id === groupId);
        const patient = byPatientId.get(patientId);
        if (!group || !patient) {
          throw new Error('Group or patient not found.');
        }
        if (!group.patients.some((p) => p.patient_id === patientId)) {
          group.patients = [
            ...group.patients,
            {
              patient_id: patient.id,
              name: patient.name,
              added_at: new Date().toISOString(),
            },
          ];
        }
        return { ok: true };
      },
      removeAccessGroupPatient: async (groupId, patientId) => {
        const group = storeRef.current.groups.find((g) => g.id === groupId);
        if (group) {
          group.patients = group.patients.filter(
            (p) => p.patient_id !== patientId,
          );
        }
        return { ok: true };
      },
      listPatientGrants: async () => ({
        grants: cloneGrants(storeRef.current.grants),
      }),
      createPatientGrant: async (userId, patientId, expiresAt = null) => {
        const user = findUser(userId);
        const patient = byPatientId.get(patientId);
        if (!user || !patient) {
          throw new Error('User or patient not found.');
        }
        const entry: PatientGrantItem = {
          user_id: user.id,
          user_email: user.email,
          user_name: user.name ?? null,
          patient_id: patient.id,
          patient_name: patient.name,
          granted_by: SIGNED_IN_MOCK_USER_ID,
          created_at: new Date().toISOString(),
          expires_at: expiresAt ?? null,
        };
        const existingIdx = storeRef.current.grants.findIndex(
          (g) => g.user_id === userId && g.patient_id === patientId,
        );
        if (existingIdx >= 0) {
          storeRef.current.grants[existingIdx] = entry;
        } else {
          storeRef.current.grants = [entry, ...storeRef.current.grants];
        }
        return { ...entry };
      },
      revokePatientGrant: async (userId, patientId) => {
        storeRef.current.grants = storeRef.current.grants.filter(
          (g) => !(g.user_id === userId && g.patient_id === patientId),
        );
        return { ok: true };
      },
    };
  }, []);

  const filterUsers = useCallback(
    (users: AdminUser[]) =>
      users.filter((entry) => {
        if (!search.trim()) return true;
        const query = search.trim().toLowerCase();
        return (
          (entry.email ?? '').toLowerCase().includes(query) ||
          (entry.name ?? '').toLowerCase().includes(query)
        );
      }),
    [search],
  );

  const filteredApprovedUsers = useMemo(
    () => filterUsers(approvedUsers),
    [approvedUsers, filterUsers],
  );
  const filteredPendingUsers = useMemo(
    () => filterUsers(pendingUsers),
    [pendingUsers, filterUsers],
  );
  const filteredDeniedUsers = useMemo(
    () => filterUsers(deniedUsers),
    [deniedUsers, filterUsers],
  );
  const filteredAccessRequests = useMemo(
    () => filterUsers(pendingAccessRequests),
    [pendingAccessRequests, filterUsers],
  );

  const handleDecision = (userId: string, decision: 'approve' | 'deny') => {
    const target = pendingUsers.find((u) => u.id === userId);
    if (!target) return;
    setPendingUsers((prev) => prev.filter((u) => u.id !== userId));
    if (decision === 'approve') {
      const approved: AdminUser = {
        ...target,
        revision: target.revision + 1,
        status: 'approved',
      };
      setApprovedUsers((prev) => [...prev, approved]);
      toast.success(`Approved ${target.name || target.email}`);
    } else {
      const denied: AdminUser = {
        ...target,
        revision: target.revision + 1,
        status: 'denied',
        deniedAt: new Date().toISOString(),
      };
      setDeniedUsers((prev) => [denied, ...prev]);
      toast.info(`Denied ${target.name || target.email}`);
    }
  };

  const handleAccessRequest = (
    userId: string,
    requestType: AccessRequestType,
    decision: 'approve' | 'deny',
  ) => {
    const req = pendingAccessRequests.find(
      (r) => r.id === userId && r.requestType === requestType,
    );
    if (!req) return;
    setPendingAccessRequests((prev) =>
      prev.filter((r) => !(r.id === userId && r.requestType === requestType)),
    );
    if (decision === 'approve') {
      setApprovedUsers((prev) =>
        prev.map((u) => {
          if (u.id !== userId) return u;
          const nextRoles = new Set(u.roles ?? []);
          let nextIsAdmin = Boolean(u.isAdmin);
          if (requestType === 'admin') {
            nextIsAdmin = true;
            nextRoles.clear();
          } else {
            nextRoles.add(requestType);
          }
          const updated: AdminUser = {
            ...u,
            revision: u.revision + 1,
            isAdmin: nextIsAdmin,
            roles: Array.from(nextRoles),
          };
          syncUserInGroups(updated);
          return updated;
        }),
      );
      toast.success(`Approved ${requestType} request for ${req.name || req.email}`);
    } else {
      toast.info(`Denied ${requestType} request for ${req.name || req.email}`);
    }
  };

  const handleDraftUpdate = (entry: AdminUser, updates: Partial<UserDraft>) => {
    setDraftEdits((current) => {
      const existing = current[entry.id] ?? {
        accessProfile: toAccessProfile(entry),
        status: (entry.status ?? 'approved') as UserStatus,
      };
      return {
        ...current,
        [entry.id]: { ...existing, ...updates },
      };
    });
  };

  const handleUpdateUser = (entry: AdminUser) => {
    const draft = draftEdits[entry.id];
    if (!draft) return;
    const payload = toProfilePayload(draft.accessProfile);
    const updated: AdminUser = {
      ...entry,
      revision: entry.revision + 1,
      isAdmin: payload.isAdmin,
      roles: payload.roles,
      status: draft.status,
    };

    syncUserInGroups(updated);

    if (draft.status === 'approved') {
      setApprovedUsers((prev) =>
        prev.map((u) => (u.id === entry.id ? updated : u)),
      );
      toast.success(`Updated ${entry.name || entry.email}`);
    } else if (draft.status === 'pending') {
      setApprovedUsers((prev) => prev.filter((u) => u.id !== entry.id));
      setPendingUsers((prev) => [
        { ...updated, createdAt: new Date().toISOString() },
        ...prev,
      ]);
      toast.info(`Moved ${entry.name || entry.email} to pending requests`);
    } else {
      setApprovedUsers((prev) => prev.filter((u) => u.id !== entry.id));
      setDeniedUsers((prev) => [
        { ...updated, deniedAt: new Date().toISOString() },
        ...prev,
      ]);
      toast.info(`Disabled ${entry.name || entry.email}`);
    }

    setDraftEdits((current) => {
      const next = { ...current };
      delete next[entry.id];
      return next;
    });
  };

  const handleUnblock = (userId: string) => {
    const target = deniedUsers.find((u) => u.id === userId);
    if (!target) return;
    setDeniedUsers((prev) => prev.filter((u) => u.id !== userId));
    const reopened: AdminUser = {
      ...target,
      revision: target.revision + 1,
      status: 'pending',
      deniedAt: undefined,
      createdAt: target.createdAt ?? new Date().toISOString(),
    };
    setPendingUsers((prev) => [reopened, ...prev]);
    toast.info(`Unblocked ${target.name || target.email} (moved back to Requests)`);
  };

  const handleDeleteDenied = (userId: string) => {
    const target = deniedUsers.find((u) => u.id === userId);
    if (!target) return;
    setDeniedUsers((prev) => prev.filter((u) => u.id !== userId));
    toast.info(`Deleted ${target.name || target.email}`);
  };

  const handleAccessSummaryChange = useCallback(
    (summary: { policyMode: AccessPolicyMode; groupCount: number }) => {
      setAccessPolicyMode(summary.policyMode);
      setAccessGroupsCount(summary.groupCount);
    },
    [],
  );

  const handleReset = () => {
    const nextApproved = buildInitialApprovedUsers();
    const nextStore = buildInitialStore(nextApproved);
    storeRef.current = nextStore;
    nextGroupSeqRef.current = 4;
    setApprovedUsers(nextApproved);
    setPendingUsers(buildInitialPendingUsers());
    setPendingAccessRequests(buildInitialPendingAccessRequests());
    setDeniedUsers(buildInitialDeniedUsers());
    setDraftEdits({});
    setSearch('');
    setAccessPolicyMode(nextStore.policyMode);
    setAccessGroupsCount(nextStore.groups.length);
    setResetCount((c) => c + 1);
    toast.info('Mock data reset');
  };

  const pendingRequestsCount =
    pendingUsers.length + pendingAccessRequests.length;
  const activeTabFilteredCount =
    view === 'users'
      ? filteredApprovedUsers.length
      : view === 'denied'
        ? filteredDeniedUsers.length
        : filteredPendingUsers.length + filteredAccessRequests.length;
  const activeTabTotalCount =
    view === 'users'
      ? approvedUsers.length
      : view === 'denied'
        ? deniedUsers.length
        : pendingRequestsCount;

  return (
    <>
      <PageHeader
        label="Admin preview"
        title="User access"
        description="Manage access requests, active users, denied accounts and patient access groups."
      />

      <div className="mb-4 mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-dashed border-primary/40 bg-primary/5 px-4 py-3 text-xs">
        <div className="flex items-center gap-2 text-foreground">
          <FlaskConical className="h-4 w-4 shrink-0 text-primary" />
          <span>
            Full User access local preview (no backend required). Approve/deny requests, edit roles, unblock accounts or configure patient groups and direct access - changes sync across all 4 tabs.
          </span>
        </div>
        <Button size="sm" variant="outline" onClick={handleReset}>
          <RotateCcw className="mr-1.5 h-3.5 w-3.5" />
          Reset mock data
        </Button>
      </div>

      <section className="surface-card p-4 md:p-5">
        <AdminApprovalsViewControls
          loading={false}
          pendingRequestsCount={pendingRequestsCount}
          approvedUsersCount={approvedUsers.length}
          deniedUsersCount={deniedUsers.length}
          accessPolicyMode={accessPolicyMode}
          accessGroupsCount={accessGroupsCount}
          view={view}
          onViewChange={handleViewChange}
          search={search}
          onSearchChange={setSearch}
          filteredCount={activeTabFilteredCount}
          totalCount={activeTabTotalCount}
        />

        {view === 'users' ? (
          <AdminApprovalsUsersTable
            users={filteredApprovedUsers}
            currentUserId={SIGNED_IN_MOCK_USER_ID}
            actionUserId={null}
            draftEdits={draftEdits}
            onDraftUpdate={handleDraftUpdate}
            onUpdate={handleUpdateUser}
          />
        ) : view === 'requests' ? (
          <AdminApprovalsRequestsView
            pendingUsers={filteredPendingUsers}
            pendingAccessRequests={filteredAccessRequests}
            actionUserId={null}
            onDecision={handleDecision}
            onAccessRequest={handleAccessRequest}
          />
        ) : view === 'access' ? (
          <AdminAccessManagementView
            key={resetCount}
            approvedUsers={approvedUsers}
            apiAdapter={mockAdapter}
            initialPatients={MOCK_PATIENT_OPTIONS}
            onSummaryChange={handleAccessSummaryChange}
          />
        ) : (
          <AdminApprovalsDeniedTable
            users={filteredDeniedUsers}
            actionUserId={null}
            onUnblock={handleUnblock}
            onDelete={handleDeleteDenied}
          />
        )}
      </section>
    </>
  );
}
