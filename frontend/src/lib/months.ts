// Calendar-month helpers for dashboard totals. Months are counted in the
// restaurant's own time zone, so an order at 11:30 PM on the 31st lands in that
// month rather than the next one. A month key is "YYYY-MM".

/** The "YYYY-MM" month an ISO timestamp falls in, in `timeZone`. */
export function monthKey(iso: string | undefined | null, timeZone?: string): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  let parts: Intl.DateTimeFormatPart[];
  try {
    parts = new Intl.DateTimeFormat("en-US", { timeZone, year: "numeric", month: "2-digit" }).formatToParts(d);
  } catch {
    // Unknown time zone name: fall back to the browser's.
    parts = new Intl.DateTimeFormat("en-US", { year: "numeric", month: "2-digit" }).formatToParts(d);
  }
  const year = parts.find((p) => p.type === "year")?.value;
  const month = parts.find((p) => p.type === "month")?.value;
  return year && month ? `${year}-${month}` : null;
}

/** The current month in `timeZone`. `now` is injectable for tests. */
export function currentMonthKey(timeZone?: string, now: Date = new Date()): string {
  return monthKey(now.toISOString(), timeZone) as string;
}

/** "December 2026" for "2026-12". */
export function monthLabel(key: string): string {
  const [y, m] = key.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, 15)).toLocaleString("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
}

/** Month keys to offer in a picker: the current month plus every month with data, newest first. */
export function monthOptions(keys: Array<string | null>, current: string): string[] {
  const set = new Set<string>([current]);
  keys.forEach((k) => k && set.add(k));
  return [...set].sort().reverse();
}
