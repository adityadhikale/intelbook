"use client";

import { MarketData } from "@/components/admin/MarketData";
import { RoleGuard } from "@/components/common/RoleGuard";

export default function AdminMarketDataPage() {
  return (
    <RoleGuard permission="view_market_data_status">
      <MarketData />
    </RoleGuard>
  );
}
