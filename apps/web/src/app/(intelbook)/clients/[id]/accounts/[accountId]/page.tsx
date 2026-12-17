"use client";

import { use } from "react";

import { AccountOverview } from "@/components/accounts/AccountOverview";

export default function AccountPage({ params }: { params: Promise<{ id: string; accountId: string }> }) {
  const { id, accountId } = use(params);
  return <AccountOverview clientId={id} accountId={accountId} />;
}
