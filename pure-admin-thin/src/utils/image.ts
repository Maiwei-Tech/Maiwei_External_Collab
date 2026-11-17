/**
 * 把 File 读成 data URL,过大时自动压缩(maxBytes 默认 200KB)。
 * 压缩策略:
 *  - 先按最长边等比缩到 maxSide(默认 256px)
 *  - 用 JPEG 重新编码,从 0.92 起逐步降质量,直到 <= maxBytes 或 0.5 触底
 *  - 对 svg 直接返回原 data URL(不能位图压缩)
 */
export async function readImageCompressed(
  file: File,
  opts: { maxBytes?: number; maxSide?: number } = {}
): Promise<string> {
  const maxBytes = opts.maxBytes ?? 200 * 1024;
  const maxSide = opts.maxSide ?? 256;

  // svg 不走压缩
  if (file.type === "image/svg+xml") {
    return await fileToDataURL(file);
  }

  // 先看原文件够不够小
  if (file.size <= maxBytes) {
    return await fileToDataURL(file);
  }

  // 解码为 Image
  const dataUrl = await fileToDataURL(file);
  const img = await loadImage(dataUrl);

  // 计算缩放
  const ratio = Math.min(1, maxSide / Math.max(img.width, img.height));
  const w = Math.round(img.width * ratio);
  const h = Math.round(img.height * ratio);

  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d");
  if (!ctx) return dataUrl;
  ctx.drawImage(img, 0, 0, w, h);

  // 逐步降质量
  let quality = 0.92;
  let out = canvas.toDataURL("image/jpeg", quality);
  while (estimateBytes(out) > maxBytes && quality > 0.5) {
    quality -= 0.1;
    out = canvas.toDataURL("image/jpeg", quality);
  }
  return out;
}

function fileToDataURL(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = e => resolve(String(e.target?.result || ""));
    r.onerror = () => reject(r.error);
    r.readAsDataURL(file);
  });
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("image decode failed"));
    img.src = src;
  });
}

function estimateBytes(dataUrl: string): number {
  // data URL 头大约 22 字符 + base64 (4/3 比例)
  const base64 = dataUrl.split(",")[1] || "";
  return Math.ceil(base64.length * 0.75);
}
