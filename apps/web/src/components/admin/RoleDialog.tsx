"use client";

import { useEffect, useState } from "react";

import { Role, type AdminUserOut } from "@/api/generated/model";
import { ROLE_LABEL } from "@/components/layout/TopBar";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

export const ROLE_HELP: Record<Role, string> = {
  viewer: "Sees client data and reports; cannot upload or edit.",
  analyst: "Uploads templates, edits client data and advisory content.",
  admin: "Everything, plus users, settings and the audit log. MFA is required.",
};

export function RoleDialog({
  user,
  pending,
  onSave,
  onClose,
}: {
  user: AdminUserOut | null;
  pending: boolean;
  onSave: (role: Role) => void;
  onClose: () => void;
}) {
  const [role, setRole] = useState<Role>(Role.viewer);
  useEffect(() => {
    if (user) setRole(user.role);
  }, [user]);

  const promoting = user !== null && role === Role.admin && user.role !== Role.admin;
  return (
    <Dialog open={user !== null} onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Change role</DialogTitle>
          <DialogDescription>
            {user?.fullName} is signed out everywhere and signs in again with the new role.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-2">
          <Label htmlFor="role">Role</Label>
          <Select value={role} onValueChange={(v) => setRole(v as Role)}>
            <SelectTrigger id="role" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {Object.values(Role).map((r) => (
                <SelectItem key={r} value={r}>
                  {ROLE_LABEL[r]}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <p className="text-sm text-muted-foreground">{ROLE_HELP[role]}</p>
          {promoting ? (
            <p className="text-sm">
              New Admins set up MFA from a reset link, which is emailed to them now.
            </p>
          ) : null}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={pending}>
            Cancel
          </Button>
          <Button onClick={() => onSave(role)} disabled={pending || role === user?.role}>
            {pending ? "Saving…" : "Save"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
