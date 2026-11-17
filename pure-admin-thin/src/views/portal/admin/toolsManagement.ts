import type { Tool } from "@/api/portal";

export type ToolEditorSection = "basic" | "access" | "visibility";

export interface ToolCategory {
  id: string;
  label: string;
  value: string | null;
  count: number;
}

export function toolCategory(tool: Pick<Tool, "category">): string {
  return tool.category?.trim() || "";
}

export function toolCategories(tools: Tool[]): ToolCategory[] {
  const counts = new Map<string, number>();
  for (const tool of tools) {
    const category = toolCategory(tool);
    counts.set(category, (counts.get(category) || 0) + 1);
  }
  return [
    { id: "all", label: "全部工具", value: null, count: tools.length },
    ...[...counts.entries()]
      .sort(([a], [b]) => (a ? (b ? a.localeCompare(b, "zh-CN") : -1) : 1))
      .map(([value, count]) => ({
        id: `category:${value}`,
        label: value || "未分类",
        value,
        count
      }))
  ];
}

export function hasToolAcl(tool: Pick<Tool, "department_ids" | "user_ids">) {
  return tool.department_ids.length + tool.user_ids.length > 0;
}

export function toolAclSummary(
  tool: Pick<Tool, "department_ids" | "user_ids">
) {
  const parts: string[] = [];
  if (tool.department_ids.length)
    parts.push(`${tool.department_ids.length} 个部门`);
  if (tool.user_ids.length) parts.push(`${tool.user_ids.length} 名员工`);
  return parts.join(" · ") || "仅管理员";
}

export function filterManagedTools(
  tools: Tool[],
  filters: {
    keyword: string;
    category: string | null;
    mode: Tool["open_mode"] | "";
    visibility: "" | "configured" | "admin";
  }
): Tool[] {
  const keyword = filters.keyword.trim().toLowerCase();
  return tools.filter(tool => {
    if (filters.category !== null && toolCategory(tool) !== filters.category)
      return false;
    if (filters.mode && tool.open_mode !== filters.mode) return false;
    if (
      filters.visibility &&
      hasToolAcl(tool) !== (filters.visibility === "configured")
    )
      return false;
    return [
      tool.name,
      tool.category,
      tool.description,
      tool.url,
      tool.route
    ].some(value => value?.toLowerCase().includes(keyword));
  });
}

export function createToolDraft(tool?: Tool): Omit<Tool, "id"> {
  return {
    name: tool?.name ?? "",
    icon: tool?.icon ?? "",
    category: tool?.category ?? "",
    description: tool?.description ?? "",
    url: tool?.url ?? "",
    route: tool?.route ?? "",
    iframe_app_id: tool?.iframe_app_id ?? null,
    open_mode: tool?.open_mode ?? "iframe",
    pinned_to_menu: tool?.pinned_to_menu ?? false,
    sort: tool?.sort ?? 0,
    department_ids: [...(tool?.department_ids ?? [])],
    user_ids: [...(tool?.user_ids ?? [])]
  };
}

export function toolMoveNeighbor(tools: Tool[], id: number, offset: -1 | 1) {
  const index = tools.findIndex(tool => tool.id === id);
  return index < 0 ? undefined : tools[index + offset];
}
