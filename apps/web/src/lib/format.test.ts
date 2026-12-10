import { describe, expect, it } from "vitest";

import { formatDate, formatDateTime } from "@/lib/format";

describe("dates", () => {
  it("formats as DD-MMM-YYYY in Indian time", () => {
    // 2026-03-06 20:00 UTC is 07-Mar-2026 01:30 in India.
    expect(formatDate("2026-03-06T20:00:00Z")).toBe("07-Mar-2026");
    expect(formatDateTime("2026-03-06T20:00:00Z")).toBe("07-Mar-2026 01:30");
  });

  it("shows a dash for missing or bad values", () => {
    expect(formatDate(null)).toBe("—");
    expect(formatDateTime("not a date")).toBe("—");
  });
});
