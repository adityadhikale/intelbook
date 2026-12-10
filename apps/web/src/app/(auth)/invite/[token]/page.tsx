"use client";

import { use } from "react";

import { useAuthAcceptInvite } from "@/api/generated/intelbook";
import { LinkFlow } from "@/components/auth/LinkFlow";

export default function InvitePage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = use(params);
  const accept = useAuthAcceptInvite({ mutation: { meta: { silent: true } } });
  return (
    <LinkFlow
      title="Welcome to IntelBook"
      description="Choose a password to finish setting up your account."
      pending={accept.isPending}
      error={accept.error}
      submit={async (password) => (await accept.mutateAsync({ data: { token, password } })).data}
    />
  );
}
