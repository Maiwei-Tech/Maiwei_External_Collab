export const MAX_IMAGE_BYTES = 20 * 1024 * 1024;
export const DEFAULT_TOP_K = 10;

const TYPE_EXTENSIONS: Record<string, ReadonlySet<string>> = {
  "image/jpeg": new Set(["jpg", "jpeg"]),
  "image/png": new Set(["png"]),
  "image/webp": new Set(["webp"]),
  "image/bmp": new Set(["bmp"])
};

export interface ClipboardItemLike {
  kind: string;
  type: string;
  getAsFile(): File | null;
}

export interface PasteTargetLike {
  addEventListener(
    type: "paste",
    listener: (event: ClipboardEvent) => void
  ): void;
  removeEventListener(
    type: "paste",
    listener: (event: ClipboardEvent) => void
  ): void;
}

export function clampTopK(value: number): number {
  if (!Number.isFinite(value)) return DEFAULT_TOP_K;
  return Math.min(50, Math.max(1, Math.round(value)));
}

export function formatScore(value: number): string {
  const score = Math.min(1, Math.max(0, Number(value) || 0));
  return `${(score * 100).toFixed(1)}%`;
}

export function formatCost(value: number): string {
  const cost = Number(value) || 0;
  return cost > 0 ? `¥${cost.toFixed(2)}` : "";
}

export function validateSelectedImage(file: File): string {
  if (file.size > MAX_IMAGE_BYTES) return "图片不能超过 20MB";
  const allowedExtensions = TYPE_EXTENSIONS[file.type.toLowerCase()];
  if (!allowedExtensions) return "仅支持 JPG、PNG、WEBP、BMP 图片";
  const extension = file.name.split(".").pop()?.toLowerCase() ?? "";
  if (!allowedExtensions.has(extension)) return "文件扩展名与图片类型不匹配";
  return "";
}

export function pickClipboardImage(
  items: Iterable<ClipboardItemLike>
): File | null {
  for (const item of items) {
    if (item.kind !== "file" || !item.type.toLowerCase().startsWith("image/")) {
      continue;
    }
    const file = item.getAsFile();
    if (file) return file;
  }
  return null;
}

export function bindImagePaste(
  target: PasteTargetLike,
  onImage: (file: File) => void
): () => void {
  const handlePaste = (event: ClipboardEvent) => {
    const file = pickClipboardImage(
      Array.from(event.clipboardData?.items ?? []) as ClipboardItemLike[]
    );
    if (!file) return;
    event.preventDefault();
    onImage(file);
  };
  target.addEventListener("paste", handlePaste);
  return () => target.removeEventListener("paste", handlePaste);
}

function errorCode(error: unknown): string {
  if (!error || typeof error !== "object") return "";
  const value = error as {
    code?: unknown;
    response?: { data?: { detail?: { code?: unknown } } };
  };
  const portalCode = value.response?.data?.detail?.code;
  return typeof portalCode === "string"
    ? portalCode
    : typeof value.code === "string"
      ? value.code
      : "";
}

export function imageSearchErrorMessage(error: unknown): string {
  switch (errorCode(error)) {
    case "SERVICE_LOADING":
      return "图搜服务正在启动，请稍候重试";
    case "UPSTREAM_TIMEOUT":
      return "图搜服务可能正在更新索引，请稍后重试";
    case "SERVICE_UNREACHABLE":
    case "ERR_NETWORK":
      return "无法连接图搜服务，请确认服务已启动";
    case "INVALID_IMAGE":
    case "UPSTREAM_VALIDATION":
      return "图片无法识别，请更换 JPG、PNG、WEBP 或 BMP 图片";
    default:
      return "搜索失败，请稍后重试";
  }
}
