/** Read errors only: never turn a failed write into an automatic retry. */
export function trackingReadError(error: any, subject = "数据") {
  const status = error?.response?.status;
  if ([502, 503, 504].includes(status))
    return `${subject}暂时无法读取，服务连接异常（${status}）。请稍后点击重试；这不代表没有数据。`;
  if (status === 401) return "登录已失效，请重新登录后查看。";
  if (status === 403) return "当前账号无权查看，请联系管理员核对访问范围。";
  if (
    !error?.response &&
    /timeout|network|fetch|ECONNABORTED/i.test(
      `${error?.code || ""} ${error?.message || ""}`
    )
  )
    return `${subject}读取超时或网络连接中断，请检查网络后重试。`;
  const detail = error?.response?.data?.detail;
  return typeof detail === "string" && !/<(?:html|!doctype)/i.test(detail)
    ? detail
    : `${subject}读取失败，请稍后重试。`;
}

/** Display saved recommendations; never infer allocation or a confirmed shipment. */
export function quantitySummary(
  latest: Record<string, any> | undefined,
  kind: "buy" | "local"
) {
  const total = latest?.[kind === "buy" ? "buy_total" : "local_total"];
  const label = kind === "buy" ? "建议新采购" : "建议从本地仓发";
  if (typeof total !== "number" || !Number.isFinite(total) || total < 0)
    return `${label}数量未提供`;
  const head = `${label} ${total.toLocaleString("zh-CN")} 件`;
  if (total === 0) return head;
  const quantities = latest?.[kind] || {};
  const channels = [
    ["air", "空派"],
    ["kahang", "卡航"],
    ["sea", "海派"]
  ];
  const positive = channels.filter(
    ([key]) => typeof quantities[key] === "number" && quantities[key] > 0
  );
  if (positive.reduce((sum, [key]) => sum + quantities[key], 0) !== total)
    return `${head}（分渠道数量待核对）`;
  return `${head}（${positive.map(([key, name]) => `${name}${quantities[key].toLocaleString("zh-CN")}件`).join("＋")}）`;
}

export function shippingError(detail: string) {
  if (
    detail ===
    "票不是未提交的已导出票，或已有审批关联/候选，请先核对原审批，避免重复提交"
  )
    return "该发货计划不能直接提交审批：计划状态不符合要求，或已找到关联审批、疑似关联审批。请先查看审批进度，避免重复提交。";
  if (detail === "本次尚未凑够出票条件，请查看待凑原因")
    return "所选产品尚不满足生成发货计划的数量、重量或品名条件。请查看预览中的未安排原因。";
  if (/表未就绪|关联表未建立/.test(detail))
    return "发货计划功能尚未完成系统升级，暂时无法使用。请联系管理员完成升级。";
  if (detail === "发货台账尚未回写成功，请核对票内容或稍后读取原结果重试")
    return "审批已提交，门户计划记录尚未更新。请点击“查询审批结果并更新计划状态”，核对同一次提交。";
  return detail
    .replaceAll("发货票", "发货计划")
    .replaceAll("门户票", "门户发货计划")
    .replaceAll("已发出票", "已记录发出的发货计划")
    .replaceAll("凑票", "合并发货")
    .replaceAll("已有票", "已有发货计划")
    .replaceAll("未提交票", "未提交审批的计划")
    .replaceAll("本票", "本发货计划")
    .replaceAll("票内容", "计划内容")
    .replaceAll("票已取消", "发货计划已取消")
    .replaceAll("取消票", "取消发货计划")
    .replaceAll("票、账号", "发货计划、账号")
    .replaceAll("整票", "整份计划")
    .replaceAll("出票", "生成发货计划")
    .replaceAll("票号", "计划编号")
    .replaceAll("台账", "计划记录")
    .replaceAll("生成器", "原独立发货工具")
    .replaceAll("每SKU", "每个SKU");
}

/** Only change display labels, preserving server status values and action guards. */
export function planStatus(status?: string) {
  const labels: Record<string, string> = {
    DRAFT: "计划草稿",
    草稿: "计划草稿",
    EXPORTED: "计划和Excel已生成",
    已导出: "计划和Excel已生成",
    SUBMITTED: "审批已提交",
    已提交: "审批已提交",
    SENT_UNABSORBED: "已记录发出",
    已发出待吸收: "已记录发出",
    ABSORBED: "库存占用已完成同步",
    已吸收: "库存占用已完成同步",
    CANCELLED: "计划已取消",
    已取消: "计划已取消"
  };
  return status ? labels[status] || "状态待核实" : "计划状态尚未更新";
}

export function approvalProgress(status: string) {
  return (
    (
      {
        未核实提交: "尚未确认是否已提交审批",
        台账取消与审批冲突: "计划已取消，但审批仍有效，需核对",
        "审批通过，发出待核实": "审批已通过，尚未确认发出"
      } as Record<string, string>
    )[status] || status
  );
}

export function shippingChannel(channel: string) {
  return (
    (
      {
        AIR: "空派",
        空运: "空派",
        TRUCK: "卡航",
        SEA: "海派",
        海运: "海派"
      } as Record<string, string>
    )[channel] || channel
  );
}
