"use client";

// The signed-in frame (PLAN.md §19.2, §19.4): restores the session from the refresh cookie,
// loads /auth/me, refreshes the access token 30 s before it expires, signs out at the
// idle limit, and follows sign-outs in other tabs.
import { useQueryClient } from "@tanstack/react-query";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { authLogout, authMe, getAuthMeQueryKey } from "@/api/generated/intelbook";
import { IdleWarning } from "@/components/layout/IdleWarning";
import { Button } from "@/components/ui/button";
import { Sidebar } from "@/components/layout/Sidebar";
import { TopBar } from "@/components/layout/TopBar";
import { IDLE_LIMIT_MS, useIdleTimer } from "@/hooks/useIdleTimer";
import {
  announceSignOut,
  loginPath,
  onOtherTabSignOut,
  refreshSession,
  sessionExpired,
} from "@/lib/session";
import { REFRESH_LEAD_MS } from "@/services/api";
import { useAuthStore } from "@/stores/authStore";

export function AppShell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const queryClient = useQueryClient();
  const accessToken = useAuthStore((s) => s.accessToken);
  const expiresAt = useAuthStore((s) => s.expiresAt);
  const me = useAuthStore((s) => s.me);
  const setMe = useAuthStore((s) => s.setMe);
  const clear = useAuthStore((s) => s.clear);
  const [failed, setFailed] = useState(false);
  const [unreachable, setUnreachable] = useState(false);
  const [restoreAttempt, setRestoreAttempt] = useState(0);
  const [refreshAttempt, setRefreshAttempt] = useState(0);

  // 1. Restore the session on a fresh page load (the access token lives only in memory).
  useEffect(() => {
    if (useAuthStore.getState().accessToken) return;
    let cancelled = false;
    setUnreachable(false);
    void refreshSession().then((result) => {
      if (cancelled) return;
      if (result === "refused") {
        clear();
        router.replace(loginPath("expired", pathname + window.location.search));
      } else if (result === "unavailable") {
        setUnreachable(true); // the session may be fine: offer a retry, do not sign out
      }
    });
    return () => {
      cancelled = true;
    };
    // On first mount and on "Try again" only: later expiries are handled by the timer and the
    // interceptor.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [restoreAttempt]);

  // 2. Who am I, with role and permissions.
  useEffect(() => {
    if (!accessToken || me) return;
    let cancelled = false;
    queryClient
      .fetchQuery({ queryKey: getAuthMeQueryKey(), queryFn: ({ signal }) => authMe(undefined, signal) })
      .then((result) => {
        if (!cancelled) setMe(result.data);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [accessToken, me, queryClient, setMe]);

  // 3. Refresh 30 s before the access token expires. If the API cannot be reached, try again
  // every 10 s; the session itself is only ended when the API refuses the refresh.
  useEffect(() => {
    if (!expiresAt) return;
    const wait = refreshAttempt
      ? 10_000
      : Math.max(0, expiresAt - Date.now() - REFRESH_LEAD_MS);
    const timer = window.setTimeout(() => {
      void refreshSession().then((result) => {
        if (result === "refused") sessionExpired();
        else if (result === "unavailable") setRefreshAttempt((n) => n + 1);
        else setRefreshAttempt(0);
      });
    }, wait);
    return () => window.clearTimeout(timer);
  }, [expiresAt, refreshAttempt]);

  const leave = useCallback(
    (reason?: "expired") => {
      announceSignOut();
      clear();
      queryClient.clear();
      router.replace(loginPath(reason));
    },
    [clear, queryClient, router],
  );

  // Choosing "Sign out": only leave once the API has ended the session and cleared the
  // cookies, or the next person at this computer could be signed straight back in.
  const signOut = useCallback(async () => {
    try {
      await authLogout();
    } catch {
      toast.error("Could not sign out. Check your connection and try again.");
      return;
    }
    leave();
  }, [leave]);

  // Idle limit reached: the API also ends a session idle this long at its next refresh, so
  // leaving is safe even if the sign-out call fails.
  const idleSignOut = useCallback(async () => {
    try {
      await authLogout();
    } catch {
      // See above.
    }
    leave("expired");
  }, [leave]);

  // 4. Another tab signed out: leave too.
  useEffect(
    () =>
      onOtherTabSignOut(() => {
        clear();
        queryClient.clear();
        router.replace(loginPath());
      }),
    [clear, queryClient, router],
  );

  // 5. Idle limit.
  const idleMinutes = me?.idleTimeoutMinutes ?? IDLE_LIMIT_MS / 60_000;
  const { secondsLeft, stayActive, limitMinutes } = useIdleTimer({
    enabled: Boolean(me),
    limitMs: idleMinutes * 60_000,
    onIdle: () => void idleSignOut(),
    keepAlive: () => {
      // The answer carries the idle limit: an Admin may have changed it since this tab loaded.
      void authMe()
        .then(({ data }) => {
          const { me: current } = useAuthStore.getState();
          if (current && current.idleTimeoutMinutes !== data.idleTimeoutMinutes) {
            setMe({ ...current, idleTimeoutMinutes: data.idleTimeoutMinutes });
          }
        })
        .catch(() => undefined);
    },
  });

  if (unreachable) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-3 p-6 text-sm" role="alert">
        Cannot reach IntelBook. Check your connection and try again.
        <Button variant="outline" onClick={() => setRestoreAttempt((n) => n + 1)}>
          Try again
        </Button>
      </div>
    );
  }
  if (failed) {
    return (
      <div className="flex min-h-screen items-center justify-center p-6 text-sm">
        IntelBook could not load your account. Refresh the page to try again.
      </div>
    );
  }
  if (!me) {
    return (
      <div className="flex min-h-screen items-center justify-center p-6 text-sm text-muted-foreground" role="status">
        Loading IntelBook…
      </div>
    );
  }
  return (
    <div className="flex min-h-screen">
      <Sidebar onSignOut={() => void signOut()} />
      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar onSignOut={() => void signOut()} />
        <main className="flex-1 px-6 py-8 md:px-8">{children}</main>
      </div>
      <IdleWarning
        secondsLeft={secondsLeft}
        limitMinutes={limitMinutes}
        onStay={stayActive}
        onSignOut={() => void signOut()}
      />
    </div>
  );
}
