/**
 * Brand Generator — 商标名生成 + WIPO 搜索历史 + PDF 核名报告导入。
 *
 * 端点:
 *   POST /api/brand-generator/generate              生成商标名列表 + WIPO 链接
 *   POST /api/brand-generator/records               记录操作结果
 *   GET  /api/brand-generator/records               分页列表
 *   PUT  /api/brand-generator/records/:id           更新状态/备注
 *   DEL  /api/brand-generator/records/:id           删除
 *   POST /api/brand-generator/records/upload-report 上传 PDF 核名报告(单文件)
 */
import { http } from "@/utils/http";

export interface BrandItem {
  name: string;
  wipo_url: string;
}

export interface BrandRecord {
  id: number;
  brand_name: string;
  wipo_url: string;
  // status 业务语义(v5):
  //   pending   占位(不实际写入,向后兼容)
  //   usable    已评估「可用」,在「待送检」池
  //   unusable  已评估「排除」,在折叠完整历史
  //   sent      复制走 → 已送外检, 等报告 / 报告已回(中间态)
  //   used      最终选定使用(只能从「已有报告」升上来)
  status: "pending" | "usable" | "unusable" | "sent" | "used";
  notes: string;
  user_name: string;
  is_mine: boolean; // 后端按请求者计算 — 控制删除按钮可见
  created_at: string;
  updated_at: string;
  // PDF 核名报告字段(可能为空 — 老记录或未上传过)
  report_image_url?: string | null; // /static/brand-generator/.../{uuid}.png
  report_pdf_url?: string | null; // /static/brand-generator/.../{uuid}.pdf
  report_uploaded_at?: string | null;
}

export interface UploadReportResponse {
  record_id: number;
  brand_name: string;
  was_new_record: boolean;
  status: string;
  report_image_url: string;
  report_pdf_url: string;
  report_uploaded_at: string;
}

export interface HistoryResponse {
  items: BrandRecord[];
  total: number;
  limit: number;
  offset: number;
}

export interface BrandStats {
  usable: number;
  unusable: number;
  used: number;
  total: number;
  mine: number; // 当前用户的累计标记数
}

export const generateBrands = (count?: number) =>
  http.request<{ items: BrandItem[] }>(
    "post",
    "/api/brand-generator/generate",
    {
      data: { count: count ?? 12 }
    }
  );

export const createRecord = (data: {
  brand_name: string;
  wipo_url: string;
  status: string;
  notes?: string;
}) =>
  http.request<BrandRecord>("post", "/api/brand-generator/records", { data });

export const listRecords = (params: {
  limit?: number;
  offset?: number;
  status?: string;
  mine_only?: boolean; // 默认看团队;切到 true 只看自己
}) =>
  http.request<HistoryResponse>("get", "/api/brand-generator/records", {
    params
  });

export const updateRecord = (
  id: number,
  data: { status?: string; notes?: string }
) =>
  http.request<BrandRecord>("put", `/api/brand-generator/records/${id}`, {
    data
  });

export const deleteRecord = (id: number) =>
  http.request<{ success: boolean }>(
    "delete",
    `/api/brand-generator/records/${id}`
  );

export const getStats = () =>
  http.request<BrandStats>("get", "/api/brand-generator/stats");

/**
 * 上传单个 PDF 核名报告。批量场景下前端串行调用本接口,
 * 单个失败不影响其他(详见 brand-generator/index.vue 的 uploadReports)。
 */
export const uploadReport = (file: File) => {
  const fd = new FormData();
  fd.append("file", file);
  return http.request<UploadReportResponse>(
    "post",
    "/api/brand-generator/records/upload-report",
    {
      data: fd,
      headers: { "Content-Type": "multipart/form-data" },
      // 默认超时可能不够 — PDF 渲染 + 裁剪在普通机器上 1-3s,加 60s 给充足 buffer
      timeout: 60000
    }
  );
};
