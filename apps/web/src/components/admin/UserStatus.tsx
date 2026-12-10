import type { AdminUserOut } from "@/api/generated/model";
import { Badge } from "@/components/ui/badge";

export function UserStatus({ user }: { user: AdminUserOut }) {
  // Text on every badge: colour is never the only signal (§19.7).
  return (
    <div className="flex flex-wrap gap-1">
      {!user.isActive ? <Badge variant="outline">Deactivated</Badge> : null}
      {user.isActive && user.invitePending ? <Badge variant="secondary">Invite pending</Badge> : null}
      {user.isActive && !user.invitePending ? <Badge variant="secondary">Active</Badge> : null}
      {user.locked ? <Badge variant="destructive">Locked</Badge> : null}
      {user.mfaEnabled ? <Badge variant="outline">MFA on</Badge> : null}
    </div>
  );
}
