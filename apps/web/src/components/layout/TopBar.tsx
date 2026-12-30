"use client";

import { ChevronDown, LogOut, Search, UserRound } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Fragment, useState, type FormEvent } from "react";

import {
  useAccountsGetAccount,
  useClientsGetClient,
  useHoldersGetHolder,
  useInstrumentsGetInstrument,
  useProductsGetProduct,
} from "@/api/generated/intelbook";

import { BrandMark } from "@/components/layout/BrandMark";
import { MobileNav } from "@/components/layout/Sidebar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { usePermissions } from "@/hooks/usePermissions";
import { useAuthStore } from "@/stores/authStore";

export const ROLE_LABEL: Record<string, string> = {
  admin: "Admin",
  analyst: "Analyst",
  viewer: "Viewer",
};

const SECTION: Record<string, string> = {
  dashboard: "Firm Home",
  clients: "Clients",
  admin: "Admin",
  users: "Users",
  templates: "Templates",
  settings: "Settings",
  "audit-log": "Audit log",
  restore: "Restore",
  profile: "Profile",
  holders: "Holders",
  accounts: "Accounts",
  products: "Products",
  instruments: "Instruments",
  uploads: "Upload",
  reports: "Reports",
  performance: "Performance",
  advisory: "Advisory",
  consolidated: "Consolidated holdings",
};
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Where you are: IntelBook / Clients / CCL-000001. A client page shows its Client ID. */
function Breadcrumb() {
  const pathname = usePathname();
  const parts = pathname.split("/").filter(Boolean);
  const clientId = parts[0] === "clients" && parts[1] && UUID.test(parts[1]) ? parts[1] : "";
  const holderId = clientId && parts[2] === "holders" && parts[3] && UUID.test(parts[3]) ? parts[3] : "";
  const accountId =
    clientId && parts[2] === "accounts" && parts[3] && UUID.test(parts[3]) ? parts[3] : "";
  const client = useClientsGetClient(clientId, {
    // The page itself reports a failure; the breadcrumb just falls back to "Client".
    query: { enabled: Boolean(clientId), meta: { silent: true } },
  });
  const holder = useHoldersGetHolder(holderId, {
    query: { enabled: Boolean(holderId), meta: { silent: true } },
  });
  const account = useAccountsGetAccount(accountId, {
    query: { enabled: Boolean(accountId), meta: { silent: true } },
  });
  const productId = parts[0] === "products" && parts[1] && UUID.test(parts[1]) ? parts[1] : "";
  const instrumentId = parts[0] === "instruments" && parts[1] && UUID.test(parts[1]) ? parts[1] : "";
  const product = useProductsGetProduct(productId, {
    query: { enabled: Boolean(productId), meta: { silent: true } },
  });
  const instrument = useInstrumentsGetInstrument(instrumentId, {
    query: { enabled: Boolean(instrumentId), meta: { silent: true } },
  });
  const crumbs = parts.map((part, i) => ({
    href: `/${parts.slice(0, i + 1).join("/")}`,
    text:
      part === clientId
        ? (client.data?.data?.clientCode ?? "Client")
        : part === holderId
          ? (holder.data?.data?.holderCode ?? "Holder")
          : part === accountId
            ? (account.data?.data?.accountCode ?? "Account")
            : part === productId
              ? (product.data?.data?.name ?? "Product")
              : part === instrumentId
                ? (instrument.data?.data?.name ?? "Instrument")
                : parts[0] === "uploads" && i === 1 && UUID.test(part)
                  ? "Upload"
                  : (SECTION[part] ?? part),
  }));
  return (
    <nav aria-label="Breadcrumb" className="hidden min-w-0 items-center gap-2 text-[13px] font-medium md:flex">
      <span className="text-muted-foreground">IntelBook</span>
      {crumbs.map((crumb, i) => (
        <Fragment key={crumb.href}>
          <span aria-hidden="true" className="text-muted-foreground">/</span>
          {i === crumbs.length - 1 ? (
            <span aria-current="page" className="truncate tabular-nums">{crumb.text}</span>
          ) : (SECTION[parts[i]] || parts[i] === clientId) && !["admin", "holders", "accounts"].includes(parts[i]) ? (
            <Link href={crumb.href} className="text-muted-foreground hover:text-foreground">{crumb.text}</Link>
          ) : (
            <span className="text-muted-foreground">{crumb.text}</span>
          )}
        </Fragment>
      ))}
    </nav>
  );
}

/** Finds a client from any page: opens the Clients list filtered by the words typed. */
function ClientSearch() {
  const router = useRouter();
  const [text, setText] = useState("");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const q = text.trim();
    // A fresh "n" on every search, so searching the same words again still applies them.
    const params = new URLSearchParams({ n: String(Date.now()) });
    if (q) params.set("q", q);
    router.push(`/clients?${params.toString()}`);
    setText("");
  };
  return (
    <form role="search" onSubmit={submit} className="mx-auto w-full max-w-md">
      <div className="relative">
        <Search aria-hidden="true" className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input
          type="search"
          aria-label="Find a client"
          placeholder="Search clients by name or Client ID"
          className="h-9 bg-muted/60 pl-9 focus-visible:bg-background"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </div>
    </form>
  );
}

export function TopBar({ onSignOut }: { onSignOut: () => void }) {
  const me = useAuthStore((s) => s.me);
  const { can } = usePermissions();
  if (!me) return null;
  const canSearch = can("view_client_data");
  return (
    <header className="sticky top-0 z-10 flex h-14 shrink-0 items-center gap-3 border-b bg-background px-4 md:px-8">
      <MobileNav />
      {/* The sidebar, which holds the logo, is hidden on narrow screens. */}
      <div className="shrink-0 md:hidden">
        <BrandMark size="xs" />
      </div>
      <Breadcrumb />
      <div className="flex min-w-0 flex-1 justify-center px-2">{canSearch ? <ClientSearch /> : null}</div>
      <Badge variant="secondary" className="hidden sm:inline-flex">
        {ROLE_LABEL[me.role] ?? me.role}
      </Badge>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" className="gap-2" aria-label={`Account: ${me.fullName}`}>
            <UserRound className="size-4" />
            {/* Icon only on phones, so the bar never runs wider than the screen. */}
            <span className="hidden max-w-48 truncate sm:inline">{me.fullName}</span>
            <ChevronDown className="size-4" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-56">
          <DropdownMenuLabel className="truncate font-normal text-muted-foreground">{me.email}</DropdownMenuLabel>
          <DropdownMenuSeparator />
          <DropdownMenuItem asChild>
            <Link href="/profile">
              <UserRound className="size-4" />
              Profile
            </Link>
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={onSignOut}>
            <LogOut className="size-4" />
            Sign out
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </header>
  );
}
