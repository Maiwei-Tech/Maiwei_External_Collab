<script setup lang="ts">
/**
 * 全部工具 · /portal/tools
 * 卡片视觉与分组逻辑已抽到 @/components/PortalCardGrid;本页只取数 + 传配置。
 *
 * 跳转逻辑不变:newtab → 外链;internal → 项目内路由;iframe → /tools/ext/{id}。
 */
import { ref, onMounted } from "vue";
import { getMyPortal, type Tool } from "@/api/portal";
import PortalCardGrid from "@/components/PortalCardGrid/index.vue";

defineOptions({ name: "PortalTools" });

const tools = ref<Tool[]>([]);
const loading = ref(true);

onMounted(async () => {
  try {
    const res: any = await getMyPortal();
    tools.value = (res.data ?? res).tools ?? [];
  } finally {
    loading.value = false;
  }
});

/** 三种 open_mode 的导航目标 */
function navTarget(t: Tool) {
  if (t.open_mode === "newtab") return { href: t.url || "#", target: "_blank" };
  if (t.open_mode === "internal") return { to: t.route || "/" };
  return { to: `/tools/ext/${t.id}` };
}
/** open_mode 图标(Phosphor):外链 / 内部 / iframe */
function modeIcon(t: Tool) {
  if (t.open_mode === "newtab") return "ph/arrow-square-out";
  if (t.open_mode === "internal") return "ph/arrow-right";
  return "ph/browser";
}
function kindLabel(t: Tool) {
  if (t.open_mode === "newtab") return "NEWTAB";
  if (t.open_mode === "internal") return "INTERNAL";
  return "IFRAME";
}
function actionLabel(t: Tool) {
  return t.open_mode === "newtab" ? "新标签" : "打开";
}
function metaLine(t: Tool) {
  if (t.description?.trim()) return t.description.trim();
  if (t.open_mode === "internal") return t.route || "—";
  if (t.url) {
    // 漂亮显示 URL:去 protocol,保留 host + 短 path
    try {
      const u = new URL(t.url);
      const path = u.pathname.length > 1 ? u.pathname : "";
      return u.host + (path.length > 24 ? path.slice(0, 24) + "…" : path);
    } catch {
      return t.url;
    }
  }
  return "—";
}
</script>

<template>
  <PortalCardGrid
    :items="tools"
    :loading="loading"
    title="全部工具"
    count-label="TOOLS"
    search-placeholder="搜索 名称 / 分类 / URL"
    empty-title="暂无可见工具"
    empty-title-search="没有匹配的工具"
    empty-sub="请联系管理员配置工具及访问权限"
    empty-sub-search="试试别的关键词,或清空搜索"
    :nav-target="navTarget"
    :mode-icon="modeIcon"
    :open-icon="modeIcon"
    :kind-label="kindLabel"
    :action-label="actionLabel"
    :meta-line="metaLine"
  />
</template>
