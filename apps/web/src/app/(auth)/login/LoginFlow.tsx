"use client";

// Sign-in (PLAN.md M1, screen 1): email and password, then the MFA code when the account
// has MFA. No sign-up and no forgot-password link: Admins send reset links.
import { zodResolver } from "@hookform/resolvers/zod";
import { ArrowRight, KeyRound, Lock, Mail } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { useAuthMfaVerify, useAuthToken } from "@/api/generated/intelbook";
import type { SessionOut } from "@/api/generated/model";
import { AuthCard } from "@/components/auth/AuthCard";
import { FormError, FormField } from "@/components/common/FormField";
import { Button } from "@/components/ui/button";
import { sessionFrom } from "@/lib/auth";
import { safeNext } from "@/lib/session";
import { toApiError } from "@/services/api";
import { useAuthStore } from "@/stores/authStore";

const credentialsSchema = z.object({
  email: z.string().trim().min(1, "Enter your email.").email("Enter a valid email."),
  password: z.string().min(1, "Enter your password."),
});
type Credentials = z.infer<typeof credentialsSchema>;

export function LoginFlow() {
  const router = useRouter();
  const params = useSearchParams();
  const setSession = useAuthStore((s) => s.setSession);
  const [ticket, setTicket] = useState<string | null>(null);
  const expired = params.get("reason") === "expired";
  const destination = safeNext(params.get("next")) ?? "/dashboard";

  const signedIn = (session: SessionOut) => {
    setSession(session);
    router.replace(destination);
  };

  if (ticket) {
    return <MfaStep ticket={ticket} onSignedIn={signedIn} onRestart={() => setTicket(null)} />;
  }
  return (
    <PasswordStep
      expired={expired}
      onSignedIn={signedIn}
      onMfaRequired={setTicket}
    />
  );
}

function PasswordStep({
  expired,
  onSignedIn,
  onMfaRequired,
}: {
  expired: boolean;
  onSignedIn: (session: SessionOut) => void;
  onMfaRequired: (ticket: string) => void;
}) {
  const signIn = useAuthToken({ mutation: { meta: { silent: true } } });
  const form = useForm<Credentials>({
    resolver: zodResolver(credentialsSchema),
    defaultValues: { email: "", password: "" },
  });
  const { errors } = form.formState;

  const submit = form.handleSubmit((values) =>
    signIn.mutate(
      { data: { email: values.email, password: values.password } },
      {
        onSuccess: ({ data }) => {
          const session = sessionFrom(data);
          if (session) onSignedIn(session);
          else if (data.mfaRequired && data.mfaTicket) onMfaRequired(data.mfaTicket);
        },
        onError: () => form.resetField("password"),
      },
    ),
  );

  return (
    <AuthCard title="Sign in to your account" description="Use the email your IntelBook invitation was sent to.">
      <form className="grid gap-4" noValidate onSubmit={submit}>
        {expired && !signIn.isError ? (
          <p role="status" className="rounded-md border bg-muted px-3 py-2 text-sm">
            Your session expired. Please sign in again.
          </p>
        ) : null}
        <FormError message={signIn.isError ? toApiError(signIn.error).message : null} />
        <FormField
          id="email"
          label="Email"
          placeholder="Enter your work email"
          type="email"
          icon={Mail}
          autoComplete="username"
          autoFocus
          error={errors.email?.message}
          {...form.register("email")}
        />
        <FormField
          id="password"
          label="Password"
          placeholder="Enter your password"
          type="password"
          icon={Lock}
          autoComplete="current-password"
          error={errors.password?.message}
          {...form.register("password")}
        />
        <Button type="submit" size="lg" className="mt-1" disabled={signIn.isPending}>
          {signIn.isPending ? "Signing in…" : (
            <>
              Sign in
              <ArrowRight aria-hidden="true" />
            </>
          )}
        </Button>
        <p className="text-center text-sm text-muted-foreground">
          Forgotten your password? Ask an IntelBook Admin to send you a reset link.
        </p>
      </form>
    </AuthCard>
  );
}

function MfaStep({
  ticket,
  onSignedIn,
  onRestart,
}: {
  ticket: string;
  onSignedIn: (session: SessionOut) => void;
  onRestart: () => void;
}) {
  const verify = useAuthMfaVerify({ mutation: { meta: { silent: true } } });
  const [code, setCode] = useState("");
  const [useRecovery, setUseRecovery] = useState(false);
  const error = verify.isError ? toApiError(verify.error) : null;
  const ticketExpired = error?.code === "TICKET_INVALID";

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    verify.mutate(
      { data: { mfaTicket: ticket, code: code.trim() } },
      { onSuccess: ({ data }) => onSignedIn(data), onError: () => setCode("") },
    );
  };

  const valid = useRecovery ? /^[a-z0-9]{5}-?[a-z0-9]{5}$/i.test(code.trim()) : code.length === 6;

  return (
    <AuthCard
      title="Enter your code"
      description={
        useRecovery
          ? "Enter one of your recovery codes. Each code works once."
          : "Open your authenticator app and enter the 6-digit code for IntelBook."
      }
    >
      <form className="grid gap-4" noValidate onSubmit={submit}>
        <FormError message={error?.message} />
        {ticketExpired ? (
          <Button type="button" variant="outline" size="lg" onClick={onRestart}>
            Start again
          </Button>
        ) : (
          <>
            <FormField
              id="code"
              label={useRecovery ? "Recovery code" : "6-digit code"}
              placeholder={useRecovery ? "xxxxx-xxxxx" : "000000"}
              icon={KeyRound}
              inputMode={useRecovery ? "text" : "numeric"}
              autoComplete="one-time-code"
              autoFocus
              maxLength={useRecovery ? 11 : 6}
              value={code}
              onChange={(e) =>
                setCode(useRecovery ? e.target.value : e.target.value.replace(/\D/g, ""))
              }
            />
            <Button type="submit" size="lg" disabled={verify.isPending || !valid}>
              {verify.isPending ? "Checking…" : "Continue"}
            </Button>
            <Button
              type="button"
              variant="link"
              className="h-auto p-0 text-sm"
              onClick={() => {
                setUseRecovery(!useRecovery);
                setCode("");
              }}
            >
              {useRecovery ? "Use my authenticator app instead" : "Use a recovery code instead"}
            </Button>
          </>
        )}
      </form>
    </AuthCard>
  );
}
