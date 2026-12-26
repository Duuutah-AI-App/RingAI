import type { Call, ScoreBreakdown } from "@/types";

const norm = (s?: string | null) => (s || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();

/** True when this order line is the item the caller accepted from the AI's upsell. */
export function isUpsellItem(call: Pick<Call, "analysis_json">, itemName?: string): boolean {
  const up = call.analysis_json?.upsell;
  if (!up?.accepted || !up.item || !itemName) return false;
  const a = norm(up.item);
  const b = norm(itemName);
  return !!a && !!b && (a === b || a.includes(b) || b.includes(a));
}

/** The quality rubric, in display order: label and maximum points. */
export const SCORE_PARTS: { key: keyof ScoreBreakdown; label: string; max: number }[] = [
  { key: "order_accuracy", label: "Order accuracy", max: 35 },
  { key: "task_completion", label: "Caller's goal met", max: 25 },
  { key: "understanding", label: "Understood first time", max: 15 },
  { key: "flow", label: "Smooth flow", max: 15 },
  { key: "tone", label: "Friendly tone", max: 10 },
];
