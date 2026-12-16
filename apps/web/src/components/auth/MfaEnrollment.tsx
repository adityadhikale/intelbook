"use client";

import QRCode from "qrcode";
import { useEffect, useRef, useState } from "react";

import { useAuthMfaConfirm, useAuthMfaEnroll } from "@/api/generated/intelbook";
import type { EnrollmentConfirmedOut } from "@/api/generated/model";
import { RecoveryCodes } from "@/components/auth/RecoveryCodes";
import { FormError, FormField } from "@/components/common/FormField";
import { Button } from "@/components/ui/button";
import { toApiError } from "@/services/api";

/**
 * TOTP set-up (PLAN.md M1): QR code and key, a code to confirm, then the recovery codes.
 * With `ticket` (Admins, straight after an emailed link) confirming also signs the user in;
 * without it the signed-in user's session is used.
 */
export function MfaEnrollment({
  ticket,
  onComplete,
}: {
  ticket?: string;
  onComplete: (confirmed: EnrollmentConfirmedOut) => void;
}) {
  const enroll = useAuthMfaEnroll({ mutation: { meta: { silent: true } } });
  const confirm = useAuthMfaConfirm({ mutation: { meta: { silent: true } } });
  const [qr, setQr] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [confirmed, setConfirmed] = useState<EnrollmentConfirmedOut | null>(null);
  const started = useRef(false);
  const secret = enroll.data?.data.secret;
  const uri = enroll.data?.data.otpauthUri;

  useEffect(() => {
    if (started.current) return; // one secret per visit, also under React strict mode
    started.current = true;
    enroll.mutate({ data: { enrollmentTicket: ticket ?? null } });
  }, [enroll, ticket]);

  useEffect(() => {
    if (!uri) return;
    // Drawn in the browser: the key never goes to any other service.
    void QRCode.toDataURL(uri, { margin: 1, width: 192 }).then(setQr);
  }, [uri]);

  if (confirmed) {
    return <RecoveryCodes codes={confirmed.recoveryCodes} onDone={() => onComplete(confirmed)} />;
  }
  if (enroll.isError) {
    return <FormError message={toApiError(enroll.error).message} />;
  }
  if (!secret) {
    return <p className="text-sm text-muted-foreground">Preparing MFA set-up…</p>;
  }

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    confirm.mutate(
      { data: { code: code.trim(), enrollmentTicket: ticket ?? null } },
      { onSuccess: (result) => setConfirmed(result.data) },
    );
  };

  return (
    <form className="grid gap-4" onSubmit={submit} noValidate>
      <ol className="list-decimal space-y-1 pl-5 text-sm">
        <li>Open an authenticator app on your phone (for example Microsoft or Google Authenticator).</li>
        <li>Scan the QR code, or enter the key by hand.</li>
        <li>Enter the 6-digit code the app shows.</li>
      </ol>
      <div className="flex flex-col items-center gap-2">
        {qr ? (
          // eslint-disable-next-line @next/next/no-img-element -- a generated data URL
          <img src={qr} width={192} height={192} alt="QR code for your authenticator app" />
        ) : null}
        <code className="break-all rounded bg-muted px-2 py-1 text-xs" aria-label="Set-up key">
          {secret.match(/.{1,4}/g)?.join(" ")}
        </code>
      </div>
      <FormError message={confirm.isError ? toApiError(confirm.error).message : null} />
      <FormField
        id="mfa-code"
        label="6-digit code"
        placeholder="000000"
        inputMode="numeric"
        autoComplete="one-time-code"
        maxLength={6}
        value={code}
        onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
      />
      <Button type="submit" size="lg" disabled={confirm.isPending || code.length !== 6}>
        {confirm.isPending ? "Checking…" : "Confirm"}
      </Button>
    </form>
  );
}
