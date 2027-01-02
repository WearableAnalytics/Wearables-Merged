import { useMemo, useRef, useState } from 'react';
import { FlaskConical, RotateCcw } from 'lucide-react';
import type {
  AccessGroupItem,
  AccessPolicyMode,
  PatientGrantItem,
} from '@/api/defaultApi';
import { PageHeader } from '@/components/custom/PageHeader';
import { Button } from '@/components/ui/button';
import {
  AdminAccessManagementView,
  type AdminAccessApiAdapter,
  type PatientOption,
} from './admin-approvals/components/AdminAccessManagementView';
import type { AdminUser } from './admin-approvals/components/types';

type MockPatient = {
  id: string;
  name: string;
};

type MockStore = {
  policyMode: AccessPolicyMode;
  groups: AccessGroupItem[];
  grants: PatientGrantItem[];
};

const MOCK_STAFF_USERS: AdminUser[] = [
  {
    id: 'user-admin-clara',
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

const MOCK_PATIENTS: MockPatient[] = [
  { id: '01a1c042-683f-7566-a6ec-8a1a4b303cf6', name: 'Max Mustermann' },
  { id: '01a1c042-119b-7012-9b14-2c8e1f009a11', name: 'Anna Keller' },
  { id: '01a1c042-510d-7411-b09a-9f12a44c8e20', name: 'Klaus Schneider' },
  { id: '01a1c042-630a-7991-c31e-5b77d2109c88', name: 'Maria Hoffmann' },
  { id: '01a1c042-784e-7120-a11c-3d40f8892b51', name: 'Felix Wagner' },
  { id: '01a1c042-901f-7833-b44d-6e11c0027d90', name: 'Sofia Braun' },
];

const MOCK_PATIENT_OPTIONS: PatientOption[] = MOCK_PATIENTS.map((p) => ({
  id: p.id,
  label: `${p.name} (${p.id.slice(0, 8)})`,
}));

function buildInitialStore(): MockStore {
  const now = new Date().toISOString();
  const inThirtyDays = new Date(
    Date.now() + 30 * 24 * 60 * 60 * 1000,
  ).toISOString();
  const byUserId = new Map(MOCK_STAFF_USERS.map((u) => [u.id, u]));
  const byPatientId = new Map(MOCK_PATIENTS.map((p) => [p.id, p]));

  const toMember = (userId: string) => {
    const u = byUserId.get(userId)!;
    return {
      user_id: u.id,
      email: u.email,
      name: u.name ?? null,
      is_admin: Boolean(u.isAdmin),
      roles: u.roles ?? [],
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
        granted_by: 'user-admin-clara',
        created_at: now,
        expires_at: null,
      },
      {
        user_id: 'user-res-mira',
        user_email: 'mira.hoffmann@charite.de',
        user_name: 'Mira Hoffmann',
        patient_id: MOCK_PATIENTS[1].id,
        patient_name: MOCK_PATIENTS[1].name,
        granted_by: 'user-admin-clara',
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
  const storeRef = useRef<MockStore>(buildInitialStore());
  const nextGroupSeqRef = useRef(4);
  const [resetCount, setResetCount] = useState(0);

  const mockAdapter = useMemo<AdminAccessApiAdapter>(() => {
    const byUserId = new Map(MOCK_STAFF_USERS.map((u) => [u.id, u]));
    const byPatientId = new Map(MOCK_PATIENTS.map((p) => [p.id, p]));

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
        const user = byUserId.get(userId);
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
        const user = byUserId.get(userId);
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
          granted_by: 'user-admin-clara',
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

  const handleReset = () => {
    storeRef.current = buildInitialStore();
    nextGroupSeqRef.current = 4;
    setResetCount((c) => c + 1);
  };

  return (
    <>
      <PageHeader
        label="Admin · Local Preview"
        title="Patient & group access"
        description="Interactive local preview running against in-memory mock users, patients, groups and direct grants."
      />

      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-dashed border-primary/40 bg-primary/5 px-4 py-3 text-xs">
        <div className="flex items-center gap-2 text-foreground">
          <FlaskConical className="h-4 w-4 text-primary" />
          <span>
            Dev preview mode (no backend required). Switch policies, edit/delete groups, adjust memberships or grants and watch the effective access table update live.
          </span>
        </div>
        <Button size="sm" variant="outline" onClick={handleReset}>
          <RotateCcw className="mr-1.5 h-3.5 w-3.5" />
          Reset mock data
        </Button>
      </div>

      <section className="surface-card p-4 md:p-5">
        <AdminAccessManagementView
          key={resetCount}
          approvedUsers={MOCK_STAFF_USERS}
          apiAdapter={mockAdapter}
          initialPatients={MOCK_PATIENT_OPTIONS}
        />
      </section>
    </>
  );
}
