"use client";

import { ArchiveRestore, Briefcase, ChartLine, ClipboardList, FileSpreadsheet, FileText, Home, ListTree, LogOut, Menu, Package, PanelLeftClose, PanelLeftOpen, ScrollText, Settings, Upload, UserRound, Users } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ComponentType } from "react";

import { BrandMark } from "@/components/layout/BrandMark";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { usePermissions } from "@/hooks/usePermissions";
import { cn } from "@/lib/utils";

interface NavItem {
  href: string;
  label: string;
  icon: ComponentType<{ className?: string }>;
  permission?: string;
}

// Screens are added here as they are built. Items a role cannot use are not rendered (§15).
const MAIN: NavItem[] = [
  { href: "/dashboard", label: "Firm Home", icon: Home },
  { href: "/clients", label: "Clients", icon: Briefcase, permission: "view_client_data" },
  { href: "/advisory", label: "Advisory", icon: ClipboardList, permission: "view_advisory" },
  { href: "/products", label: "Products", icon: Package, permission: "view_client_data" },
  { href: "/instruments", label: "Instruments", icon: ListTree, permission: "view_client_data" },
  { href: "/uploads", label: "Upload", icon: Upload, permission: "edit_in_portal" },
  { href: "/reports", label: "Reports", icon: FileText, permission: "generate_reports" },
];
const ADMIN: NavItem[] = [
  { href: "/admin/users", label: "Users", icon: Users, permission: "manage_users" },
  { href: "/admin/templates", label: "Templates", icon: FileSpreadsheet, permission: "manage_templates" },
  { href: "/admin/market-data", label: "Market data", icon: ChartLine, permission: "view_market_data_status" },
  { href: "/admin/settings", label: "Settings", icon: Settings, permission: "manage_settings" },
  { href: "/admin/audit-log", label: "Audit log", icon: ScrollText, permission: "view_audit_log" },
  { href: "/admin/restore", label: "Restore", icon: ArchiveRestore, permission: "restore_items" },
];

function useNav() {
  const { can } = usePermissions();
  return { main: MAIN.filter((item) => !item.permission || can(item.permission)), admin: ADMIN.filter((item) => !item.permission || can(item.permission)) };
}

/** The same pages as the sidebar, as a menu, below the width where the sidebar shows. */
export function MobileNav() {
  const { main, admin } = useNav();
  const item = (entry: NavItem) => {
    const Icon = entry.icon;
    return (
      <DropdownMenuItem key={entry.href} asChild>
        <Link href={entry.href}>
          <Icon className="size-4" />
          {entry.label}
        </Link>
      </DropdownMenuItem>
    );
  };
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon" className="md:hidden" aria-label="Open menu">
          <Menu className="size-4" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-56">
        {main.map(item)}
        {admin.length > 0 ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuLabel className="text-xs text-muted-foreground">Admin</DropdownMenuLabel>
            {admin.map(item)}
          </>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

const COLLAPSED_KEY = "intelbook.sidebar.collapsed";

/** Collapsed or open, remembered in this browser. */
export function useSidebarCollapsed() {
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return window.localStorage.getItem(COLLAPSED_KEY) === "1";
    } catch {
      return false; // storage blocked: start open
    }
  });
  const toggle = () => {
    const next = !collapsed;
    setCollapsed(next);
    try {
      window.localStorage.setItem(COLLAPSED_KEY, next ? "1" : "0");
    } catch {
      // storage blocked or full: the choice lasts for this page only
    }
  };
  return { collapsed, toggle };
}

const LINK =
  "flex items-center gap-3 rounded-md border border-transparent px-3 py-2 text-[13px] text-sidebar-foreground/70 outline-none transition-colors hover:bg-background hover:text-sidebar-foreground focus-visible:ring-2 focus-visible:ring-sidebar-foreground/70";

export function Sidebar({ onSignOut }: { onSignOut: () => void }) {
  const pathname = usePathname();
  const { main, admin } = useNav();
  const { collapsed, toggle } = useSidebarCollapsed();

  const link = (item: NavItem) => {
    const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
    const Icon = item.icon;
    return (
      <li key={item.href}>
        <Link
          href={item.href}
          aria-current={active ? "page" : undefined}
          title={collapsed ? item.label : undefined}
          className={cn(
            LINK,
            collapsed && "justify-center px-0",
            active && "border-sidebar-border bg-background font-medium text-sidebar-foreground",
          )}
        >
          <Icon className="size-4 shrink-0" />
          <span className={cn(collapsed && "sr-only")}>{item.label}</span>
        </Link>
      </li>
    );
  };

  return (
    <nav
      aria-label="Main"
      className={cn(
        "sticky top-0 hidden h-dvh shrink-0 flex-col border-r border-sidebar-border bg-sidebar text-sidebar-foreground transition-[width] duration-200 md:flex",
        collapsed ? "w-16" : "w-56",
      )}
    >
      {/* The height of the top bar. */}
      <div
        className={cn(
          "flex h-14 shrink-0 items-center border-b border-sidebar-border",
          collapsed ? "justify-center px-2" : "justify-between gap-2 pr-2 pl-4",
        )}
      >
        {collapsed ? null : (
          <Link href="/dashboard" className="rounded-md outline-none focus-visible:ring-2 focus-visible:ring-sidebar-foreground/70">
            <BrandMark size="xs" />
          </Link>
        )}
        <Button
          variant="ghost"
          size="icon"
          className="size-8 text-muted-foreground"
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          aria-expanded={!collapsed}
          onClick={toggle}
        >
          {collapsed ? <PanelLeftOpen className="size-4" /> : <PanelLeftClose className="size-4" />}
        </Button>
      </div>
      <div className="flex-1 overflow-y-auto px-2 pt-2 pb-4">
        <ul className="grid gap-1">{main.map(link)}</ul>
        {admin.length > 0 ? (
          <div className="mt-3 border-t border-sidebar-border pt-3">
            <p
              className={cn(
                "mb-1 px-3 text-xs font-medium uppercase tracking-wider text-muted-foreground",
                collapsed && "sr-only",
              )}
            >
              Admin
            </p>
            <ul className="grid gap-1">{admin.map(link)}</ul>
          </div>
        ) : null}
      </div>
      <ul className="grid shrink-0 gap-1 border-t border-sidebar-border p-2">
        {link({ href: "/profile", label: "Profile", icon: UserRound })}
        <li>
          <button
            type="button"
            onClick={onSignOut}
            title={collapsed ? "Sign out" : undefined}
            className={cn(LINK, "w-full", collapsed && "justify-center px-0")}
          >
            <LogOut className="size-4 shrink-0" />
            <span className={cn(collapsed && "sr-only")}>Sign out</span>
          </button>
        </li>
      </ul>
    </nav>
  );
}
