import { describe, it, expect } from "vitest";
import { currentMonthKey, monthKey, monthLabel, monthOptions } from "@/lib/months";
import { isUpsellItem } from "@/lib/upsell";

describe("calendar months", () => {
  it("puts a late-night order in the restaurant's own month", () => {
    // 11:30 PM Nov 30 in Chicago is 05:30 Dec 1 UTC.
    expect(monthKey("2026-12-01T05:30:00Z", "America/Chicago")).toBe("2026-11");
    expect(monthKey("2026-12-01T05:30:00Z", "UTC")).toBe("2026-12");
  });

  it("starts a new month on the 1st", () => {
    expect(currentMonthKey("UTC", new Date("2027-01-01T00:00:01Z"))).toBe("2027-01");
    expect(currentMonthKey("UTC", new Date("2026-12-31T23:59:59Z"))).toBe("2026-12");
  });

  it("handles missing or bad input", () => {
    expect(monthKey(undefined)).toBeNull();
    expect(monthKey("not a date")).toBeNull();
    expect(monthKey("2026-12-01T05:30:00Z", "Not/AZone")).toMatch(/^2026-1[12]$/);
  });

  it("labels and orders the picker months, newest first, always including this month", () => {
    expect(monthLabel("2026-05")).toBe("May 2026");
    expect(monthOptions(["2026-05", null, "2026-11", "2026-05"], "2026-12")).toEqual(["2026-12", "2026-11", "2026-05"]);
  });
});

describe("isUpsellItem", () => {
  const call = { analysis_json: { upsell: { offered: true, item: "Mango Lassi", accepted: true } } };
  it("matches the accepted upsell line, ignoring case and spacing", () => {
    expect(isUpsellItem(call, "mango  lassi ")).toBe(true);
    expect(isUpsellItem(call, "Chicken Burger")).toBe(false);
  });
  it("ignores declined or missing upsells", () => {
    expect(isUpsellItem({ analysis_json: { upsell: { item: "Mango Lassi", accepted: false } } }, "Mango Lassi")).toBe(false);
    expect(isUpsellItem({}, "Mango Lassi")).toBe(false);
  });
});
