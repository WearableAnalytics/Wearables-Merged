import { useCallback, useEffect, useMemo, useState } from 'react';
import type {
  AccessPolicyMode,
  AccessRequestType,
  NonAdminRole,
} from '@/api/defaultApi';
import { PageHeader } from '@/components/custom/PageHeader';
import { StatusCallout } from '@/components/custom/StatusCallout';
import { defaultApi } from '@/api/defaultApi';
import { useAuth } from '@/context/AuthContext';
import { dispatchAdminApprovalsUpdatedEvent } from '@/lib/adminApprovalsEvents';
import { isAdminUser } from '@/lib/userAccess';
import { AdminApprovalsDeniedTable } from './admin-approvals/components/AdminApprovalsDeniedTable';
import { AdminAccessManagementView } from './admin-approvals/components/AdminAccessManagementView';
import { AdminApprovalsRequestsView } from './admin-approvals/components/AdminApprovalsRequestsView';
import { AdminApprovalsUsersTable } from './admin-approvals/components/AdminApprovalsUsersTable';
import { AdminApprovalsViewControls } from './admin-approvals/components/AdminApprovalsViewControls';
import type {
  AccessProfile,
  AdminUser,
  UserDraft,
  UserDraftEdits,
  UserStatus,
  ViewMode,
} from './admin-approvals/components/types';

const toAccessProfile = (entry: AdminUser): AccessProfile => {
  if (entry.isAdmin) return 'admin';
  const roles = new Set(entry.roles ?? []);
  const hasPractitioner = roles.has('practitioner');
  const hasResearcher = roles.has('researcher');

  if (hasPractitioner && hasResearcher) return 'practitioner_researcher';
  if (hasResearcher) return 'researcher';
  return 'practitioner';
};

const toProfilePayload = (
  profile: AccessProfile,
): { isAdmin: boolean; roles: NonAdminRole[] } => {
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
};

export function AdminApprovalsPage() {
  const { user } = useAuth();
  const [approvedUsers, setApprovedUsers] = useState<AdminUser[]>([]);
  const [pendingUsers, setPendingUsers] = useState<AdminUser[]>([]);
  const [deniedUsers, setDeniedUsers] = useState<AdminUser[]>([]);
  const [pendingAccessRequests, setPendingAccessRequests] = useState<
    AdminUser[]
  >([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionUserId, setActionUserId] = useState<string | null>(null);
  const [view, setView] = useState<ViewMode>('requests');
  const [search, setSearch] = useState('');
  const [draftEdits, setDraftEdits] = useState<UserDraftEdits>({});
  const [accessPolicyMode, setAccessPolicyMode] =
    useState<AccessPolicyMode | null>(null);
  const [accessGroupsCount, setAccessGroupsCount] = useState<number | null>(
    null,
  );
  const permissionMessage =
    user && !isAdminUser(user)
      ? 'You do not have permission to view this page.'
      : null;

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [
        approved,
        pending,
        denied,
        accessRequests,
        accessPolicy,
        accessGroups,
      ] = await Promise.all([
        defaultApi.listApprovedUsers(),
        defaultApi.listPendingUsers(),
        defaultApi.listDeniedUsers(),
        defaultApi.listPendingAccessRequests(),
        defaultApi.getAccessPolicy().catch(() => null),
        defaultApi.listAccessGroups().catch(() => null),
      ]);
      setApprovedUsers((approved as { users?: AdminUser[] }).users ?? []);
      const nextPendingUsers = (pending as { users?: AdminUser[] }).users ?? [];
      setPendingUsers(nextPendingUsers);
      setDeniedUsers((denied as { users?: AdminUser[] }).users ?? []);
      const nextPendingAccessRequests =
        (accessRequests as { users?: AdminUser[] }).users ?? [];
      setPendingAccessRequests(nextPendingAccessRequests);
      if (accessPolicy?.mode) {
        setAccessPolicyMode(accessPolicy.mode);
      }
      if (accessGroups?.groups) {
        setAccessGroupsCount(accessGroups.groups.length);
      }
      dispatchAdminApprovalsUpdatedEvent({
        openRequestsCount:
          nextPendingUsers.length + nextPendingAccessRequests.length,
      });
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to load admin data.',
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const filterUsers = useCallback(
    (users: AdminUser[]) =>
      users.filter((entry) => {
        if (!search.trim()) return true;
        const query = search.trim().toLowerCase();
        const email = entry.email ?? '';
        const name = entry.name ?? '';
        return (
          email.toLowerCase().includes(query) ||
          name.toLowerCase().includes(query)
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

  const updateDraft = (entry: AdminUser, updates: Partial<UserDraft>) => {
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

  const clearDraft = (userId: string) => {
    setDraftEdits((current) => {
      if (!current[userId]) return current;
      const next = { ...current };
      delete next[userId];
      return next;
    });
  };

  const revisionOf = (id: string) => {
    const entry = [
      ...approvedUsers,
      ...pendingUsers,
      ...deniedUsers,
      ...pendingAccessRequests,
    ].find((user) => user.id === id);
    if (!entry || !Number.isSafeInteger(entry.revision))
      throw new Error('Reload the account before changing it.');
    return entry.revision;
  };

  const handleDecision = async (
    userId: string,
    decision: 'approve' | 'deny',
  ) => {
    setActionUserId(userId);
    setError(null);
    try {
      if (decision === 'approve') {
        await defaultApi.approveUser(userId, revisionOf(userId));
      } else {
        await defaultApi.denyUser(userId, revisionOf(userId));
      }
      await loadData();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to update user status.',
      );
    } finally {
      setActionUserId(null);
    }
  };

  const handleUnblock = async (userId: string) => {
    setActionUserId(userId);
    setError(null);
    try {
      await defaultApi.unblockUser(userId, revisionOf(userId));
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to unblock user.');
    } finally {
      setActionUserId(null);
    }
  };

  const handleDeleteDenied = async (userId: string) => {
    setActionUserId(userId);
    setError(null);
    try {
      await defaultApi.deleteDeniedUser(userId, revisionOf(userId));
      await loadData();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to delete denied user.',
      );
    } finally {
      setActionUserId(null);
    }
  };

  const handleAccessRequest = async (
    userId: string,
    requestType: AccessRequestType,
    decision: 'approve' | 'deny',
  ) => {
    setActionUserId(userId);
    setError(null);
    try {
      await defaultApi.reviewAccessRequest(
        userId,
        requestType,
        decision === 'approve' ? 'approved' : 'denied',
        revisionOf(userId),
      );
      await loadData();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Unable to update access request.',
      );
    } finally {
      setActionUserId(null);
    }
  };

  const handleUpdateUser = async (entry: AdminUser) => {
    const currentAccessProfile = toAccessProfile(entry);
    const currentStatus = (entry.status ?? 'approved') as UserStatus;
    const draft = draftEdits[entry.id] ?? {
      accessProfile: currentAccessProfile,
      status: currentStatus,
    };

    const profilePayload = toProfilePayload(draft.accessProfile);
    const currentProfilePayload = toProfilePayload(currentAccessProfile);
    const rolesDirty =
      profilePayload.isAdmin !== currentProfilePayload.isAdmin ||
      profilePayload.roles.join('|') !== currentProfilePayload.roles.join('|');
    const statusDirty = draft.status !== currentStatus;

    if (!rolesDirty && !statusDirty) {
      clearDraft(entry.id);
      return;
    }

    setActionUserId(entry.id);
    setError(null);
    try {
      await defaultApi.updateUser(entry.id, {
        expectedRevision: entry.revision,
        isAdmin: profilePayload.isAdmin,
        roles: profilePayload.roles,
        status: statusDirty ? draft.status : undefined,
      });
      clearDraft(entry.id);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to update user.');
    } finally {
      setActionUserId(null);
    }
  };

  const handleAccessSummaryChange = useCallback(
    (summary: { policyMode: AccessPolicyMode; groupCount: number }) => {
      setAccessPolicyMode(summary.policyMode);
      setAccessGroupsCount(summary.groupCount);
    },
    [],
  );

  const pendingRequestsCount = pendingUsers.length + pendingAccessRequests.length;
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

  if (!isAdminUser(user)) {
    return (
      <>
        <PageHeader
          label="Admin"
          title="User access"
          description="Admin access is required to manage access requests."
        />
        {permissionMessage ? (
          <StatusCallout
            tone="warning"
            message={permissionMessage}
            className="mt-6"
          />
        ) : (
          <div className="mt-6" />
        )}
      </>
    );
  }

  return (
    <>
      <PageHeader
        label="Admin"
        title="User access"
        description="Manage access requests, active users, denied accounts and patient access groups."
      />

      <section className="surface-card mt-6 p-4 md:p-5">
        {error ? (
          <StatusCallout tone="error" message={error} className="mb-4" />
        ) : null}

        <AdminApprovalsViewControls
          loading={loading}
          pendingRequestsCount={pendingRequestsCount}
          approvedUsersCount={approvedUsers.length}
          deniedUsersCount={deniedUsers.length}
          accessPolicyMode={accessPolicyMode}
          accessGroupsCount={accessGroupsCount}
          view={view}
          onViewChange={setView}
          search={search}
          onSearchChange={setSearch}
          filteredCount={activeTabFilteredCount}
          totalCount={activeTabTotalCount}
        />

        {loading ? (
          <div className="surface-subtle mt-4 px-3 py-3 font-semibold text-foreground">
            Loading data...
          </div>
        ) : view === 'users' ? (
          <AdminApprovalsUsersTable
            users={filteredApprovedUsers}
            currentUserId={user?.id}
            actionUserId={actionUserId}
            draftEdits={draftEdits}
            onDraftUpdate={updateDraft}
            onUpdate={(entry) => {
              void handleUpdateUser(entry);
            }}
          />
        ) : view === 'requests' ? (
          <AdminApprovalsRequestsView
            pendingUsers={filteredPendingUsers}
            pendingAccessRequests={filteredAccessRequests}
            actionUserId={actionUserId}
            onDecision={(userId, decision) => {
              void handleDecision(userId, decision);
            }}
            onAccessRequest={(userId, requestType, decision) => {
              void handleAccessRequest(userId, requestType, decision);
            }}
          />
        ) : view === 'access' ? (
          <AdminAccessManagementView
            approvedUsers={approvedUsers}
            onSummaryChange={handleAccessSummaryChange}
          />
        ) : (
          <AdminApprovalsDeniedTable
            users={filteredDeniedUsers}
            actionUserId={actionUserId}
            onUnblock={(userId) => {
              void handleUnblock(userId);
            }}
            onDelete={(userId) => {
              void handleDeleteDenied(userId);
            }}
          />
        )}
      </section>
    </>
  );
}
