"use client";

import { ChevronDown, LogOut, UserRound } from "lucide-react";
import Link from "next/link";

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
import { useAuthStore } from "@/stores/authStore";

export const ROLE_LABEL: Record<string, string> = {
  admin: "Admin",
  analyst: "Analyst",
  viewer: "Viewer",
};

export function TopBar({ onSignOut }: { onSignOut: () => void }) {
  const me = useAuthStore((s) => s.me);
  if (!me) return null;
  return (
    <header className="sticky top-0 z-10 flex h-14 shrink-0 items-center gap-3 border-b bg-background px-4 md:px-6">
      <MobileNav />
      {/* The sidebar, which holds the logo, is hidden on narrow screens. */}
      <div className="shrink-0 md:hidden">
        <BrandMark />
      </div>
      <div className="flex-1" />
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
