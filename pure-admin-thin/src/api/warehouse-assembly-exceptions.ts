export type AssemblyExceptionOwnerRole = "qc" | "ops" | "purchase";
export interface AssemblyExceptionReceipt {
  report_id: number;
  exception_id: number;
  unit_id: number;
  inspection_round: number;
  assembly_round_id: number | null;
  board_no: string | null;
  source_label?: string;
  child_sku: string;
  order_sn: string;
  item_id: number;
  missing_quantity: number;
  affected_sets: number | null;
  reported_by: number;
  reported_by_name: string;
  reported_at: string;
  owner_user_id: number;
  owner_name: string;
  owner_role: AssemblyExceptionOwnerRole;
  exception_status: string;
  existing: boolean;
  notification_status: "created" | "not_created";
}
/** 原单元是来源事实，组装轮次由服务端核实；不把组装事件ID当质检轮次。 */
export function assemblyExceptionUrl(
  unitId: number,
  from: "records" | "assembly",
  assemblyRoundId?: number | null,
  reportId?: number
) {
  const query = new URLSearchParams({ unit: String(unitId), from });
  if (assemblyRoundId) query.set("round", String(assemblyRoundId));
  if (reportId) query.set("report", String(reportId));
  return `/purchase-warehouse-app/assembly-exception.html?${query}`;
}
