"use client";

// The pages reached from an emailed link (PLAN.md screen 2): set a password, then, for an
// Admin without MFA, set up MFA before anything else.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import type { SignInOut } from "@/api/generated/model";
import { AuthCard } from "@/components/auth/AuthCard";
import { MfaEnrollment } from "@/components/auth/MfaEnrollment";
import { PasswordSetForm } from "@/components/auth/PasswordSetForm";
import { Button } from "@/components/ui/button";
import { sessionFrom } from "@/lib/auth";
import { toApiError } from "@/services/api";
import { useAuthStore } from "@/stores/authStore";

interface LinkFlowProps {
  title: string;
  description: string;
  /** Sends the password; resolves to the sign-in result, or null (sign in yourself). */
  submit: (password: string) => Promise<SignInOut | null>;
  pending: boolean;
  error: unknown;
}

export function LinkFlow({ title, description, submit, pending, error }: LinkFlowProps) {
  const router = useRouter();
  const setSession = useAuthStore((s) => s.setSession);
  const [enrollTicket, setEnrollTicket] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const apiError = error ? toApiError(error) : null;
  const policyError = apiError?.code === "PASSWORD_POLICY" ? apiError.message : null;
  const linkInvalid = apiError && !policyError && apiError.status === 400;

  const onPassword = async (password: string) => {
    let result: SignInOut | null;
    try {
      result = await submit(password);
    } catch {
      return; // shown from `error`
    }
    const session = result ? sessionFrom(result) : null;
    if (session) {
      setSession(session);
      router.replace("/dashboard");
    } else if (result?.mfaEnrollmentRequired && result.enrollmentTicket) {
      setEnrollTicket(result.enrollmentTicket);
    } else {
      setDone(true);
    }
  };

  if (enrollTicket) {
    return (
      <AuthCard title="Set up MFA" description="Admins must use an authenticator app.">
        <MfaEnrollment
          ticket={enrollTicket}
          onComplete={(confirmed) => {
            const session = sessionFrom(confirmed);
            if (session) {
              setSession(session);
              router.replace("/dashboard");
            } else {
              router.replace("/login");
            }
          }}
        />
      </AuthCard>
    );
  }
  if (done) {
    return (
      <AuthCard title="Password set" description="Sign in with your new password.">
        <Button asChild size="lg" className="w-full">
          <Link href="/login">Go to sign in</Link>
        </Button>
      </AuthCard>
    );
  }
  if (linkInvalid) {
    return (
      <AuthCard title={title} description={apiError.message}>
        <Button asChild variant="outline" className="w-full">
          <Link href="/login">Go to sign in</Link>
        </Button>
      </AuthCard>
    );
  }
  return (
    <AuthCard title={title} description={description}>
      <PasswordSetForm
        onSubmit={(password) => void onPassword(password)}
        pending={pending}
        serverError={apiError && !policyError ? apiError.message : null}
        fieldError={policyError}
      />
    </AuthCard>
  );
}
