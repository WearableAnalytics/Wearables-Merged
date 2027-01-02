import { useState } from 'react';
import { Inbox, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { formatDateOrFallback } from '@/lib/date';
import { AdminApprovalsEmptyState } from './AdminApprovalsEmptyState';
import type { AdminUser } from './types';

type AdminApprovalsDeniedTableProps = {
  users: AdminUser[];
  actionUserId: string | null;
  onUnblock: (userId: string) => void;
  onDelete: (userId: string) => void;
};

export function AdminApprovalsDeniedTable({
  users,
  actionUserId,
  onUnblock,
  onDelete,
}: AdminApprovalsDeniedTableProps) {
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  return (
    <div className="mt-4 overflow-auto">
      {users.length === 0 ? (
        <AdminApprovalsEmptyState
          title="No denied users."
          description="Denied accounts will be listed here."
          icon={<Inbox className="h-4 w-4" />}
        />
      ) : (
        <table className="table-grid">
          <thead className="table-head">
            <tr className="table-row">
              <th className="px-3 py-3">User</th>
              <th className="px-3 py-3">Denied</th>
              <th className="px-3 py-3 text-right">Action</th>
            </tr>
          </thead>
          <tbody>
            {users.map((entry) => {
              const deniedAt = formatDateOrFallback(entry.deniedAt);
              const isBusy = actionUserId === entry.id;
              const isConfirmingDelete = confirmDeleteId === entry.id;

              return (
                <tr key={entry.id} className="table-row last:border-b-0">
                  <td className="px-3 py-3">
                    {entry.name ? (
                      <>
                        <div className="font-medium text-foreground">
                          {entry.name}
                        </div>
                        <div className="text-xs text-muted-foreground">
                          {entry.email}
                        </div>
                      </>
                    ) : (
                      <span className="font-medium text-foreground">
                        {entry.email}
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-3 text-muted-foreground">
                    {deniedAt}
                  </td>
                  <td className="px-3 py-3 text-right">
                    {isConfirmingDelete ? (
                      <div className="inline-flex flex-wrap items-center justify-end gap-2">
                        <span className="text-xs text-muted-foreground">
                          Delete permanently?
                        </span>
                        <Button
                          size="sm"
                          variant="destructive"
                          disabled={isBusy}
                          onClick={() => {
                            setConfirmDeleteId(null);
                            onDelete(entry.id);
                          }}
                        >
                          Confirm
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={isBusy}
                          onClick={() => setConfirmDeleteId(null)}
                        >
                          Cancel
                        </Button>
                      </div>
                    ) : (
                      <div className="inline-flex items-center justify-end gap-2">
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => onUnblock(entry.id)}
                          disabled={isBusy}
                        >
                          Unblock
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => setConfirmDeleteId(entry.id)}
                          disabled={isBusy}
                          className="text-destructive hover:border-destructive/50 hover:bg-destructive/10 hover:text-destructive"
                        >
                          <Trash2 className="mr-1.5 h-3.5 w-3.5" />
                          Delete
                        </Button>
                      </div>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}
