"use client";

// Profile (PLAN.md screen 19): details, change password, MFA set-up (Admins already have it),
// and active sessions with "sign out everywhere".
import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import {
  authLogout,
  authMe,
  authRevokeSession,
  authSessions,
  getAuthSessionsQueryKey,
  useAuthPasswordChange,
  useAuthRevokeSession,
  useAuthSessions,
} from "@/api/generated/intelbook";
import { MfaEnrollment } from "@/components/auth/MfaEnrollment";
import { PASSWORD_HINT } from "@/components/auth/PasswordSetForm";
import { FormError, FormField } from "@/components/common/FormField";
import { ROLE_LABEL } from "@/components/layout/TopBar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDateTime } from "@/lib/format";
import { announceSignOut, sessionExpired } from "@/lib/session";
import { toApiError } from "@/services/api";
import { useAuthStore } from "@/stores/authStore";

export default function ProfilePage() {
  const me = useAuthStore((s) => s.me);
  if (!me) return null;
  return (
    <div className="grid max-w-3xl gap-6">
      <h1 className="text-2xl font-semibold">Profile</h1>
      <Card>
        <CardHeader>
          <CardTitle>Your details</CardTitle>
          <CardDescription>To change your name or email, ask an IntelBook Admin.</CardDescription>
        </CardHeader>
        <CardContent>
          <dl className="grid grid-cols-[8rem_1fr] gap-y-2 text-sm">
            <dt className="text-muted-foreground">Name</dt>
            <dd>{me.fullName}</dd>
            <dt className="text-muted-foreground">Email</dt>
            <dd>{me.email}</dd>
            <dt className="text-muted-foreground">Role</dt>
            <dd>{ROLE_LABEL[me.role] ?? me.role}</dd>
          </dl>
        </CardContent>
      </Card>
      <ChangePassword />
      <MfaSection />
      <Sessions />
    </div>
  );
}

const changeSchema = z
  .object({
    current: z.string().min(1, "Enter your current password."),
    password: z.string().min(12, "Use at least 12 characters.").max(128, "Use at most 128 characters."),
    confirm: z.string(),
  })
  .refine((v) => v.password === v.confirm, { message: "The passwords do not match.", path: ["confirm"] });

function ChangePassword() {
  const queryClient = useQueryClient();
  const change = useAuthPasswordChange({ mutation: { meta: { silent: true } } });
  const form = useForm<z.infer<typeof changeSchema>>({
    resolver: zodResolver(changeSchema),
    defaultValues: { current: "", password: "", confirm: "" },
  });
  const { errors } = form.formState;
  const apiError = change.isError ? toApiError(change.error) : null;
  const policy = apiError?.code === "PASSWORD_POLICY" ? apiError.message : null;

  const submit = form.handleSubmit((v) =>
    change.mutate(
      { data: { currentPassword: v.current, newPassword: v.password } },
      {
        onSuccess: () => {
          form.reset();
          void queryClient.invalidateQueries({ queryKey: getAuthSessionsQueryKey() });
          toast.success("Password changed. Your other sessions were signed out.");
        },
        // A locked account: this request may have locked it (the API then ends every
        // session) or it was locked already (sessions still live). Either way, end this
        // session properly before leaving.
        onError: async (error) => {
          if (toApiError(error).code !== "ACCOUNT_LOCKED") return;
          await authLogout().catch(() => undefined);
          announceSignOut();
          sessionExpired();
        },
      },
    ),
  );

  return (
    <Card>
      <CardHeader>
        <CardTitle>Change password</CardTitle>
      </CardHeader>
      <CardContent>
        <form className="grid max-w-sm gap-4" noValidate onSubmit={submit}>
          <FormError message={apiError && !policy ? apiError.message : null} />
          <FormField id="current" label="Current password" type="password" autoComplete="current-password"
            placeholder="Enter your current password"
            error={errors.current?.message} {...form.register("current")} />
          <FormField id="new-password" label="New password" type="password" autoComplete="new-password"
            placeholder="Choose a new password"
            hint={PASSWORD_HINT} error={errors.password?.message ?? policy ?? undefined} {...form.register("password")} />
          <FormField id="confirm-password" label="Repeat new password" type="password" autoComplete="new-password"
            placeholder="Type it again"
            error={errors.confirm?.message} {...form.register("confirm")} />
          <div>
            <Button type="submit" disabled={change.isPending}>
              {change.isPending ? "Saving…" : "Change password"}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

function MfaSection() {
  const me = useAuthStore((s) => s.me);
  const setMe = useAuthStore((s) => s.setMe);
  const [enrolling, setEnrolling] = useState(false);
  if (!me) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Two-step sign-in (MFA)</CardTitle>
        <CardDescription>
          {me.mfaEnabled
            ? "On. If you lose your phone and your recovery codes, ask an Admin to reset it."
            : "Off. We recommend turning it on: you will enter a code from your phone when you sign in."}
        </CardDescription>
      </CardHeader>
      <CardContent>
        {me.mfaEnabled ? (
          <Badge>On</Badge>
        ) : enrolling ? (
          <div className="max-w-sm">
            <MfaEnrollment
              onComplete={() => {
                setEnrolling(false);
                toast.success("MFA is on.");
                void authMe()
                  .then((r) => setMe(r.data))
                  .catch(() => setMe({ ...me, mfaEnabled: true }));
              }}
            />
          </div>
        ) : (
          <Button onClick={() => setEnrolling(true)}>Set up MFA</Button>
        )}
      </CardContent>
    </Card>
  );
}

function Sessions() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const clear = useAuthStore((s) => s.clear);
  const sessions = useAuthSessions();
  const revoke = useAuthRevokeSession({
    mutation: { onSuccess: () => queryClient.invalidateQueries({ queryKey: getAuthSessionsQueryKey() }) },
  });
  const [ending, setEnding] = useState(false);
  const rows = sessions.data?.data ?? [];

  // Ends every other session until a fresh list shows none left, then this one. Any failure
  // stops here and says so: the user must not think they are signed out everywhere when they
  // are not.
  const signOutEverywhere = async () => {
    setEnding(true);
    try {
      let clean = false;
      for (let pass = 0; pass < 5 && !clean; pass++) {
        const others = (await authSessions()).data.filter((s) => !s.current);
        clean = others.length === 0;
        for (const s of others) {
          await authRevokeSession(s.id).catch((error: unknown) => {
            // Already ended (expired or revoked meanwhile) is what we wanted.
            if (toApiError(error).status !== 404) throw error;
          });
        }
      }
      if (!clean) throw new Error("sessions keep appearing");
      await authLogout();
    } catch {
      setEnding(false);
      void queryClient.invalidateQueries({ queryKey: getAuthSessionsQueryKey() });
      toast.error("Could not sign out everywhere. Check the list below and try again.");
      return;
    }
    announceSignOut();
    clear();
    queryClient.clear();
    router.replace("/login");
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Where you are signed in</CardTitle>
      </CardHeader>
      <CardContent className="grid gap-4">
        {sessions.isLoading ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Browser</TableHead>
                <TableHead>IP address</TableHead>
                <TableHead>Last active</TableHead>
                <TableHead className="sr-only">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((s) => (
                <TableRow key={s.id}>
                  <TableCell className="max-w-xs truncate" title={s.userAgent ?? undefined}>
                    {s.userAgent ?? "Unknown"} {s.current ? <Badge variant="secondary">This browser</Badge> : null}
                  </TableCell>
                  <TableCell>{s.ipAddress ?? "—"}</TableCell>
                  <TableCell>{formatDateTime(s.lastSeenAt)}</TableCell>
                  <TableCell className="text-right">
                    {s.current ? null : (
                      <Button variant="outline" size="sm" disabled={revoke.isPending}
                        onClick={() => revoke.mutate({ sessionId: s.id })}>
                        Sign out
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        <div>
          <Button variant="outline" disabled={ending || !sessions.isSuccess} onClick={() => void signOutEverywhere()}>
            Sign out everywhere
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
