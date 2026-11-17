import { http } from "@/utils/http";
import { getToken, formatToken } from "@/utils/auth";

const BASE = "/api/purchase-warehouse/pack-grades";

/**
 * SKU 打包难度(产品评级)的批量导入导出 —— 给老品补录用。
 *
 * 背景:难度是质检时一个个填的,新流程 2026-08 才跑,库里只有个位数的行;
 * 而出库在发的 9000+ 个老品 SKU 一个都没有评级。运营那份 BI 需求里
 * 「所有的产品统计时需按产品评级分类统计」出现三次 —— 不补上,那些图全是
 * 一根「未评级」柱子。
 *
 * 🔴 表归质检(047),这边只调它的公开函数,一行都不改它的文件。
 */
export interface PackGrade {
  sku: string;
  /** 1-10。质检那边卡的范围,导入也复用同一套校验 */
  grade: number | null;
  note: string | null;
  updated_by_name: string | null;
  updated_at: string | null;
}

export interface ImportResult {
  /** 写进去几行 */
  ok: number;
  /** 难度留空跳过了几行 —— **不是清空**,导出的表大多数本来就是空的 */
  skipped: number;
  failed: number;
  /** 只回前 50 条(带行号),多了前端渲染不动、人也读不完 */
  errors: string[];
}

export const listPackGrades = (keyword?: string, limit = 200) =>
  http.request<PackGrade[]>("get", BASE, { params: { keyword, limit } });

/**
 * 下载待填表。
 *
 * 🔴 **必须 fetch + blob,不能 `window.open(url)`** —— 新标签页不带 Authorization
 *    头(token 在 localStorage、靠 JS 拼进请求头),端点挂着登录态依赖,
 *    直接开就是 `{"detail":"Not authenticated"}`。
 */
export async function fetchGradeTemplate(days = 90): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const resp = await fetch(`${BASE}/template.xlsx?days=${days}`, { headers });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}

/** 上传填好的表。一行填错不影响整份,结果在返回值里逐条说明 */
export function importPackGrades(file: File) {
  const fd = new FormData();
  fd.append("file", file);
  return http.request<ImportResult>("post", `${BASE}/import`, { data: fd });
}
