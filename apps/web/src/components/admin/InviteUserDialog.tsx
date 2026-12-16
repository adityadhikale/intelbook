"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { Controller, useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import { getAdminListUsersQueryKey, useAdminInvite } from "@/api/generated/intelbook";
import { Role } from "@/api/generated/model";
import { ROLE_HELP } from "@/components/admin/RoleDialog";
import { FormError, FormField } from "@/components/common/FormField";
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
import { toApiError } from "@/services/api";

const inviteSchema = z.object({
  fullName: z.string().trim().min(1, "Enter their full name.").max(200),
  email: z.string().trim().email("Enter a valid email."),
  role: z.enum([Role.viewer, Role.analyst, Role.admin]),
});
type Invite = z.infer<typeof inviteSchema>;

export function InviteUserDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const queryClient = useQueryClient();
  const invite = useAdminInvite({ mutation: { meta: { silent: true } } });
  const form = useForm<Invite>({
    resolver: zodResolver(inviteSchema),
    defaultValues: { fullName: "", email: "", role: Role.viewer },
  });
  const { errors } = form.formState;
  const role = form.watch("role");

  const close = (next: boolean) => {
    if (!next) {
      form.reset();
      invite.reset();
    }
    onOpenChange(next);
  };

  const submit = form.handleSubmit((values) =>
    invite.mutate(
      { data: values },
      {
        onSuccess: () => {
          toast.success(`Invitation sent to ${values.email}.`);
          void queryClient.invalidateQueries({ queryKey: getAdminListUsersQueryKey() });
          close(false);
        },
      },
    ),
  );

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Invite user</DialogTitle>
          <DialogDescription>
            They get an email with a link to set their password (valid for 72 hours).
          </DialogDescription>
        </DialogHeader>
        <form id="invite-form" className="grid gap-4" noValidate onSubmit={submit}>
          <FormError message={invite.isError ? toApiError(invite.error).message : null} />
          <FormField id="invite-name" label="Full name" autoComplete="off"
            placeholder="Their full name"
            error={errors.fullName?.message} {...form.register("fullName")} />
          <FormField id="invite-email" label="Email" type="email" autoComplete="off"
            placeholder="Their work email"
            error={errors.email?.message} {...form.register("email")} />
          <div className="grid gap-1.5">
            <Label htmlFor="invite-role">Role</Label>
            <Controller
              control={form.control}
              name="role"
              render={({ field }) => (
                <Select value={field.value} onValueChange={field.onChange}>
                  <SelectTrigger id="invite-role" className="w-full">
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
              )}
            />
            <p className="text-sm text-muted-foreground">{ROLE_HELP[role]}</p>
          </div>
        </form>
        <DialogFooter>
          <Button variant="outline" onClick={() => close(false)} disabled={invite.isPending}>
            Cancel
          </Button>
          <Button type="submit" form="invite-form" disabled={invite.isPending}>
            {invite.isPending ? "Sending…" : "Send invitation"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
