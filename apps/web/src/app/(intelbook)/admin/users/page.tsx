"use client";

// Admin → Users (PLAN.md M1, M11, screen 18): invite, change role, deactivate or reactivate,
// resend invite, send a reset link, reset MFA, end sessions, and delete permanently where the
// API allows it (§5.1). Every action is audited by the API.
import { useQueryClient } from "@tanstack/react-query";
import { MoreHorizontal, UserPlus } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import {
  getAdminListUsersQueryKey,
  useAdminDelete,
  useAdminListUsers,
  useAdminMfaReset,
  useAdminResendInvite,
  useAdminResetLink,
  useAdminRevokeSessions,
  useAdminUpdate,
} from "@/api/generated/intelbook";
import type { AdminUserOut } from "@/api/generated/model";
import { ConfirmAction, type PendingAction } from "@/components/admin/ConfirmAction";
import { InviteUserDialog } from "@/components/admin/InviteUserDialog";
import { RoleDialog } from "@/components/admin/RoleDialog";
import { UserStatus } from "@/components/admin/UserStatus";
import { RoleGuard } from "@/components/common/RoleGuard";
import { ROLE_LABEL } from "@/components/layout/TopBar";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDateTime } from "@/lib/format";
import { useAuthStore } from "@/stores/authStore";

export default function AdminUsersPage() {
  return (
    <RoleGuard permission="manage_users">
      <UsersAdmin />
    </RoleGuard>
  );
}

function UsersAdmin() {
  const queryClient = useQueryClient();
  const meId = useAuthStore((s) => s.me?.id);
  const users = useAdminListUsers();
  const [inviting, setInviting] = useState(false);
  const [roleFor, setRoleFor] = useState<AdminUserOut | null>(null);
  const [pending, setPending] = useState<PendingAction | null>(null);

  const done = (message: string) => {
    toast.success(message);
    setPending(null);
    void queryClient.invalidateQueries({ queryKey: getAdminListUsersQueryKey() });
  };
  const options = { mutation: { onSuccess: (r: { message: string }) => done(r.message) } };
  const update = useAdminUpdate(options);
  const resend = useAdminResendInvite(options);
  const resetLink = useAdminResetLink(options);
  const mfaReset = useAdminMfaReset(options);
  const revoke = useAdminRevokeSessions(options);
  const remove = useAdminDelete(options);
  const busy = [update, resend, resetLink, mfaReset, revoke, remove].some((m) => m.isPending);

  const ask = (user: AdminUserOut): PendingAction[] => {
    const self = user.id === meId;
    const actions: PendingAction[] = [];
    if (user.invitePending && user.isActive) {
      actions.push({
        label: "Resend invitation",
        title: `Resend the invitation to ${user.fullName}?`,
        body: "A new link is emailed (valid for 72 hours). The old link stops working.",
        run: () => resend.mutate({ userId: user.id }),
      });
    }
    if (!user.invitePending && user.isActive) {
      actions.push({
        label: "Send password reset link",
        title: `Send ${user.fullName} a password reset link?`,
        body: "The link is emailed and works once, for 1 hour.",
        run: () => resetLink.mutate({ userId: user.id }),
      });
    }
    if (!self && user.mfaEnabled) {
      actions.push({
        label: "Reset MFA",
        title: `Reset MFA for ${user.fullName}?`,
        body:
          user.role === "admin"
            ? "Their sessions end. Admins set MFA up again from a reset link, which is emailed now."
            : "Their sessions end. They can set MFA up again from their profile.",
        destructive: true,
        run: () => mfaReset.mutate({ userId: user.id }),
      });
    }
    if (!self && !user.invitePending) {
      actions.push({
        label: "End all sessions",
        title: `Sign ${user.fullName} out everywhere?`,
        body: "Every browser where they are signed in is signed out at once.",
        destructive: true,
        run: () => revoke.mutate({ userId: user.id }),
      });
    }
    if (!self) {
      actions.push(
        user.isActive
          ? {
              label: "Deactivate",
              title: `Deactivate ${user.fullName}?`,
              body: "They are signed out at once and cannot sign in until reactivated.",
              destructive: true,
              run: () => update.mutate({ userId: user.id, data: { isActive: false } }),
            }
          : {
              label: "Reactivate",
              title: `Reactivate ${user.fullName}?`,
              body: "They can sign in again with their existing password.",
              run: () => update.mutate({ userId: user.id, data: { isActive: true } }),
            },
      );
    }
    if (!self && user.deletable) {
      actions.push({
        label: "Delete permanently",
        title: `Delete ${user.fullName} permanently?`,
        body: user.invitePending
          ? "The invitation is withdrawn and the user is removed. This cannot be undone."
          : "The user and their sessions are removed and they are signed out. This cannot be " +
            "undone. The audit log keeps a record of what they did.",
        destructive: true,
        typeToConfirm: user.email,
        run: (typed) => remove.mutate({ userId: user.id, data: { confirmEmail: typed } }),
      });
    }
    return actions;
  };

  const rows = users.data?.data ?? [];
  return (
    <div className="grid gap-6">
      <div className="flex items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Users</h1>
          <p className="text-sm text-muted-foreground">
            People are invited by email; there is no sign-up.
          </p>
        </div>
        <Button onClick={() => setInviting(true)}>
          <UserPlus className="size-4" />
          Invite user
        </Button>
      </div>

      {users.isLoading ? (
        <p className="text-sm text-muted-foreground" role="status">Loading users…</p>
      ) : users.isError ? (
        <p className="text-sm text-destructive" role="alert">Users could not be loaded.</p>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>Email</TableHead>
              <TableHead>Role</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Last sign-in</TableHead>
              <TableHead className="sr-only">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((user) => {
              const actions = ask(user);
              return (
                <TableRow key={user.id}>
                  <TableCell className="font-medium">
                    {user.fullName}
                    {user.id === meId ? <span className="ml-2 text-xs text-muted-foreground">(you)</span> : null}
                  </TableCell>
                  <TableCell>{user.email}</TableCell>
                  <TableCell>{ROLE_LABEL[user.role] ?? user.role}</TableCell>
                  <TableCell><UserStatus user={user} /></TableCell>
                  <TableCell>{formatDateTime(user.lastLoginAt)}</TableCell>
                  <TableCell className="text-right">
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button variant="ghost" size="icon" aria-label={`Actions for ${user.fullName}`} disabled={busy}>
                          <MoreHorizontal className="size-4" />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end">
                        {user.id !== meId ? (
                          <>
                            <DropdownMenuItem onSelect={() => setRoleFor(user)}>Change role</DropdownMenuItem>
                            <DropdownMenuSeparator />
                          </>
                        ) : null}
                        {actions.map((action) => (
                          <DropdownMenuItem
                            key={action.label}
                            variant={action.destructive ? "destructive" : "default"}
                            onSelect={() => setPending(action)}
                          >
                            {action.label}
                          </DropdownMenuItem>
                        ))}
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}

      <InviteUserDialog open={inviting} onOpenChange={setInviting} />
      <RoleDialog
        user={roleFor}
        onClose={() => setRoleFor(null)}
        pending={update.isPending}
        onSave={(role) =>
          roleFor &&
          update.mutate(
            { userId: roleFor.id, data: { role } },
            { onSuccess: () => setRoleFor(null) },
          )
        }
      />
      <ConfirmAction action={pending} busy={busy} onCancel={() => setPending(null)} />
    </div>
  );
}
