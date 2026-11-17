import type { ResupplyLogisticsRequest } from "@/api/warehouse-exception";

export type LogisticsDraft = {
  tracking_no: string;
  note: string;
  quantity: string;
};
export type PendingLogistics = {
  user_id: number;
  resolution_id: number;
  body: ResupplyLogisticsRequest;
  conflict: boolean;
};
export const blankLogisticsDraft = (): LogisticsDraft => ({
  tracking_no: "",
  note: "",
  quantity: ""
});
export function logisticsQuantity(value: string): number | null {
  if (!value.trim()) return null;
  if (!/^\d+$/.test(value.trim()))
    throw new Error("本票安排补发请填写正整数，或留空");
  const number = Number(value);
  if (!Number.isSafeInteger(number) || number <= 0)
    throw new Error("本票安排补发请填写正整数，或留空");
  if (number > 2147483647)
    throw new Error("本票安排补发数量不能超过2147483647，请核对填写内容");
  return number;
}
export function logisticsUuid(): string {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const parts = [...bytes].map(value => value.toString(16).padStart(2, "0"));
  return `${parts.slice(0, 4).join("")}-${parts.slice(4, 6).join("")}-${parts.slice(6, 8).join("")}-${parts.slice(8, 10).join("")}-${parts.slice(10).join("")}`;
}
export function logisticsKey(userId: number, resolutionId: number) {
  return `warehouse-resupply-logistics:${userId}:${resolutionId}`;
}
export function readPendingLogistics(
  storage: Pick<Storage, "getItem">,
  userId: number,
  resolutionId: number
): PendingLogistics | null {
  const raw = storage.getItem(logisticsKey(userId, resolutionId));
  if (!raw) return null;
  const pending = JSON.parse(raw) as PendingLogistics;
  if (
    pending.user_id !== userId ||
    pending.resolution_id !== resolutionId ||
    !pending.body?.request_id
  )
    throw new Error("原操作记录暂时无法核对，请保留本页并联系管理员");
  return pending;
}
export function persistPendingLogistics(
  storage: Pick<Storage, "setItem" | "getItem">,
  userId: number,
  resolutionId: number,
  pending: PendingLogistics
) {
  const key = logisticsKey(userId, resolutionId);
  const value = JSON.stringify(pending);
  storage.setItem(key, value);
  if (storage.getItem(key) !== value)
    throw new Error("本机未能保留本次操作，请恢复浏览器存储后再试");
}

/** 迟到的旧回执只能清自己的凭据，不能删掉同一意见后来发起的操作。 */
export function clearPendingLogistics(
  storage: Pick<Storage, "getItem" | "removeItem">,
  pending: PendingLogistics
) {
  const current = readPendingLogistics(
    storage,
    pending.user_id,
    pending.resolution_id
  );
  if (current?.body.request_id !== pending.body.request_id) return;
  storage.removeItem(logisticsKey(pending.user_id, pending.resolution_id));
}
