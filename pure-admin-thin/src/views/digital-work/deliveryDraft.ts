import type { DeliveryEvidence } from "@/api/digital-work";

export interface DeliveryDraftContext {
  userId: number;
  demandId: number;
  ownerId: number;
  deliveredAt: string | null;
}

export interface DeliveryDraft {
  delivery: DeliveryEvidence;
  reason: string;
  acceptance: string;
}

type DraftStorage = Pick<Storage, "getItem" | "setItem" | "removeItem">;

export function deliveryDraftKey(context: DeliveryDraftContext): string {
  return `digital-work:delivery-draft:1:${context.userId}:${context.demandId}:${context.ownerId}:${context.deliveredAt || "first"}`;
}

export function hasDeliveryDraft(value: DeliveryDraft): boolean {
  return !!(
    value.reason.trim() ||
    value.acceptance.trim() ||
    value.delivery.entry_url.trim() ||
    value.delivery.entry_note.trim() ||
    value.delivery.screenshot_ids.length ||
    value.delivery.tests.some(
      test =>
        test.scenario.trim() ||
        test.steps.trim() ||
        test.expected.trim() ||
        test.actual.trim()
    )
  );
}

export function readDeliveryDraft(
  storage: DraftStorage,
  context: DeliveryDraftContext
): DeliveryDraft | null {
  try {
    const raw = storage.getItem(deliveryDraftKey(context));
    if (!raw || raw.length > 600_000) return null;
    const value = JSON.parse(raw);
    const evidence = value.delivery;
    if (
      typeof value.reason !== "string" ||
      value.reason.length > 2000 ||
      typeof value.acceptance !== "string" ||
      value.acceptance.length > 10000 ||
      !evidence ||
      typeof evidence.entry_url !== "string" ||
      evidence.entry_url.length > 2000 ||
      typeof evidence.entry_note !== "string" ||
      evidence.entry_note.length > 3000 ||
      !Array.isArray(evidence.screenshot_ids) ||
      evidence.screenshot_ids.length > 10 ||
      !evidence.screenshot_ids.every(
        (id: unknown) => Number.isInteger(id) && Number(id) > 0
      ) ||
      !Array.isArray(evidence.tests) ||
      evidence.tests.length > 50 ||
      !evidence.tests.every(
        (test: Record<string, unknown>) =>
          test &&
          ["scenario", "steps", "expected", "actual"].every(
            key =>
              typeof test[key] === "string" &&
              (test[key] as string).length <= (key === "scenario" ? 1000 : 3000)
          ) &&
          ["passed", "failed"].includes(String(test.result))
      )
    )
      return null;
    // 只恢复开发材料，认可勾选、验收结论和身份永不从存储恢复。
    return {
      reason: value.reason,
      acceptance: value.acceptance,
      delivery: {
        entry_url: evidence.entry_url,
        entry_note: evidence.entry_note,
        screenshot_ids: [...new Set<number>(evidence.screenshot_ids)],
        tests: evidence.tests.map((test: Record<string, string>) => ({
          scenario: test.scenario,
          steps: test.steps,
          expected: test.expected,
          actual: test.actual,
          result: test.result as "passed" | "failed"
        }))
      }
    };
  } catch {
    return null;
  }
}

export function writeDeliveryDraft(
  storage: DraftStorage,
  context: DeliveryDraftContext,
  value: DeliveryDraft
): boolean {
  try {
    if (hasDeliveryDraft(value))
      storage.setItem(deliveryDraftKey(context), JSON.stringify(value));
    else storage.removeItem(deliveryDraftKey(context));
    return true;
  } catch {
    return false;
  }
}

export function clearDeliveryDraft(
  storage: DraftStorage,
  context: DeliveryDraftContext
): void {
  try {
    storage.removeItem(deliveryDraftKey(context));
  } catch {
    /* 存储不可用不影响正式提交。 */
  }
}
