import { useAuthStore } from "@/stores/authStore";

/**
 * UI gating from the permission list in /auth/me (PLAN.md §16, §19.4). This only decides
 * what to show; the API checks every request itself.
 */
export function usePermissions() {
  const me = useAuthStore((s) => s.me);
  const permissions = me?.permissions ?? [];
  return {
    role: me?.role ?? null,
    can: (permission: string) => permissions.includes(permission),
  };
}
