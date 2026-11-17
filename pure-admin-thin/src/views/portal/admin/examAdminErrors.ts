export function apiErrorInfo(
  error: unknown,
  fallback: string
): { code?: string; message: string } {
  const detail = (error as any)?.response?.data?.detail;
  if (
    detail &&
    typeof detail === "object" &&
    typeof detail.message === "string"
  ) {
    return {
      code: typeof detail.code === "string" ? detail.code : undefined,
      message: detail.message
    };
  }
  if (typeof detail === "string" && detail) return { message: detail };
  const message = (error as any)?.message;
  return { message: typeof message === "string" ? message : fallback };
}
