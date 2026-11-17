import type { Asset, TaskEvent } from "@/api/supply-chain";

export function returnImageError(files: File[], existingCount: number) {
  if (files.length + existingCount > 6) return "每次退回最多附 6 张图片";
  for (const file of files) {
    if (!/^image\/(png|jpeg|webp)$/.test(file.type))
      return "仅支持 PNG、JPEG、WebP 图片";
    if (!file.size || file.size > 5 * 1024 * 1024)
      return "每张图片不能为空且不能超过 5MB";
  }
  return "";
}

export function returnAttachments(event: TaskEvent, assets: Asset[]) {
  const ids = event.snapshot?.attachment_ids;
  if (event.action !== "return_to_operator" || !Array.isArray(ids)) return [];
  return assets.filter(
    asset => asset.kind === "return_reference" && ids.includes(asset.id)
  );
}
