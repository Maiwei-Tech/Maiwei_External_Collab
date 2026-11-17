import type { Candidate, ProgressItem } from "@/api/purchase-collaboration";

// Only shared work states and the current actor's private bookmark enter here.
export function candidateProgress(
  product: Candidate,
  warehouse: string,
  rows: ProgressItem[]
) {
  const states = rows.filter(row => row.sku === product.sku);
  const negotiators = states.filter(row => row.assignee_id !== null);
  const attention_task =
    states.find(
      row =>
        row.assignee_id === null &&
        row.group_key === warehouse &&
        row.currency === product.currency &&
        row.supplier_key === String(product.supplier_id)
    ) || null;
  return {
    negotiators,
    attention_task,
    active_task: negotiators[0] || attention_task
  };
}

export function currentAttention(previous: number, incoming?: number) {
  return incoming === undefined || incoming >= previous;
}
