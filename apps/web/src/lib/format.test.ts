import { describe, expect, it } from "vitest";

import { formatChange, formatDate, formatDateTime, formatNumber } from "@/lib/format";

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

describe("numbers", () => {
  it("groups in the Indian way and drops trailing zeros", () => {
    expect(formatNumber("1234567.5000")).toBe("12,34,567.5");
    expect(formatNumber(0)).toBe("0");
    expect(formatNumber(null)).toBe("—");
    expect(formatNumber("")).toBe("—");
    expect(formatNumber("not a number")).toBe("not a number");
  });
  it("gives the change in rupees and in percent", () => {
    expect(formatChange("2400", "1620")).toEqual({ amount: "-780", percent: "-32.5%" });
    expect(formatChange("1000", "1500")).toEqual({ amount: "+500", percent: "+50.0%" });
    expect(formatChange(null, "700")).toEqual({ amount: "—", percent: "—" });
    expect(formatChange("0", "700")).toEqual({ amount: "+700", percent: "—" });
    expect(formatChange("1.00004", "1")).toEqual({ amount: "0", percent: "-0.0%" }); // not "-0"
    expect(formatNumber("10.00400000", 8)).toBe("10.004");
    expect(formatNumber("0.0123", 8)).toBe("0.0123");
  });
});
