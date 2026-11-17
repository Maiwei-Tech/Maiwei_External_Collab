/** 只提交一次；没有明确响应时，用同一计划的只读详情确认结果。 */
export async function publishWithReadback(send, read) {
  try {
    return { status: "confirmed", plan: await send(), recovered: false };
  } catch (error) {
    const status = error?.response?.status;
    // 校验或权限拒绝可直接纠正；409 也可能是另一请求已发布，先核实状态。
    if (status >= 400 && status < 500 && status !== 408 && status !== 409)
      return { status: "rejected", error };
    try {
      const plan = await read();
      if (plan.state === "published" || plan.state === "superseded")
        return { status: "confirmed", plan, recovered: true };
      if (status === 409 && plan.state === "draft")
        return { status: "rejected", error };
    } catch {
      // 超时后读不到详情，也不能断言发布没有生效。
    }
    return { status: "unconfirmed", error };
  }
}

/** 发送情况是一次快照；pending 不等于正在发送，更不等于发布失败。 */
export function noticeText(notice) {
  if (!notice) return "周计划已发布（本计划没有任务书通知记录）";
  const parts = [
    `周计划已发布，任务书已通知 ${notice.sent}/${notice.total} 人`
  ];
  if (notice.pending) parts.push(`${notice.pending} 人待发送`);
  if (notice.problems.length)
    parts.push(
      notice.problems
        .map(p => `${p.employee_name}：${p.message || "发送未完成"}`)
        .join("；")
    );
  return parts.join("；");
}
