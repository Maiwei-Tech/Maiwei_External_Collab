import type { JobDetail } from "@/api/fba-automation";

// 同一次失败只自动查询一次；轮询、人工接管和切换任务不能混用诊断结果。
export function productProblemKey(job: JobDetail | null): string {
  if (
    !job ||
    job.relatedManualRun ||
    !["FAILED", "PARTIAL_SUCCESS"].includes(job.status) ||
    !/FBA_INB_(0021|0249|0050|0042|0043)\b/.test(job.error?.message || "")
  )
    return "";
  return JSON.stringify([job.jobId, job.updatedAt, job.error]);
}
