import type { WorkflowLinkType } from "@/api/documents";
import { resolveListingAppUrl } from "@/utils/listing-app-url";

export interface WorkflowNodeLike {
  title?: string | null;
  slug?: string | null;
  guide_type?: string | null;
  stage?: string | null;
  owner_roles?: string[] | string | null;
  systems?: string[] | string | null;
}

export interface WorkflowOrderNodeLike {
  id: number;
  sort?: number | null;
}

export interface WorkflowNodeDraftLike {
  title?: string | null;
  content_markdown?: string | null;
  is_active?: boolean | null;
}

export const LINK_TYPE_META: Record<
  WorkflowLinkType,
  { label: string; icon: string }
> = {
  internal_route: { label: "本网站", icon: "ph/browser" },
  feishu: { label: "飞书", icon: "ph/file-doc" },
  erp: { label: "ERP", icon: "ph/grid-nine" },
  external: { label: "外部系统", icon: "ph/arrow-square-out" },
  note: { label: "说明", icon: "ph/info" }
};

export const WORKFLOW_TABS = [
  { key: "ops", label: "运营" },
  { key: "artwork", label: "美工" },
  { key: "library", label: "资料库" }
] as const;

export type WorkflowGuideTabKey = (typeof WORKFLOW_TABS)[number]["key"];
export type WorkflowMapTabKey = Exclude<WorkflowGuideTabKey, "library">;

export function adminTabForGuideTab(
  tabKey: WorkflowGuideTabKey
): WorkflowMapTabKey {
  return tabKey === "artwork" ? "artwork" : "ops";
}

function sortWorkflowOrderNodes<T extends WorkflowOrderNodeLike>(
  nodes: T[]
): T[] {
  return [...nodes].sort(
    (a, b) => (a.sort ?? 0) - (b.sort ?? 0) || a.id - b.id
  );
}

export function buildWorkflowNodeOrderIds(
  nodes: WorkflowOrderNodeLike[],
  nodeId: number,
  targetIndex: number
): number[] {
  const ordered = sortWorkflowOrderNodes(nodes);
  const currentIndex = ordered.findIndex(node => node.id === nodeId);
  if (currentIndex < 0) return ordered.map(node => node.id);

  const [moving] = ordered.splice(currentIndex, 1);
  const boundedIndex = Math.min(
    Math.max(Math.trunc(targetIndex), 0),
    ordered.length
  );
  ordered.splice(boundedIndex, 0, moving);
  return ordered.map(node => node.id);
}

function cleanDraftText(value: string | null | undefined): string {
  return (value ?? "").trim();
}

export function isWorkflowNodeDraftDirty(
  draft: WorkflowNodeDraftLike,
  source: WorkflowNodeDraftLike | null | undefined
): boolean {
  if (!source) {
    return (
      cleanDraftText(draft.title) !== "" ||
      cleanDraftText(draft.content_markdown) !== "" ||
      draft.is_active === false
    );
  }

  return (
    cleanDraftText(draft.title) !== cleanDraftText(source.title) ||
    cleanDraftText(draft.content_markdown) !==
      cleanDraftText(source.content_markdown) ||
    Boolean(draft.is_active) !== Boolean(source.is_active)
  );
}

export function normalizeInternalRouteInput(input: string): string {
  const target = input.trim();
  if (!target || target.startsWith("//")) return "";
  if (target.startsWith("#/")) return target.slice(1);
  if (target.startsWith("/#/")) return target.slice(2);
  if (target.startsWith("/") && !target.startsWith("//")) return target;

  try {
    const parsed = new URL(target);
    if (parsed.hash.startsWith("#/")) return parsed.hash.slice(1);
    if (parsed.pathname.startsWith("/listing-app/")) {
      return `${parsed.pathname}${parsed.search}${parsed.hash}`;
    }
  } catch {
    return "";
  }

  return "";
}

export function linkTypeMeta(
  type: WorkflowLinkType | string | null | undefined
) {
  if (type && Object.prototype.hasOwnProperty.call(LINK_TYPE_META, type)) {
    return LINK_TYPE_META[type as WorkflowLinkType];
  }
  return LINK_TYPE_META.external;
}

export function normalizeStringList(
  input: string | string[] | null | undefined
): string[] {
  if (input == null) return [];
  const values = Array.isArray(input) ? input : [input];
  return values
    .flatMap(value => value.split(/[,，\n\r]+/))
    .map(value => value.trim())
    .filter(Boolean);
}

function workflowNodeGuideType(node: WorkflowNodeLike): WorkflowMapTabKey {
  return node.guide_type === "artwork" ? "artwork" : "ops";
}

export function filterWorkflowNodesForGuideTab<T extends WorkflowNodeLike>(
  nodes: T[],
  tabKey: WorkflowMapTabKey
): T[] {
  return nodes.filter(node => workflowNodeGuideType(node) === tabKey);
}

export function stringListToTextarea(
  input: string | string[] | null | undefined
): string {
  return normalizeStringList(input).join("\n");
}

export function workflowNodeLabel(node: WorkflowNodeLike): string {
  const title = (node.title ?? "").trim() || "未命名流程";
  const ownerRoles = normalizeStringList(node.owner_roles).join(" / ");
  const systems = normalizeStringList(node.systems).join(" / ");
  return [title, ownerRoles, systems].filter(Boolean).join(" · ");
}

export function resolveGuideLink(url: string): string {
  const target = url.trim();
  if (!target) return "";

  if (/^https?:\/\//i.test(target)) return target;
  if (target.startsWith("//")) return "";
  if (/^[a-z][a-z0-9+.-]*:/i.test(target)) return "";

  const origin = typeof window !== "undefined" ? window.location.origin : "";
  if (target.startsWith("/listing-app/")) {
    return typeof window === "undefined"
      ? target
      : resolveListingAppUrl(target);
  }
  if (target.startsWith("/")) {
    return origin ? `${origin}/#${target}` : `/#${target}`;
  }

  return "";
}

export function openGuideLink(url: string) {
  if (typeof window === "undefined") return;
  const href = resolveGuideLink(url);
  if (!href) return;
  window.open(href, "_blank", "noopener,noreferrer");
}
