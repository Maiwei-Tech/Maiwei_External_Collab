export type QueryMode = "store" | "paste" | "plan";

export interface QueryScope {
  mode: QueryMode;
  stores: string[];
  warehouses: string[];
  skuCount: number;
  fileName: string;
  includePurchasePlans?: boolean;
}

export interface QueryFailure {
  kind: "busy" | "unknown" | "input" | "permission" | "error";
  title: string;
  description: string;
  guidance: string;
  allowRetry: boolean;
}

/** Only elapsed time is known locally; these messages do not infer backend stages. */
export function waitingBand(seconds: number): number {
  if (seconds >= 90) return 3;
  if (seconds >= 60) return 2;
  return seconds >= 30 ? 1 : 0;
}

export function waitingMessage(seconds: number, mode: QueryMode): string {
  switch (waitingBand(seconds)) {
    case 1:
      return mode === "store"
        ? "已等待超过 30 秒。整店商品或采购物流较多时，需要逐批核对，请稍等。"
        : "已等待超过 30 秒。SKU 或采购物流较多时，需要逐批核对，请稍等。";
    case 2:
      return "等待时间较长。领星接口繁忙时，系统会自动等待并重试，无需重复点击查询。";
    case 3:
      return "仍未收到本次查询结果。领星繁忙或查询范围较大时，等待可能更久；收到结果或错误后，本页会自动更新。";
    default:
      return "请求正在进行。系统会核对库存与待到货物流，结果返回后会自动显示。";
  }
}

export function queryScopeSummary(scope: QueryScope): string {
  const purchasePlans = scope.includePurchasePlans ? " · 含待采购计划" : "";
  if (scope.mode === "plan")
    return `上传计划表${scope.fileName ? ` · ${scope.fileName}` : ""} · 按原表查询${purchasePlans}`;
  const source =
    scope.mode === "store"
      ? `整店查询 · ${scope.stores.length} 个店铺`
      : `SKU 列表 · ${scope.skuCount} 个 SKU`;
  return (
    [
      source,
      scope.stores.length ? scope.stores.join("、") : "公共库存",
      scope.warehouses.length ? scope.warehouses.join("、") : "按默认仓库规则"
    ].join(" · ") + purchasePlans
  );
}

export function formatQueryTime(seconds: number): string {
  const whole = Number.isFinite(seconds) ? Math.max(0, Math.floor(seconds)) : 0;
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

export function queryElapsedSeconds(startedAt: number, now: number): number {
  return Math.max(0, Math.floor((now - startedAt) / 1000));
}

export function queryErrorText(error: any): string {
  const detail = error?.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail))
    return (
      detail
        .map(item => (typeof item?.msg === "string" ? item.msg : ""))
        .filter(Boolean)
        .join("；") || "输入未通过校验"
    );
  if (error?.code === "ECONNABORTED" || error?.code === "ETIMEDOUT")
    return "前端等待已超时，尚未收到结果。请先等待，避免连续重复提交。";
  if (
    !error?.response &&
    (error?.code === "ERR_NETWORK" ||
      !!error?.request ||
      /(?:network|failed to fetch)/i.test(String(error?.message || "")))
  )
    return "网络连接暂时中断，尚未收到结果。请检查连接后稍候。";
  return typeof error?.message === "string" ? error.message : "查询暂未完成";
}

export function classifyQueryFailure(error: any): QueryFailure {
  const status = Number(error?.response?.status);
  const description = queryErrorText(error);
  if (status === 503 && /领星库存接口持续繁忙.*自动重试后/.test(description))
    return {
      kind: "busy",
      title: "领星库存接口暂时繁忙",
      description: "系统已自动等待并重试，仍未取得本次查询结果。",
      guidance: "查询条件已保留。建议过几分钟再查一次，无需连续点击。",
      allowRetry: true
    };
  const gatewayTimedOut = status === 408 || status === 504;
  const timedOut =
    error?.code === "ECONNABORTED" ||
    error?.code === "ETIMEDOUT" ||
    gatewayTimedOut;
  const disconnected =
    !error?.response &&
    (error?.code === "ERR_NETWORK" ||
      !!error?.request ||
      /(?:network|failed to fetch)/i.test(String(error?.message || "")));
  if (timedOut || disconnected)
    return {
      kind: "unknown",
      title: "尚未收到结果，状态未确认",
      description: timedOut
        ? gatewayTimedOut
          ? "网站等待上游结果已超时，尚未收到本次查询结果。"
          : "前端等待已超时，尚未收到本次查询结果。"
        : "与网站的连接暂时中断，尚未收到本次查询结果。",
      guidance:
        "后台可能仍在处理，查询条件已保留。请先等待几分钟，确认需要时再手动查询，避免连续重复提交。",
      allowRetry: false
    };
  if (status === 401 || status === 403)
    return {
      kind: "permission",
      title: "需要核对登录或查询权限",
      description,
      guidance: "请确认登录状态和所选店铺权限，再重新查询。",
      allowRetry: false
    };
  if (status === 400 || status === 413 || status === 422)
    return {
      kind: "input",
      title: "查询条件需要调整",
      description,
      guidance: "请检查上方条件，修改后重新查询。",
      allowRetry: false
    };
  return {
    kind: "error",
    title: "本次查询暂未完成",
    description,
    guidance: "查询条件已保留。可稍后重新查询；持续出现时请联系数字化部。",
    allowRetry: true
  };
}
