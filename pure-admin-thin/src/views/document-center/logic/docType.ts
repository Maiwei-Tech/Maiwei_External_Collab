/**
 * 飞书 / Lark 云文档链接的类型识别 —— 与后端 `backend/documents/doc_type.py`
 * **同一套映射与同一边界**,共享同一组测试用例(docType.test.ts ↔ test_doc_type.py),
 * 务必同步,防漂移。
 *
 * 前端只做实时预览(收录抽屉里输 url 即时显类型徽章);入库以后端派生的 doc_type 为准。
 */

import type { DocType } from "@/api/documents";

export type { DocType };

export const VALID_DOC_TYPES: DocType[] = [
  "docx",
  "docs",
  "sheets",
  "base",
  "wiki",
  "file",
  "mindnotes",
  "slides",
  "link"
];

export interface DocTypeMeta {
  /** 中文名 */
  label: string;
  /** 离线 iconify token(斜杠写法,已在 phIcons.ts 注册) */
  icon: string;
}

export const DOC_TYPE_META: Record<DocType, DocTypeMeta> = {
  docx: { label: "文档", icon: "ph/file-doc" },
  docs: { label: "文档", icon: "ph/file-doc" },
  sheets: { label: "表格", icon: "ph/table" },
  base: { label: "多维表格", icon: "ph/grid-nine" },
  wiki: { label: "知识库", icon: "ph/book-open" },
  file: { label: "文件", icon: "ph/file" },
  mindnotes: { label: "思维笔记", icon: "ph/tree-structure" },
  slides: { label: "幻灯片", icon: "ph/presentation" },
  link: { label: "链接", icon: "ph/link" }
};

/** URL 路径首段 → doc_type(与后端 _SEGMENT_MAP 一致) */
const SEGMENT_MAP: Record<string, DocType> = {
  docx: "docx",
  docs: "docs",
  doc: "docs",
  sheets: "sheets",
  base: "base",
  bitable: "base",
  wiki: "wiki",
  file: "file",
  mindnotes: "mindnotes",
  slides: "slides"
};

/** 从飞书文档 URL 识别类型;识别不出或非法 → "link"。 */
export function detectDocType(url: string): DocType {
  if (!url) return "link";
  const u = url.trim();
  const low = u.toLowerCase();
  if (!(low.startsWith("http://") || low.startsWith("https://"))) return "link";
  let path: string;
  try {
    path = new URL(u).pathname;
  } catch {
    return "link";
  }
  const segments = path.split("/").filter(Boolean);
  if (!segments.length) return "link";
  return SEGMENT_MAP[segments[0].toLowerCase()] ?? "link";
}

export function docTypeMeta(t: DocType): DocTypeMeta {
  return DOC_TYPE_META[t] ?? DOC_TYPE_META.link;
}
