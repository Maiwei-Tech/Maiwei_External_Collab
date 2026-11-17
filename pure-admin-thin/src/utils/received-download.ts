import { ElMessageBox } from "element-plus";

/** Notify only after the complete file response has reached the browser. */
export async function saveDownload(blob: Blob, filename: string) {
  if (!blob.size) throw new Error("下载响应为空，请重试");
  const url = URL.createObjectURL(blob);
  try {
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    await ElMessageBox.alert(
      `文件“${filename}”已由浏览器接收，请在浏览器下载列表中查看或打开。`,
      "下载已接收",
      { confirmButtonText: "知道了" }
    ).catch(() => {});
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
