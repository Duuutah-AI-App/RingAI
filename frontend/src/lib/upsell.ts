import type { Call } from "@/types";

const norm = (s?: string | null) => (s || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();

/** True when this order line is the item the caller accepted from the AI's upsell. */
export function isUpsellItem(call: Pick<Call, "analysis_json">, itemName?: string): boolean {
  const up = call.analysis_json?.upsell;
  if (!up?.accepted || !up.item || !itemName) return false;
  const a = norm(up.item);
  const b = norm(itemName);
  return !!a && !!b && (a === b || a.includes(b) || b.includes(a));
}
