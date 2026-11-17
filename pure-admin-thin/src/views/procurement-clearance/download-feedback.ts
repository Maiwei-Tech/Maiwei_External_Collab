import { ElMessageBox } from "element-plus";

/** Called only after the complete response body has been received successfully. */
export async function saveDownloadedFile(blob: Blob, name: string) {
  if (!blob.size) throw new Error("下载文件为空，请重试");
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }
  await ElMessageBox.alert(
    `已完整接收「${name}」并交给浏览器保存，请在浏览器下载列表查看文件。`,
    "文件下载完成",
    {
      type: "success",
      confirmButtonText: "知道了",
      showClose: false,
      closeOnClickModal: false,
      closeOnPressEscape: true
    }
  ).catch(() => undefined);
}
