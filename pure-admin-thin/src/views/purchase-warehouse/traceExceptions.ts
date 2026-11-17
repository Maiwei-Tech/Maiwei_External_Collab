import type {
  TraceException,
  TraceExceptionTrace
} from "@/api/warehouse-trace";

/** 一张异常单可以关联多个包裹，概览只数一次，不合计不同商品的数量。 */
export function traceExceptionRecords(
  data?: TraceExceptionTrace
): TraceException[] {
  return [
    ...new Map(
      (data?.records || []).map(record => [record.id, record])
    ).values()
  ];
}

/** 本箱只认有事实依据的关联；采购单/SKU相关或待核实不能冒充这箱发生。 */
export function packageTraceExceptions(
  data: TraceExceptionTrace | undefined,
  packageId: number
) {
  return traceExceptionRecords(data).filter(record =>
    record.relations.some(
      relation =>
        relation.package_id === packageId &&
        !relation.needs_review &&
        ["qc_item", "assembly_report", "resupply_package"].includes(
          relation.kind
        )
    )
  );
}

/** 使用后台原ACL，链接仅允许当前异常对应的固定站内页。 */
export function traceExceptionHref(record: TraceException): string | null {
  if (
    !record.can_view_detail ||
    !Number.isSafeInteger(record.id) ||
    record.id <= 0
  )
    return null;
  const expected = `/#/warehouse-confirmation/index?tab=exception&id=${record.id}`;
  return record.detail_url === expected ? expected : null;
}

export function traceExceptionWarnings(data?: TraceExceptionTrace): string[] {
  if (!data) return ["当前尚未提供异常追溯资料，不能据此判断没有异常。"];
  const labels = {
    exceptions: "异常记录",
    handling: "采购处理意见",
    assembly_reports: "组装后补报来源",
    handling_events: "处理意见与执行过程",
    procurement_corrections: "采购关联更正"
  };
  const notices = Object.entries(data.availability).flatMap(
    ([source, status]) =>
      status === "available"
        ? []
        : [
            `${labels[source as keyof typeof labels] || "部分异常资料"}${status === "not_deployed" ? "尚未接入" : "暂时读取失败"}，已有记录保留，缺失不代表没有发生。`
          ]
  );
  return [...new Set([...notices, ...data.warnings])];
}
