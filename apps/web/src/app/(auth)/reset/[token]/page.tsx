"use client";

import { use } from "react";

import { useAuthPasswordReset } from "@/api/generated/intelbook";
import { LinkFlow } from "@/components/auth/LinkFlow";

export default function ResetPage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = use(params);
  const reset = useAuthPasswordReset({ mutation: { meta: { silent: true } } });
  return (
    <LinkFlow
      title="Set a new password"
      description="Choose a new password for your IntelBook account."
      pending={reset.isPending}
      error={reset.error}
      submit={async (password) => (await reset.mutateAsync({ data: { token, password } })).data ?? null}
    />
  );
}
