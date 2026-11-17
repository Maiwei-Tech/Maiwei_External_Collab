/** “装载中”是可继续装货的流程状态，空板在管理面显示为“空闲”。 */
export function boardStatus(status: string, count: number) {
  return {
    label: status === "装载中" && count === 0 ? "空闲" : status,
    tone:
      status === "待组装" || status === "组装中"
        ? ("warning" as const)
        : status === "组装完成"
          ? ("success" as const)
          : ("neutral" as const)
  };
}
