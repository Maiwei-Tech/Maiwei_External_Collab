/**
 * 图标值统一约定:一个 icon 字段可能是
 *  - 「上传图片」(data: / http(s): / blob: / 以 / 开头的 URL)
 *  - 「图标库 token」(斜杠形式,如 ri/tools-line),可附带配色:`ri/tools-line?c=<图标色键>&b=<底色键>`
 *
 * 配色存的是「色板键名」(blue/green/...)而非 hex —— 渲染时映射到项目 CSS 变量,
 * 这样暗黑模式自动适配,也符合 STYLE.md「用 token、不硬编码颜色」。`?&=` 不出现在 token 里,可安全解析;
 * 旧的纯 token / 图片 data URL 完全不受影响(向后兼容)。
 *
 * 离线坑见 memory「离线图标用斜杠不能用冒号」:IconifyIconOffline 字符串图标必须用斜杠,
 * 这里 normalizeIconToken 兼容历史冒号写法(ep:data-line -> ep/data-line)。
 */

/** emoji 值前缀:icon 字段存 `emoji:📊` 形式,与图片 / 图标库 token 互不混淆 */
const EMOJI_PREFIX = "emoji:";

/** 是否是 emoji 值(`emoji:` 前缀) */
export function isEmojiIcon(v?: string | null): boolean {
  return !!v && v.startsWith(EMOJI_PREFIX);
}

/** 取出 emoji 字符(非 emoji 值返回空) */
export function emojiOf(v?: string | null): string {
  return isEmojiIcon(v) ? (v as string).slice(EMOJI_PREFIX.length) : "";
}

/** 由 emoji 字符拼回 icon 字段值 */
export function buildEmojiValue(emoji: string): string {
  const e = (emoji || "").trim();
  return e ? EMOJI_PREFIX + e : "";
}

/** 是否是图片地址(上传图片 / 外链),而不是图标库 token */
export function isImageIcon(v?: string | null): boolean {
  if (!v) return false;
  return /^(data:|https?:|blob:|\/)/.test(v);
}

/** 把图标库 token 规整成斜杠形式(离线渲染要求);图片 / emoji / 非 token 原样返回 */
export function normalizeIconToken(v?: string | null): string {
  if (!v) return "";
  if (isImageIcon(v) || isEmojiIcon(v)) return v;
  return v.includes(":") ? v.replace(":", "/") : v;
}

// ---- 精选色板(键 -> CSS) ----
// 图标色(前景):跟随主题 token
export const ICON_FG_PALETTE = [
  { key: "", label: "默认", css: "", swatch: "var(--ink-strong)" },
  {
    key: "blue",
    label: "蓝",
    css: "var(--brand-600)",
    swatch: "var(--brand-600)"
  },
  {
    key: "green",
    label: "绿",
    css: "var(--success)",
    swatch: "var(--success)"
  },
  {
    key: "amber",
    label: "橙",
    css: "var(--warning)",
    swatch: "var(--warning)"
  },
  { key: "red", label: "红", css: "var(--danger)", swatch: "var(--danger)" },
  {
    key: "ink",
    label: "深",
    css: "var(--ink-strong)",
    swatch: "var(--ink-strong)"
  },
  { key: "white", label: "白", css: "#ffffff", swatch: "#ffffff" }
] as const;

// 底色:门户配色的柔和 tint(暗黑下用 color-mix 自动协调)
export const ICON_BG_PALETTE = [
  { key: "", label: "无", css: "", swatch: "" },
  {
    key: "blue",
    label: "蓝",
    css: "color-mix(in srgb, var(--brand-600) 14%, transparent)",
    swatch: "var(--brand-600)"
  },
  {
    key: "green",
    label: "绿",
    css: "color-mix(in srgb, var(--success) 15%, transparent)",
    swatch: "var(--success)"
  },
  {
    key: "amber",
    label: "橙",
    css: "color-mix(in srgb, var(--warning) 16%, transparent)",
    swatch: "var(--warning)"
  },
  {
    key: "red",
    label: "红",
    css: "color-mix(in srgb, var(--danger) 14%, transparent)",
    swatch: "var(--danger)"
  },
  {
    key: "gray",
    label: "灰",
    css: "color-mix(in srgb, var(--ink-body) 12%, transparent)",
    swatch: "var(--ink-body)"
  }
] as const;

/** 前景色键 -> CSS;非法键返回空 */
export function fgCss(key?: string | null): string {
  return ICON_FG_PALETTE.find(p => p.key === (key || ""))?.css || "";
}
/** 底色键 -> CSS;非法键返回空 */
export function bgCss(key?: string | null): string {
  return ICON_BG_PALETTE.find(p => p.key === (key || ""))?.css || "";
}

export interface IconParts {
  /** 斜杠形式 token(图片时为空) */
  token: string;
  /** 图标色键 */
  fg: string;
  /** 底色键 */
  bg: string;
}

/** 解析 icon 字段:图片 / emoji -> token 为空;token 带 ?c=&b= -> 拆出配色键 */
export function parseIcon(v?: string | null): IconParts {
  if (!v || isImageIcon(v) || isEmojiIcon(v))
    return { token: "", fg: "", bg: "" };
  const qi = v.indexOf("?");
  if (qi === -1) return { token: normalizeIconToken(v), fg: "", bg: "" };
  const token = normalizeIconToken(v.slice(0, qi));
  const params = new URLSearchParams(v.slice(qi + 1));
  return { token, fg: params.get("c") || "", bg: params.get("b") || "" };
}

/** 由 token + 配色键拼回 icon 字段值(无配色则只返回 token) */
export function buildIconValue(
  token: string,
  fg?: string,
  bg?: string
): string {
  if (!token) return "";
  const parts: string[] = [];
  if (fg) parts.push(`c=${fg}`);
  if (bg) parts.push(`b=${bg}`);
  return parts.length ? `${token}?${parts.join("&")}` : token;
}
