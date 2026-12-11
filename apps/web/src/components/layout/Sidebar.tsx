"use client";

import { Home, Menu, Users } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ComponentType } from "react";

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
const MAIN: NavItem[] = [{ href: "/dashboard", label: "Firm Home", icon: Home }];
const ADMIN: NavItem[] = [
  { href: "/admin/users", label: "Users", icon: Users, permission: "manage_users" },
];

function useNav() {
  const { can } = usePermissions();
  return { main: MAIN, admin: ADMIN.filter((item) => !item.permission || can(item.permission)) };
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

export function Sidebar() {
  const pathname = usePathname();
  const { main, admin } = useNav();

  const link = (item: NavItem) => {
    const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
    const Icon = item.icon;
    return (
      <li key={item.href}>
        <Link
          href={item.href}
          aria-current={active ? "page" : undefined}
          className={cn(
            "flex items-center gap-2.5 rounded-md px-3 py-2 text-sm text-sidebar-foreground/75 outline-none transition-colors hover:bg-sidebar-accent hover:text-sidebar-foreground focus-visible:ring-2 focus-visible:ring-sidebar-foreground/70",
            active && "bg-sidebar-accent font-medium text-sidebar-foreground",
          )}
        >
          <Icon className="size-4 shrink-0" />
          {item.label}
        </Link>
      </li>
    );
  };

  return (
    <nav
      aria-label="Main"
      className="sticky top-0 hidden h-dvh w-56 shrink-0 flex-col border-r border-sidebar-border bg-sidebar text-sidebar-foreground md:flex"
    >
      {/* The height of the top bar; the logo lines up with the link text below. */}
      <div className="flex h-14 shrink-0 items-center px-6">
        <BrandMark />
      </div>
      <div className="flex-1 overflow-y-auto px-3 pt-3 pb-4">
        <ul className="grid gap-1">{main.map(link)}</ul>
        {admin.length > 0 ? (
          <>
            <p className="mt-6 mb-1.5 px-3 text-xs font-medium uppercase tracking-wide text-muted-foreground">
              Admin
            </p>
            <ul className="grid gap-1">{admin.map(link)}</ul>
          </>
        ) : null}
      </div>
    </nav>
  );
}
