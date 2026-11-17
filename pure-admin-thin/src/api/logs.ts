import { http } from "@/utils/http";

export interface LogEntry {
  ts: string | null;
  level: string | null;
  logger: string | null;
  message: string;
  source_file: string | null;
}

export interface LogResponse {
  file: string;
  size_bytes: number;
  returned: number;
  entries: LogEntry[];
  files: LogFileInfo[];
}

export interface LogFileInfo {
  name: string;
  size_bytes: number;
}

export interface GetLogsParams {
  /** 返回最后 N 条匹配记录(1-2000) */
  lines?: number;
  /** ALL / INFO / WARNING / ERROR ... */
  level?: string;
  /** 文本搜索 */
  q?: string;
  /** all 查询全部保留日志；或指定 app.log / app.log.N */
  file?: string;
}

/** 查询日志全文，返回最后 N 条匹配记录及当前文件清单 */
export const getLogs = (params: GetLogsParams = {}) =>
  http.request<LogResponse>("get", "/api/admin/logs", {
    params,
    // 全历史全文检索可能超过通用请求的 10 秒，单独给日志查询留出时间。
    timeout: 60_000
  });

/** 列出可查看的日志文件(含轮转备份) */
export const getLogFiles = () =>
  http.request<LogFileInfo[]>("get", "/api/admin/logs/files");
