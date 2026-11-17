/** Read-only state shared by the two existing menu-protected business APIs. */
export interface AutoRefreshState {
  schedule: string;
  timezone: string;
  next_update_at: string;
  status?: "running" | "ready" | "error";
  message?: string;
  last_success_at?: string;
  retry_after?: string | null;
}
