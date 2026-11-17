<script setup lang="ts">
/**
 * 网站地图(开发者视角) —— 一页看完「哪个地址 → 哪个文件 → 打哪些接口 → 落哪个后端模块 → 碰哪些表 → 看哪份文档」。
 *
 * 数据来自两处,刻意分开(见 model.ts 头注释):
 *   · 构建期扫描:源码事实。**跟着代码走,不会腐烂** —— 这正是不手写这份地图的理由。
 *   · 运行时向后端要:权限事实(动态路由树 / 菜单 key / DB 驱动的工具)。
 *
 * 🔴 运行时那半张图是**按当前登录用户的 ACL 下发的**,不是全量。页面上必须写明这一点 ——
 *    一个 admin 看到的和一个仓库员看到的不是同一张图,不说清楚会让人以为「系统就这些页面」。
 */
import { computed, onMounted, ref } from "vue";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
/**
 * 🔴 这里**刻意不用** `@/api/routes` 的 getAsyncRoutes():它在失败时会静默回落到模块私有的
 * degradedRoutes(还带着 success:true),外面分辨不出「后端真实下发」和「兜底假数据」。
 * 那个兜底是给应用启动用的 —— 对一张以「说清楚自己知道什么」为职责的地图来说是毒药,
 * 所以直接打原始端点,失败就如实报失败。
 */
import { http } from "@/utils/http";
import { listMenuAcl, getMyPortal } from "@/api/portal";
import PageList from "./PageList.vue";
import ModuleList from "./ModuleList.vue";
import TableList from "./TableList.vue";
import HealthPanel from "./HealthPanel.vue";
import GraphView from "./GraphView.vue";
import {
  scan,
  buildPages,
  buildModules,
  runtimeHealth,
  type PageEntry
} from "./model";

defineOptions({ name: "DevSitemap" });

/** src/views 下真实存在的页面文件 —— 用来查「路由指向的文件在不在」和「哪些文件没人指向」 */
const viewFiles = new Set(
  Object.keys(import.meta.glob("/src/views/**/*.{vue,tsx}")).map(p =>
    p.replace("/src/views/", "").replace(/\.(vue|tsx)$/, "")
  )
);

const IconSearch = useRenderIcon("ph/magnifying-glass");
const IconRefresh = useRenderIcon("ph/arrow-clockwise");

/** 五个视角,用分段控件切换(STYLE.md §5.6) */
const TABS = [
  { value: "pages", label: "页面" },
  { value: "modules", label: "后端模块" },
  { value: "tables", label: "数据表" },
  { value: "graph", label: "关系" },
  { value: "health", label: "体检" }
] as const;

const tab = ref<(typeof TABS)[number]["value"]>("pages");
const query = ref("");
const loading = ref(true);
const loadError = ref("");
const pages = ref<PageEntry[]>([]);
const runtimeCount = ref(0);
/**
 * 哪几路运行时数据没拿到。
 * 🔴 必须显式说出来:`getAsyncRoutes()` 失败时会**静默回落**到 routes.ts 里那份硬编码的
 * degradedRoutes,菜单/工具那两路也是 catch 成空数组 —— 不报的话,页面会把「没拉到」
 * 画成「本来就这些」,而这正是这页最不该撒的谎。
 */
const degraded = ref<string[]>([]);

/**
 * 只报**观察到的事实**(HTTP 状态码 + 后端给的 detail),不猜原因。
 * 🔴 教训:第一版这里写死了「要 admin」当解释,结果实测时一个 **admin 账号**照样失败 ——
 *    真因是它内部也查了一张缺列的表(待发版迁移)。猜出来的原因会把人带到错误的排查方向,
 *    而状态码是自解释的:401/403 才是权限,500 就去看后端日志。
 */
function why(e: any): string {
  const s = e?.response?.status;
  const d = e?.response?.data?.detail;
  if (!s) return "请求没发出去/网络错误";
  return `HTTP ${s}${d ? " · " + String(d).slice(0, 80) : ""}`;
}

const modules = computed(() => buildModules(pages.value));
const health = computed(() => {
  const rt = runtimeHealth(pages.value, viewFiles);
  const extra = [];
  if (rt.missing.length)
    extra.push({
      kind: "route",
      severity: "danger" as const,
      title: "路由指向的页面文件不存在(线上会落到 error/unavailable.vue)",
      count: rt.missing.length,
      items: rt.missing
    });
  if (rt.orphans.length)
    extra.push({
      kind: "route",
      severity: "info" as const,
      title:
        "src/views 下没有任何路由指向的页面文件(可能是子组件,也可能是弃页)",
      count: rt.orphans.length,
      items: rt.orphans
    });
  return [...extra, ...scan.health];
});

const scannedAt = computed(() => {
  const d = new Date(scan.scannedAt);
  return Number.isNaN(d.getTime())
    ? scan.scannedAt
    : `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(
        d.getDate()
      ).padStart(2, "0")} ${String(d.getHours()).padStart(2, "0")}:${String(
        d.getMinutes()
      ).padStart(2, "0")}`;
});

const healthCount = computed(() =>
  health.value
    .filter(h => h.severity !== "info")
    .reduce((s, h) => s + h.count, 0)
);

async function load() {
  loading.value = true;
  loadError.value = "";
  degraded.value = [];
  try {
    const [routesRes, menus, portal] = await Promise.all([
      http
        .request<{ success: boolean; data: any[] }>("get", "/get-async-routes")
        .catch(e => {
          degraded.value.push(
            `动态路由树(/get-async-routes ${why(e)})—— 后端下发的那批页面(含 iframe / 外链)整批缺失`
          );
          return { success: false, data: [] };
        }),
      listMenuAcl().catch(e => {
        degraded.value.push(
          `菜单权限注册表(/api/portal/menu-acl ${why(e)})—— 「菜单 key」这一列会是空的`
        );
        return [];
      }),
      getMyPortal().catch(e => {
        degraded.value.push(
          `工具(/api/portal/me/portal ${why(e)})—— DB 驱动的那批入口不会出现在清单里`
        );
        return null;
      })
    ]);
    const tree = (routesRes as any)?.data ?? [];
    const menuByRoute = new Map<string, string>();
    for (const m of menus ?? []) if (m.route) menuByRoute.set(m.route, m.key);
    pages.value = buildPages({
      runtimeRoutes: tree,
      menuByRoute,
      tools: (portal as any)?.tools ?? [],
      viewFiles
    });
    runtimeCount.value = pages.value.filter(
      p => p.source !== "静态路由"
    ).length;
  } catch (e: any) {
    loadError.value =
      e?.response?.data?.detail ||
      e?.message ||
      "拉运行时路由失败,只能看构建期扫描的那半张图";
    // 运行时拿不到也要把静态那半张图画出来,不要整页空白
    pages.value = buildPages({
      runtimeRoutes: [],
      menuByRoute: new Map(),
      tools: [],
      viewFiles
    });
  } finally {
    loading.value = false;
  }
}

onMounted(load);
</script>

<template>
  <div class="sitemap">
    <PageHeader
      title="网站地图"
      :subtitle="`构建期扫描于 ${scannedAt} · 运行时路由按当前账号权限下发`"
      icon="ri/road-map-line"
    >
      <el-input
        v-model="query"
        class="sm-search"
        placeholder="搜路径 / 文件 / 接口 / 表名"
        :prefix-icon="IconSearch"
        clearable
        aria-label="搜索网站地图"
      />
      <el-button
        class="studio-ghost"
        :icon="IconRefresh"
        :loading="loading"
        @click="load"
      >
        {{ loading ? "加载中…" : "重新拉取" }}
      </el-button>
    </PageHeader>

    <!-- 运行时数据缺了哪几路,必须常驻写明(STYLE.md §4.3「边界要常驻」) -->
    <div
      v-if="loadError || degraded.length || scan.errors.length"
      class="sm-notices"
    >
      <NoticeBar v-if="loadError" :title="loadError" />
      <NoticeBar
        v-if="degraded.length"
        title="这几路运行时数据没拿到，下面的图不完整："
      >
        <span v-for="d in degraded" :key="d" class="deg">· {{ d }}</span>
      </NoticeBar>
      <NoticeBar v-for="e in scan.errors" :key="e" :title="`扫描器：${e}`" />
    </div>

    <MetricGrid>
      <MetricCard
        label="页面地址"
        :value="pages.length"
        :caption="`静态 ${pages.length - runtimeCount} · 后端下发 ${runtimeCount}`"
        animate
      />
      <MetricCard
        label="后端 router"
        :value="scan.stats.routers"
        :caption="`main.py 里的 include_router`"
        animate
      />
      <MetricCard
        label="接口端点"
        :value="scan.stats.endpoints"
        :caption="`前端调到 ${scan.stats.matchedCalls} 条`"
        animate
      />
      <MetricCard
        label="数据表"
        :value="scan.stats.tables"
        caption="ORM __tablename__"
        animate
      />
      <MetricCard
        label="体检待办"
        :value="healthCount"
        :tone="healthCount ? 'warning' : 'success'"
        caption="文档 / 路由对不上的地方"
        animate
      />
    </MetricGrid>

    <div class="sm-tabs">
      <SegmentedControl v-model="tab" :options="TABS" aria-label="视角" />
    </div>

    <!-- 首次加载:构建期那半张图已在手,等后端下发的动态路由 -->
    <div v-if="loading && !pages.length" class="sm-loading">
      <p class="sm-wait">
        构建期扫描结果已就位，正在向后端要动态路由与菜单权限…
      </p>
      <div class="sm-sk-card" aria-hidden="true">
        <div v-for="i in 8" :key="i" class="sm-sk-row">
          <span class="motion-skeleton" style="width: 13px; height: 13px" />
          <span
            class="motion-skeleton"
            :style="{ width: `${18 + ((i * 7) % 16)}%`, height: '13px' }"
          />
          <span
            class="motion-skeleton"
            :style="{ width: `${10 + ((i * 5) % 12)}%`, height: '13px' }"
          />
        </div>
      </div>
    </div>
    <!-- 换视角:旧的淡出、新的淡入(动效件 ⑤) -->
    <Transition v-else name="motion-swap" mode="out-in">
      <PageList
        v-if="tab === 'pages'"
        key="pages"
        :pages="pages"
        :query="query"
      />
      <ModuleList
        v-else-if="tab === 'modules'"
        key="modules"
        :modules="modules"
        :query="query"
      />
      <TableList v-else-if="tab === 'tables'" key="tables" :query="query" />
      <GraphView
        v-else-if="tab === 'graph'"
        key="graph"
        :pages="pages"
        :query="query"
      />
      <HealthPanel v-else key="health" :health="health" :query="query" />
    </Transition>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * 网站地图 · 开发者工具页
 *   PageHeader(搜索 + 重新拉取)→ 运行时缺口提示 → 五个数 → 分段控件切视角
 *   → 各视角:可展开的细线行(STYLE.md §5.3)/ 表格 / 关系图 / 体检
 * ============================================================ */
@use "@/style/studio-mixins" as studio;

.sitemap {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 0 20px 56px;
  container: sitemap / inline-size;
}

.sm-search {
  width: 260px;
  max-width: 100%;
}

.sm-notices {
  display: grid;
  gap: 10px;
  margin-bottom: 16px;
}

.deg {
  display: block;
  margin-top: 3px;
}

.sm-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  margin: 16px 0 12px;
}

.sm-wait {
  margin: 0 0 10px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.sm-sk-card {
  @include studio.card;

  overflow: hidden;
}

.sm-sk-row {
  display: flex;
  gap: 12px;
  align-items: center;
  min-height: 44px;
  padding: 0 16px;

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
  }

  .motion-skeleton {
    border-radius: var(--radius-md);
  }
}

@media (width <= 640px) {
  .sm-search {
    width: 168px;
  }
}
</style>
