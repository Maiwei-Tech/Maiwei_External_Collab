import type { OpsProductRow, SaveOpsDecisionBody } from "@/api/ops-terminal";

export function prepareFeedbackWrite(
  row: OpsProductRow,
  draftVersion: string | undefined,
  body: SaveOpsDecisionBody
) {
  const version = row.feedbackVersion;
  if (!version || !/^[a-f0-9]{64}$/.test(version)) {
    throw new Error("请刷新并重新核对当前备货数据后保存；原草稿已保留");
  }
  const reviewMessage = draftVersion && draftVersion !== version
    ? [
        `${row.localSku || row.sku || row.asin} 的数据或反馈已更新，请核对后保存。`,
        `当前数量：空派 ${row.inputSuggestAir ?? "未知"}，卡航 ${row.inputSuggestKahang ?? "未知"}，海派 ${row.inputSuggestSea ?? "未知"}。`,
        `当前判断：${row.operatorAdvice || "尚未记录"}`,
        `草稿数量：空派 ${body.opsSuggestedAirQty}，卡航 ${body.opsSuggestedKahangQty}，海派 ${body.opsSuggestedSeaQty}。`,
        `草稿判断：${body.opsActualAdvice}`
      ].join("\n")
    : "";
  // Freeze the version before any asynchronous confirmation or HTTP request.
  return { data: { ...body, feedbackVersion: version }, reviewMessage };
}
