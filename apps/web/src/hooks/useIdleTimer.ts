"use client";

// Sign out after 30 minutes without interaction, with a 60-second warning (PLAN.md §19.4).
// Activity in any IntelBook tab counts: the last activity time is shared through
// localStorage (a timestamp only). While the user is active, the session is kept alive on
// the server with an occasional API call, because the server's idle limit counts API
// activity, not mouse movement.
import { useCallback, useEffect, useRef, useState } from "react";

export const IDLE_LIMIT_MS = 30 * 60_000;
export const WARNING_MS = 60_000;
const KEEP_ALIVE_EVERY_MS = 5 * 60_000;
const STORAGE_KEY = "intelbook-last-activity";
const EVENTS = ["mousemove", "mousedown", "keydown", "scroll", "touchstart", "wheel"] as const;

function readShared(): number {
  try {
    return Number(window.localStorage.getItem(STORAGE_KEY)) || 0;
  } catch {
    return 0;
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
  now?: () => number;
}

export function useIdleTimer({ onIdle, keepAlive, enabled = true, now = Date.now }: Options) {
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
    if (at - lastKeepAlive.current > KEEP_ALIVE_EVERY_MS) {
      lastKeepAlive.current = at;
      keepAliveRef.current();
    }
  }, [now]);

  /** "Stay signed in" in the warning dialog. */
  const stayActive = useCallback(() => {
    lastKeepAlive.current = 0; // force a keep-alive call now
    markActive();
    setSecondsLeft(null);
  }, [markActive]);

  useEffect(() => {
    if (!enabled) return;
    lastActivity.current = now();
    writeShared(lastActivity.current);
    // While the warning is showing, only the dialog's button keeps the session.
    const handler = () => {
      if (now() - Math.max(lastActivity.current, readShared()) < IDLE_LIMIT_MS - WARNING_MS) {
        markActive();
      }
    };
    for (const event of EVENTS) window.addEventListener(event, handler, { passive: true });
    const tick = window.setInterval(() => {
      const idleFor = now() - Math.max(lastActivity.current, readShared());
      if (idleFor >= IDLE_LIMIT_MS) {
        window.clearInterval(tick);
        setSecondsLeft(null);
        onIdleRef.current();
      } else if (idleFor >= IDLE_LIMIT_MS - WARNING_MS) {
        setSecondsLeft(Math.ceil((IDLE_LIMIT_MS - idleFor) / 1000));
      } else {
        setSecondsLeft(null);
      }
    }, 1000);
    return () => {
      for (const event of EVENTS) window.removeEventListener(event, handler);
      window.clearInterval(tick);
    };
  }, [enabled, markActive, now]);

  return { secondsLeft, stayActive };
}
