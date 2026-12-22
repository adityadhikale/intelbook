"use client";

// Sign out after the idle limit (a setting, 2 hours by default) without interaction, with a
// 60-second warning (PLAN.md §19.4).
// Activity in any IntelBook tab counts: the last activity time is shared through
// localStorage (a timestamp only). While the user is active, the session is kept alive on
// the server with an occasional API call, because the server's idle limit counts API
// activity, not mouse movement.
import { useCallback, useEffect, useRef, useState } from "react";

export const IDLE_LIMIT_MS = 120 * 60_000;
export const WARNING_MS = 60_000;
const KEEP_ALIVE_EVERY_MS = 5 * 60_000; // more often under a short limit, see below
// Longer than the server's own 60 s step for recording activity, so every call is recorded.
const KEEP_ALIVE_AT_LEAST_MS = 65_000;
const STORAGE_KEY = "intelbook-last-activity";
const LIMIT_KEY = "intelbook-idle-limit";
const EVENTS = ["mousemove", "mousedown", "keydown", "scroll", "touchstart", "wheel"] as const;

function readShared(): number {
  try {
    return Number(window.localStorage.getItem(STORAGE_KEY)) || 0;
  } catch {
    return 0;
  }
}

/** The limit last learned by any tab: a tab left alone must not sign the others out early. */
function readLimit(own: number): number {
  try {
    return Number(window.localStorage.getItem(LIMIT_KEY)) || own;
  } catch {
    return own;
  }
}

function writeLimit(limit: number): void {
  try {
    window.localStorage.setItem(LIMIT_KEY, String(limit));
  } catch {
    // Storage blocked: this tab keeps its own limit.
  }
}

function writeShared(at: number): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, String(at));
  } catch {
    // Storage blocked: this tab still tracks its own activity.
  }
}

interface Options {
  onIdle: () => void;
  keepAlive: () => void;
  enabled?: boolean;
  limitMs?: number;
  now?: () => number;
}

export function useIdleTimer({ onIdle, keepAlive, enabled = true, limitMs = IDLE_LIMIT_MS, now = Date.now }: Options) {
  const lastActivity = useRef(now());
  const lastKeepAlive = useRef(now());
  const lastShared = useRef(0);
  const [secondsLeft, setSecondsLeft] = useState<number | null>(null);
  const onIdleRef = useRef(onIdle);
  const keepAliveRef = useRef(keepAlive);
  onIdleRef.current = onIdle;
  keepAliveRef.current = keepAlive;

  const markActive = useCallback(() => {
    const at = now();
    lastActivity.current = at;
    if (at - lastShared.current > 15_000) {
      lastShared.current = at;
      writeShared(at);
    }
    // The server's clock may run behind real activity by one interval, so a short limit
    // needs a short interval (about a minute at the lowest limit, 15 minutes).
    const every = Math.max(KEEP_ALIVE_AT_LEAST_MS, readLimit(limitMs) / 15);
    if (at - lastKeepAlive.current > Math.min(KEEP_ALIVE_EVERY_MS, every)) {
      lastKeepAlive.current = at;
      keepAliveRef.current();
    }
  }, [limitMs, now]);

  /** "Stay signed in" in the warning dialog. */
  const stayActive = useCallback(() => {
    lastKeepAlive.current = 0; // force a keep-alive call now
    markActive();
    setSecondsLeft(null);
  }, [markActive]);

  useEffect(() => {
    if (!enabled) return;
    writeLimit(limitMs);
    lastActivity.current = now();
    writeShared(lastActivity.current);
    // While the warning is showing, only the dialog's button keeps the session.
    const handler = () => {
      if (now() - Math.max(lastActivity.current, readShared()) < readLimit(limitMs) - WARNING_MS) {
        markActive();
      }
    };
    for (const event of EVENTS) window.addEventListener(event, handler, { passive: true });
    const tick = window.setInterval(() => {
      const idleFor = now() - Math.max(lastActivity.current, readShared());
      const limit = readLimit(limitMs);
      if (idleFor >= limit) {
        window.clearInterval(tick);
        setSecondsLeft(null);
        onIdleRef.current();
      } else if (idleFor >= limit - WARNING_MS) {
        setSecondsLeft(Math.ceil((limit - idleFor) / 1000));
      } else {
        setSecondsLeft(null);
      }
    }, 1000);
    return () => {
      for (const event of EVENTS) window.removeEventListener(event, handler);
      window.clearInterval(tick);
    };
  }, [enabled, limitMs, markActive, now]);

  return { secondsLeft, stayActive, limitMinutes: readLimit(limitMs) / 60_000 };
}
