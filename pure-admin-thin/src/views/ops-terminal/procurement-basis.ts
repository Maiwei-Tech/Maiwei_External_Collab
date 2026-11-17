import type { OpsProductRow } from "@/api/ops-terminal";

const text = (value: unknown) =>
  typeof value === "string" ? value.trim().toLowerCase() : "";
export function procurementBasisFor(row?: OpsProductRow | null) {
  const advice = row?.executionAdvice;
  const evidence = advice?.procurement.calculationEvidence;
  const absent = { evidence: null, channelsVerified: false, note: "" };
  if (!row || !advice || !evidence) return absent;
  if (
    evidence.version !== "snapshot-procurement-basis-v1" ||
    evidence.source.mode !== "saved_snapshot" ||
    !Number.isInteger(evidence.source.snapshotId) ||
    evidence.source.snapshotId! <= 0 ||
    evidence.source.snapshotId !== advice.identity.snapshotId ||
    (typeof row.id === "number" &&
      row.id > 0 &&
      evidence.source.snapshotId !== row.id) ||
    !text(evidence.source.snapshotDate) ||
    evidence.source.snapshotDate !== advice.identity.snapshotDate ||
    (text(row.snapshotDate) &&
      evidence.source.snapshotDate !== row.snapshotDate) ||
    !text(evidence.source.table) ||
    evidence.source.table !== advice.source.table ||
    ![
      [advice.identity.localSku, row.localSku],
      [advice.identity.asin, row.asin],
      [advice.identity.sellerSku, row.sku],
      [advice.identity.shop, row.shop]
    ].every(
      ([source, current]) => text(source) && text(source) === text(current)
    )
  )
    return {
      ...absent,
      note: "采购计算依据与当前商品或快照不一致，保留原正式建议。"
    };
  const channelsVerified =
    evidence.status !== "unavailable" &&
    evidence.checks.channels === true &&
    (["air", "kahang", "sea", "total"] as const).every(mode => {
      const value = evidence.formalChannels[mode];
      return (
        typeof value === "number" &&
        Number.isInteger(value) &&
        value >= 0 &&
        value === advice.procurement.formalChannels[mode]
      );
    });
  return { evidence, channelsVerified, note: "" };
}
