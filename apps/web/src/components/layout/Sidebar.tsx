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
            "flex items-center gap-2 rounded-md px-3 py-2 text-sm hover:bg-muted",
            active && "bg-muted font-medium",
          )}
        >
          <Icon className="size-4" />
          {item.label}
        </Link>
      </li>
    );
  };

  return (
    <nav aria-label="Main" className="hidden w-56 shrink-0 border-r bg-background p-4 md:block">
      <div className="mb-6 px-1">
        <BrandMark />
      </div>
      <ul className="grid gap-1">{main.map(link)}</ul>
      {admin.length > 0 ? (
        <>
          <p className="mt-6 mb-2 px-3 text-xs font-medium uppercase tracking-wide text-muted-foreground">
            Admin
          </p>
          <ul className="grid gap-1">{admin.map(link)}</ul>
        </>
      ) : null}
    </nav>
  );
}
