import type {
  DemandAttachment,
  DeliveryEvidence,
  DeliveryTestRecord
} from "@/api/digital-work";

export const DELIVERY_SCREENSHOT_MAX_FILES = 10;
export const DELIVERY_SCREENSHOT_MAX_BYTES = 30 * 1024 * 1024;
const SCREENSHOT_MAX_FILE_BYTES = 10 * 1024 * 1024;
const SCREENSHOT_TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif"];

/** 已存截图按附件 ID 去重；未勾选的交付截图仍占上传容量。 */
export function deliveryScreenshotUsage(
  saved: Pick<DemandAttachment, "id" | "purpose" | "size">[],
  pending: { size?: number }[] = []
): { count: number; bytes: number } {
  const distinct = new Map(
    saved
      .filter(file => file.purpose === "delivery")
      .map(file => [file.id, file])
  );
  return {
    count: distinct.size + pending.length,
    bytes: [...distinct.values(), ...pending].reduce(
      (sum, file) => sum + (Number(file.size) || 0),
      0
    )
  };
}

/** 选择文件与粘贴截图共用；此时 usage 不包含正在校验的文件。 */
export function deliveryScreenshotFileError(
  file: Pick<File, "type" | "size">,
  usage: { count: number; bytes: number }
): string {
  if (!SCREENSHOT_TYPES.includes(file.type))
    return "截图仅支持 PNG、JPG、WebP 或 GIF";
  if (!file.size) return "截图不能为空，请重新选择图片";
  if (file.size > SCREENSHOT_MAX_FILE_BYTES) return "每张截图不能超过 10MB";
  if (usage.count >= DELIVERY_SCREENSHOT_MAX_FILES)
    return "交付截图最多 10 张，请移除待上传图片后再选择";
  if (usage.bytes + file.size > DELIVERY_SCREENSHOT_MAX_BYTES)
    return "交付截图合计不能超过 30MB，请减少截图或压缩后上传";
  return "";
}

export function clipboardScreenshotFiles(data: DataTransfer | null): File[] {
  if (!data) return [];
  const items = Array.from(data.items || []);
  const files = items.length
    ? items.flatMap(item => {
        if (item.kind !== "file") return [];
        const file = item.getAsFile();
        return file ? [file] : [];
      })
    : Array.from(data.files || []);
  return files.filter(file => file.type.startsWith("image/"));
}

export function blankDelivery(): DeliveryEvidence {
  return {
    entry_url: "",
    entry_note: "",
    screenshot_ids: [],
    tests: []
  };
}

/** 返回可点击的安全入口。门户路由统一补成 hash 路由。 */
export function deliveryEntryHref(value: string): string {
  const input = value.trim();
  if (!input || /[\u0000-\u0020\u007f\\]/.test(input)) return "";
  if (input.startsWith("/#/")) return input;
  if (input.startsWith("/") && !input.startsWith("//")) {
    if (input.startsWith("/listing-app/") || /\.html?(?:[?#]|$)/i.test(input)) {
      return input;
    }
    return `/#${input}`;
  }
  try {
    const url = new URL(input);
    return ["https:", "http:"].includes(url.protocol) &&
      !url.username &&
      !url.password
      ? url.href
      : "";
  } catch {
    return "";
  }
}

export function isVerifiedScreenshot(file: DemandAttachment): boolean {
  return (
    ["image/png", "image/jpeg", "image/webp", "image/gif"].includes(
      file.content_type || ""
    ) &&
    Number(file.width) > 0 &&
    Number(file.height) > 0
  );
}

/** 新交付只提交截图与入口，不携带旧草稿中已隐藏的测试项。 */
export function deliveryPayload(value: DeliveryEvidence): DeliveryEvidence {
  return {
    ...value,
    entry_url: value.entry_url.trim(),
    tests: []
  };
}

export function isCompleteDeliveryTest(test: DeliveryTestRecord): boolean {
  return Boolean(
    test.scenario.trim() &&
      test.steps.trim() &&
      test.expected.trim() &&
      test.actual.trim() &&
      ["passed", "failed"].includes(test.result)
  );
}

export function deliveryValidation(value: DeliveryEvidence): string {
  if (value.entry_url.trim() && !deliveryEntryHref(value.entry_url))
    return "请填写可打开的页面链接或门户路径";
  if (!value.screenshot_ids.length) return "请至少上传并选择一张交付截图";
  return "";
}
