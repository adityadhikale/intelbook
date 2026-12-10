import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { IDLE_LIMIT_MS, WARNING_MS, useIdleTimer } from "@/hooks/useIdleTimer";

beforeEach(() => {
  vi.useFakeTimers();
  window.localStorage.clear();
});
afterEach(() => vi.useRealTimers());

function setup() {
  const onIdle = vi.fn();
  const keepAlive = vi.fn();
  const hook = renderHook(() => useIdleTimer({ onIdle, keepAlive }));
  return { onIdle, keepAlive, hook };
}

describe("useIdleTimer", () => {
  it("warns a minute before and signs out after 30 idle minutes", () => {
    const { onIdle, hook } = setup();
    act(() => vi.advanceTimersByTime(IDLE_LIMIT_MS - WARNING_MS + 1000));
    expect(hook.result.current.secondsLeft).toBeGreaterThan(0);
    expect(hook.result.current.secondsLeft).toBeLessThanOrEqual(60);
    expect(onIdle).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(WARNING_MS));
    expect(onIdle).toHaveBeenCalledOnce();
  });

  it("activity resets the clock and keeps the server session alive", () => {
    const { onIdle, keepAlive, hook } = setup();
    act(() => vi.advanceTimersByTime(20 * 60_000));
    act(() => {
      window.dispatchEvent(new Event("keydown"));
    });
    expect(keepAlive).toHaveBeenCalledOnce();
    act(() => vi.advanceTimersByTime(20 * 60_000));
    expect(onIdle).not.toHaveBeenCalled();
    expect(hook.result.current.secondsLeft).toBeNull();
  });

  it("activity in another tab counts", () => {
    const { onIdle } = setup();
    act(() => vi.advanceTimersByTime(25 * 60_000));
    window.localStorage.setItem("intelbook-last-activity", String(Date.now()));
    act(() => vi.advanceTimersByTime(10 * 60_000));
    expect(onIdle).not.toHaveBeenCalled();
  });

  it("only the dialog button keeps the session once the warning shows", () => {
    const { onIdle, hook } = setup();
    act(() => vi.advanceTimersByTime(IDLE_LIMIT_MS - WARNING_MS + 1000));
    act(() => {
      window.dispatchEvent(new Event("mousemove"));
    });
    expect(hook.result.current.secondsLeft).not.toBeNull();
    act(() => hook.result.current.stayActive());
    expect(hook.result.current.secondsLeft).toBeNull();
    act(() => vi.advanceTimersByTime(WARNING_MS * 2));
    expect(onIdle).not.toHaveBeenCalled();
  });
});
