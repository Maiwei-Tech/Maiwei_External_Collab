<script setup lang="ts">
/**
 * Brand Generator v3 — 商标评估工作流(单页,无 tab)。
 *
 * 顺着用户工作流向下走:
 *   STEP 1  今日候选(实时生成 12 张) → 三态评估(未评/可用/排除)
 *   STEP 2  待送检清单(status=usable 且无报告)→ 一键复制 / 导入 PDF
 *   STEP 3  已导报告画廊(有 report_image_url)→ 大图查看 / 下载原件
 *   ▼ 完整历史(unusable + used 无报告)→ 默认折叠
 *
 * 历史版本 v2 用 3 tab(商标/历史/邮箱),改成单页后:
 *   - 邮箱独立到 /email-generator/index(本文件不再处理)
 *   - 商标 + 历史 + 报告 合并成顺序 3 段 + 1 折叠区
 *
 * STYLE.md §2.2:紧凑 toolbar/header、token only、字号红线 ≥ 13.5px
 */
import { ref, computed, onMounted } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  generateBrands,
  createRecord,
  listRecords,
  updateRecord,
  deleteRecord,
  getStats,
  uploadReport,
  type BrandItem,
  type BrandRecord,
  type BrandStats
} from "@/api/brand-generator";

defineOptions({ name: "BrandGenerator" });

// 3 tab(候选 / 待送检 / 已送检) — v5 工作流
// 状态机:fresh → usable / unusable;usable → 复制 → sent;sent → 上传报告(同 sent + has-report);
//         sent → 「标记已使用」→ used(只在「已有报告」操作)
type Tab = "fresh" | "pending" | "sent";
const tab = ref<Tab>("fresh");

// 已送检 tab 内部子筛选:等待报告 / 已有报告
type SentSubFilter = "waiting" | "has-report";
const sentSubFilter = ref<SentSubFilter>("waiting");

// ──────────────────────────────────────────────────────────────
// 类型
// ──────────────────────────────────────────────────────────────

/**
 * 候选项 = BrandItem + 本地评估状态。
 *
 * status:
 *   - "fresh"    刚生成,内存中,未入库
 *   - "usable"   已标可用,DB 有 record
 *   - "unusable" 已标排除,DB 有 record
 *
 * recordId:DB record 主键,初次 createRecord 后回填。同一候选切换状态
 * 用 updateRecord,避免每次都 insert。
 */
interface Candidate extends BrandItem {
  status: "fresh" | "usable" | "unusable";
  recordId: number | null;
  acting: boolean; // 防双击
}

// ──────────────────────────────────────────────────────────────
// 状态:STEP 1 候选池
// ──────────────────────────────────────────────────────────────

const candidates = ref<Candidate[]>([]);
const generating = ref(false);

async function doGenerate() {
  generating.value = true;
  candidates.value = []; // 清空 → 触发 leave + 准备 enter 动画
  try {
    const r: any = await generateBrands(12);
    const items: BrandItem[] = (r.data ?? r).items ?? [];
    candidates.value = items.map(it => ({
      ...it,
      status: "fresh" as const,
      recordId: null,
      acting: false
    }));
    if (candidates.value.length === 0) {
      ElMessage.warning("未返回数据,请重试");
    }
  } catch {
    ElMessage.error("生成失败");
  } finally {
    generating.value = false;
  }
}

/**
 * 三态切换 — 点 ✓ 可用 / ✗ 排除。
 *
 * 转换矩阵:
 *   fresh → usable    : POST createRecord
 *   fresh → unusable  : POST createRecord
 *   usable → unusable : PUT updateRecord
 *   unusable → usable : PUT updateRecord
 *   X → X(原状)     : 视为"取消标记",PUT status="" 不支持 → 改成 toast 提示「已是该状态」
 *
 * 不支持回到 fresh — 一旦入库就在 DB,UI 显示当前 DB 状态。
 */
async function markStatus(c: Candidate, next: "usable" | "unusable") {
  if (c.acting) return;
  if (c.status === next) {
    ElMessage.info(`已是「${next === "usable" ? "可用" : "排除"}」`);
    return;
  }
  c.acting = true;

  try {
    if (c.recordId === null) {
      // 首次入库
      const r: any = await createRecord({
        brand_name: c.name,
        wipo_url: c.wipo_url,
        status: next,
        notes: ""
      });
      const row: BrandRecord = r.data ?? r;
      c.recordId = row.id;
      c.status = next;
      // 乐观更新 stats
      if (next === "usable") stats.value.usable++;
      else stats.value.unusable++;
      stats.value.total++;
      stats.value.mine++;
    } else {
      // 已有 record,切状态
      await updateRecord(c.recordId, { status: next });
      // stats 重新分配
      if (c.status === "usable")
        stats.value.usable = Math.max(0, stats.value.usable - 1);
      else if (c.status === "unusable")
        stats.value.unusable = Math.max(0, stats.value.unusable - 1);
      if (next === "usable") stats.value.usable++;
      else stats.value.unusable++;
      c.status = next;
    }
    // 状态变了 → 刷新下方清单(usable / archive 都可能变)
    refreshHistory();
  } catch {
    ElMessage.error("标记失败");
  } finally {
    c.acting = false;
  }
}

// ──────────────────────────────────────────────────────────────
// 状态:团队 stats(给候选三态后乐观更新用)
// ──────────────────────────────────────────────────────────────

const stats = ref<BrandStats>({
  usable: 0,
  unusable: 0,
  used: 0,
  total: 0,
  mine: 0
});

async function refreshStats() {
  try {
    const r: any = await getStats();
    stats.value = (r.data ?? r) as BrandStats;
  } catch {
    /* 失败不打扰 */
  }
}

// ──────────────────────────────────────────────────────────────
// 状态:历史(本次 onMounted 拉一次,evaluate/upload 后增量刷新)
//
// 后端 limit 上限是 100,这里取满。团队商标库年化几十条,100 够用 — 后续
// 如需分页或后端放宽限制,可加 loadMore;v3 不做。
// ──────────────────────────────────────────────────────────────

const histRows = ref<BrandRecord[]>([]);
const histLoading = ref(false);
const HIST_LIMIT = 100;

async function refreshHistory() {
  histLoading.value = true;
  try {
    const r: any = await listRecords({ limit: HIST_LIMIT, offset: 0 });
    const body = (r.data ?? r) as { items: BrandRecord[]; total: number };
    histRows.value = body.items;
  } catch {
    ElMessage.error("历史加载失败");
  } finally {
    histLoading.value = false;
  }
}

// ──────────────────────────────────────────────────────────────
// 派生:3 个 section 数据源
// ──────────────────────────────────────────────────────────────

/** 待送检 tab:status=usable 且没有报告(已评但未送外检)*/
const pendingList = computed<BrandRecord[]>(() =>
  histRows.value.filter(r => r.status === "usable" && !r.report_image_url)
);

/** 已送检 tab 全集:sent / used / 任意有 report 的(送出去过的全在这里)*/
const sentList = computed<BrandRecord[]>(() =>
  histRows.value.filter(
    r => r.status === "sent" || r.status === "used" || !!r.report_image_url
  )
);

/** 已送检 > 等待报告子筛选:已 sent 但 report 还没回 */
const waitingReports = computed<BrandRecord[]>(() =>
  sentList.value.filter(r => !r.report_image_url)
);

/** 已送检 > 已有报告子筛选:有 PDF 截图,可点「标记已使用」*/
const hasReports = computed<BrandRecord[]>(() =>
  sentList.value.filter(r => !!r.report_image_url)
);

/** 完整历史折叠区:只剩 unusable(used 留在「已送检 > 已有报告」)*/
const archiveList = computed<BrandRecord[]>(() =>
  histRows.value.filter(r => r.status === "unusable")
);

const showArchive = ref(false);

// ──────────────────────────────────────────────────────────────
// 复制 — 兼容 navigator.clipboard + textarea fallback(内网 HTTP 也可)
// ──────────────────────────────────────────────────────────────

async function copyText(text: string): Promise<boolean> {
  if (!text) return false;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* 走兜底 */
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    ta.style.top = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}

/**
 * 单行复制 — 只复制商标名,不动 status。
 * status 流转走「批量勾选」(复制 → sent)和「标记已使用」(报告页 → used)的明确按钮,
 * 避免单行点复制带副作用。
 */
async function copyBrand(row: BrandRecord) {
  const ok = await copyText(row.brand_name);
  if (!ok) {
    ElMessage.error("复制失败");
    return;
  }
  ElMessage.success(`已复制「${row.brand_name}」`);
}

// ──────────────────────────────────────────────────────────────
// 待送检 tab · 行级选择 + 批量复制(→ status=sent)
// ──────────────────────────────────────────────────────────────

const pendingSelectedIds = ref<Set<number>>(new Set());

const pendingSelectionCount = computed(() => pendingSelectedIds.value.size);

const allPendingSelected = computed(
  () =>
    pendingList.value.length > 0 &&
    pendingList.value.every(r => pendingSelectedIds.value.has(r.id))
);

const somePendingSelected = computed(
  () =>
    pendingList.value.length > 0 &&
    pendingList.value.some(r => pendingSelectedIds.value.has(r.id)) &&
    !allPendingSelected.value
);

function togglePendingRow(id: number) {
  const next = new Set(pendingSelectedIds.value);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  pendingSelectedIds.value = next;
}

function togglePendingAll() {
  if (allPendingSelected.value) {
    pendingSelectedIds.value = new Set();
  } else {
    const next = new Set<number>();
    pendingList.value.forEach(r => next.add(r.id));
    pendingSelectedIds.value = next;
  }
}

function clearPendingSelection() {
  pendingSelectedIds.value = new Set();
}

/**
 * 待送检 · 复制选中 N 个 → status 升 sent(已送外检,等报告)。
 * 复制成功后并行批量 updateRecord,失败时降级 warning。
 */
async function copySelectedPending() {
  if (pendingSelectedIds.value.size === 0) return;
  // 维持当前列表顺序(用户看到的就是粘贴出去的)
  const selectedRows = pendingList.value.filter(r =>
    pendingSelectedIds.value.has(r.id)
  );
  if (selectedRows.length === 0) {
    ElMessage.warning("选中的记录已不在当前列表");
    clearPendingSelection();
    return;
  }
  const ok = await copyText(selectedRows.map(r => r.brand_name).join("\n"));
  if (!ok) {
    ElMessage.error("复制失败,请手动操作");
    return;
  }
  // 批量升 sent
  const ids = selectedRows.map(r => r.id);
  try {
    await Promise.all(ids.map(id => updateRecord(id, { status: "sent" })));
    // 本地状态更新 — 从 pending 移除(filter 自动重算)
    selectedRows.forEach(r => {
      r.status = "sent";
    });
    stats.value.usable = Math.max(0, stats.value.usable - ids.length);
    // stats.sent 没字段,不动 — sent 数量靠 sentList.length 渲染
    clearPendingSelection();
    ElMessage.success(`已复制 ${ids.length} 个商标 · 全部标记为已送检`);
  } catch {
    ElMessage.warning(`已复制 ${ids.length} 个,状态更新部分失败,请刷新`);
    clearPendingSelection();
  }
}

// ──────────────────────────────────────────────────────────────
// 已送检 > 已有报告 · 「标记已使用」按钮
// ──────────────────────────────────────────────────────────────

/**
 * 把 sent / has-report 卡片升级到 used(最终选定使用)。
 * 已是 used 的不再触发。失败静默 warning。
 */
async function markUsed(row: BrandRecord) {
  if (row.status === "used") {
    ElMessage.info("已是「已使用」");
    return;
  }
  try {
    await updateRecord(row.id, { status: "used" });
    row.status = "used";
    stats.value.used++;
    ElMessage.success(`「${row.brand_name}」已标记为已使用`);
  } catch {
    ElMessage.error("标记失败,请重试");
  }
}

// ──────────────────────────────────────────────────────────────
// 删除 — 仅创建人可删(后端 403 兜底)
// ──────────────────────────────────────────────────────────────

async function onDelete(row: BrandRecord) {
  try {
    await ElMessageBox.confirm(`永久删除「${row.brand_name}」?`, "确认删除", {
      confirmButtonClass: "el-button--danger"
    });
    await deleteRecord(row.id);
    // 本地移除
    histRows.value = histRows.value.filter(r => r.id !== row.id);
    // stats 调
    if (row.status === "usable")
      stats.value.usable = Math.max(0, stats.value.usable - 1);
    else if (row.status === "unusable")
      stats.value.unusable = Math.max(0, stats.value.unusable - 1);
    else if (row.status === "used")
      stats.value.used = Math.max(0, stats.value.used - 1);
    stats.value.total = Math.max(0, stats.value.total - 1);
    if (row.is_mine) stats.value.mine = Math.max(0, stats.value.mine - 1);
    // 候选区如果也有这一条(刚标过的),把 recordId 清掉允许重抽
    const c = candidates.value.find(c => c.recordId === row.id);
    if (c) {
      c.recordId = null;
      c.status = "fresh";
    }
    ElMessage.success("已删除");
  } catch {
    /* 用户取消 */
  }
}

// ──────────────────────────────────────────────────────────────
// PDF 报告导入(单 / 批量串行)
// ──────────────────────────────────────────────────────────────

const fileInputRef = ref<HTMLInputElement | null>(null);
const uploading = ref(false);
const uploadProgress = ref("");

function triggerImport() {
  if (uploading.value) return;
  fileInputRef.value?.click();
}

async function onFilesPicked(ev: Event) {
  const input = ev.target as HTMLInputElement;
  const files = input.files ? Array.from(input.files) : [];
  input.value = "";
  if (files.length === 0) return;
  await uploadReports(files);
}

async function uploadReports(files: File[]) {
  uploading.value = true;
  const summary = { matched: 0, created: 0, failed: 0 };

  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    uploadProgress.value = `${i + 1} / ${files.length} · ${f.name}`;
    try {
      const r: any = await uploadReport(f);
      const body = (r?.data ?? r) as { was_new_record?: boolean };
      if (body.was_new_record) summary.created++;
      else summary.matched++;
    } catch {
      summary.failed++;
    }
  }

  uploading.value = false;
  uploadProgress.value = "";

  const parts: string[] = [];
  if (summary.matched) parts.push(`关联 ${summary.matched} 条`);
  if (summary.created) parts.push(`新建 ${summary.created} 条`);
  const main = parts.length > 0 ? parts.join(",") : "无成功";
  if (summary.failed > 0) {
    ElMessage.warning(`导入完成 · ${main},失败 ${summary.failed} 条`);
  } else {
    ElMessage.success(`导入完成 · ${main}`);
  }

  await refreshHistory();
  await refreshStats();
}

// ──────────────────────────────────────────────────────────────
// 截图大图查看(el-image-viewer)
// ──────────────────────────────────────────────────────────────

const viewerOpen = ref(false);
const viewerSrc = ref<string[]>([]);
function openViewer(url: string) {
  if (!url) return;
  viewerSrc.value = [url];
  viewerOpen.value = true;
}

// ──────────────────────────────────────────────────────────────
// 启动
// ──────────────────────────────────────────────────────────────

onMounted(() => {
  doGenerate();
  refreshStats();
  refreshHistory();
});
</script>

<template>
  <main class="bg">
    <!-- ─────── 紧凑 toolbar(STYLE.md 金标:profit-calculator 同款)─────── -->
    <header class="bg-toolbar">
      <h2 class="bg-title">商标评估</h2>
      <a
        class="bg-wipo-link"
        href="https://branddb.wipo.int/"
        target="_blank"
        rel="noopener noreferrer"
        title="WIPO Brand Database"
      >
        <span>WIPO 数据库</span>
        <IconifyIconOffline
          icon="ph/arrow-square-out"
          class="bg-wipo-link-icon"
        />
      </a>
    </header>

    <!-- 隐藏 file input — 「导入报告」按钮触发 -->
    <input
      ref="fileInputRef"
      type="file"
      accept=".pdf,application/pdf"
      multiple
      class="bg-file-input"
      @change="onFilesPicked"
    />

    <!-- ─────── Tabs · 3 阶段切换 ─────── -->
    <!-- count 直接绑 computed,标可用后其他 tab 数字立刻更新(无需切 tab)-->
    <div class="tabs bg-tabs">
      <button
        class="tab"
        :class="{ active: tab === 'fresh' }"
        type="button"
        @click="tab = 'fresh'"
      >
        <span class="tab-label">候选</span>
        <span class="tab-count mono">{{ candidates.length }}</span>
      </button>
      <button
        class="tab"
        :class="{ active: tab === 'pending' }"
        type="button"
        @click="tab = 'pending'"
      >
        <span class="tab-label">待送检</span>
        <span class="tab-count mono">{{ pendingList.length }}</span>
      </button>
      <button
        class="tab"
        :class="{ active: tab === 'sent' }"
        type="button"
        @click="tab = 'sent'"
      >
        <span class="tab-label">已送检</span>
        <span class="tab-count mono">{{ sentList.length }}</span>
      </button>
    </div>

    <!-- ─────── Tab 1: 候选 ─────── -->
    <section v-if="tab === 'fresh'" class="bg-section">
      <header class="bg-tab-head">
        <span class="bg-tab-hint"
          >点<IconifyIconOffline
            icon="ph/check"
            class="bg-hint-ico bg-hint-ok"
          />标记可用进入待送检,点<IconifyIconOffline
            icon="ph/x"
            class="bg-hint-ico bg-hint-no"
          />排除归档</span
        >
        <el-button
          type="primary"
          class="bg-tab-action"
          :loading="generating"
          @click="doGenerate"
        >
          {{ generating ? "生成中…" : "重新生成 12 个" }}
        </el-button>
      </header>

      <!-- 候选网格 -->
      <div
        v-if="generating && candidates.length === 0"
        class="bg-inline-loading"
      >
        <span class="live-dot" />
        <span>正在生成候选…</span>
      </div>

      <TransitionGroup v-else name="card" tag="div" class="bg-grid">
        <article
          v-for="c in candidates"
          :key="c.name"
          class="bg-card"
          :data-status="c.status"
        >
          <div class="bg-card-name mono">{{ c.name }}</div>

          <a
            class="bg-card-wipo"
            :href="c.wipo_url"
            target="_blank"
            rel="noopener noreferrer"
            :title="`在 WIPO Brand Database 检索「${c.name}」`"
          >
            <IconifyIconOffline icon="ph/arrow-square-out" class="bgcw-glyph" />
            <span class="bgcw-label">在 WIPO 检索</span>
          </a>

          <!-- 三态切换器 · ◯ 未评 / ✓ 可用 / ✗ 排除 -->
          <div class="bg-tri">
            <button
              type="button"
              class="bgt-btn"
              :class="{ active: c.status === 'fresh' }"
              :disabled="c.acting || c.status === 'fresh'"
              :title="
                c.status === 'fresh'
                  ? '当前未评估'
                  : '直接点「可用」或「排除」切换'
              "
            >
              <IconifyIconOffline icon="ph/circle" class="bgt-glyph" />
              <span class="bgt-label">未评</span>
            </button>
            <button
              type="button"
              class="bgt-btn bgt-usable"
              :class="{ active: c.status === 'usable' }"
              :disabled="c.acting"
              title="标记为可用 — 进入待送检清单"
              @click="markStatus(c, 'usable')"
            >
              <IconifyIconOffline icon="ph/check" class="bgt-glyph" />
              <span class="bgt-label">可用</span>
            </button>
            <button
              type="button"
              class="bgt-btn bgt-unusable"
              :class="{ active: c.status === 'unusable' }"
              :disabled="c.acting"
              title="标记为排除 — 进入完整历史"
              @click="markStatus(c, 'unusable')"
            >
              <IconifyIconOffline icon="ph/x" class="bgt-glyph" />
              <span class="bgt-label">排除</span>
            </button>
          </div>
        </article>
      </TransitionGroup>
    </section>

    <!-- ─────── Tab 2: 待送检 ─────── -->
    <!-- v5: 删「导入报告」按钮(归位到「已送检」tab),改成「全选 + 复制 → 标已送检」两步流 -->
    <section v-if="tab === 'pending'" class="bg-section">
      <header class="bg-tab-head">
        <span class="bg-tab-hint"
          >勾选要送外检的商标,复制后自动标记为已送检</span
        >
      </header>

      <div v-if="pendingList.length === 0" class="bg-soft-empty">
        <IconifyIconOffline icon="ph/tray" class="bs-empty-icon" />
        暂无待送检 · 在「候选」tab 标可用即添加到此
      </div>

      <template v-else>
        <!-- bulk bar:全选 + 复制(N) — 没勾时主按钮 disabled + 文案换 -->
        <div class="bg-bulk">
          <button
            type="button"
            class="bg-hist-check is-thead"
            :class="{
              checked: allPendingSelected,
              partial: somePendingSelected
            }"
            :aria-label="allPendingSelected ? '取消全选' : '全选'"
            :title="allPendingSelected ? '取消全选' : '全选当前列表'"
            @click="togglePendingAll"
          >
            <IconifyIconOffline
              v-if="allPendingSelected"
              icon="ph/check"
              class="bg-check-icon"
            />
            <IconifyIconOffline
              v-else-if="somePendingSelected"
              icon="ph/minus"
              class="bg-check-icon"
            />
          </button>
          <span class="bg-bulk-label">
            {{
              allPendingSelected
                ? "已全选"
                : somePendingSelected
                  ? `已选 ${pendingSelectionCount}`
                  : "全选"
            }}
          </span>
          <span class="bg-bulk-sep">·</span>
          <span class="bg-bulk-total"
            ><span class="mono">{{ pendingList.length }}</span> 条待送检</span
          >
          <div class="bg-bulk-spacer" />
          <button
            v-if="pendingSelectionCount > 0"
            type="button"
            class="bg-secondary-btn"
            @click="clearPendingSelection"
          >
            清空
          </button>
          <button
            type="button"
            class="bg-primary-btn"
            :disabled="pendingSelectionCount === 0"
            @click="copySelectedPending"
          >
            <IconifyIconOffline icon="ph/copy" class="bg-btn-icon" />
            <span>
              {{
                pendingSelectionCount === 0
                  ? "勾选后可复制"
                  : `复制 ${pendingSelectionCount} 个 → 标已送检`
              }}
            </span>
          </button>
        </div>

        <!-- 列表:每行 leading checkbox + 选中态浅染 -->
        <div class="bg-list">
          <div
            v-for="row in pendingList"
            :key="row.id"
            class="bg-row"
            :class="{ 'is-selected': pendingSelectedIds.has(row.id) }"
            :title="`${row.is_mine ? '我' : row.user_name || '匿名'} · ${row.created_at.slice(0, 16).replace('T', ' ')}`"
            @click="togglePendingRow(row.id)"
          >
            <button
              type="button"
              class="bg-hist-check"
              :class="{ checked: pendingSelectedIds.has(row.id) }"
              :aria-label="pendingSelectedIds.has(row.id) ? '取消选择' : '选择'"
              @click.stop="togglePendingRow(row.id)"
            >
              <IconifyIconOffline
                v-if="pendingSelectedIds.has(row.id)"
                icon="ph/check"
                class="bg-check-icon"
              />
            </button>
            <span class="br-dot" :data-status="row.status" />
            <div class="br-brand mono">{{ row.brand_name }}</div>
            <!-- 创建人 + 日期已并入 row 的 title 属性(hover 看 tooltip),
                 不在行内显示以保证所有行 actions 区严格对齐 -->

            <span class="br-actions">
              <a
                :href="row.wipo_url"
                target="_blank"
                rel="noopener noreferrer"
                class="br-ibtn"
                title="在 WIPO 查看"
                @click.stop
              >
                <IconifyIconOffline
                  icon="ph/arrow-square-out"
                  class="br-ibtn-icon"
                />
              </a>
              <button
                class="br-ibtn br-ibtn-danger"
                title="删除"
                @click.stop="onDelete(row)"
              >
                <IconifyIconOffline icon="ph/x" class="br-ibtn-icon" />
              </button>
            </span>
          </div>
        </div>
      </template>
    </section>

    <!-- ─────── Tab 3: 已送检 ─────── -->
    <!-- v5: 改名「已送检」(包含 sent + has-report);加 subFilter:[等待报告 / 已有报告] -->
    <section v-if="tab === 'sent'" class="bg-section">
      <header class="bg-tab-head">
        <span class="bg-tab-hint"
          >已送外检的商标,在此等待报告 / 查看已收报告</span
        >
        <button
          type="button"
          class="bg-primary-btn bg-tab-action"
          :disabled="uploading"
          :title="uploading ? '正在导入,请稍候' : '从 PDF 核名报告批量导入'"
          @click="triggerImport"
        >
          <IconifyIconOffline icon="ph/upload-simple" class="bg-btn-icon" />
          <span>{{ uploading ? "导入中…" : "导入报告" }}</span>
        </button>
        <span v-if="uploading" class="bg-upload-progress">
          <span class="live-dot" />
          {{ uploadProgress }}
        </span>
      </header>

      <!-- 子筛选 segmented:[等待报告 / 已有报告] -->
      <div class="bg-sub-filter">
        <div class="seg">
          <button
            type="button"
            class="seg-btn"
            :class="{ active: sentSubFilter === 'waiting' }"
            @click="sentSubFilter = 'waiting'"
          >
            <span class="seg-label">等待报告</span>
            <span class="seg-count mono">{{ waitingReports.length }}</span>
          </button>
          <button
            type="button"
            class="seg-btn"
            :class="{ active: sentSubFilter === 'has-report' }"
            @click="sentSubFilter = 'has-report'"
          >
            <span class="seg-label">已有报告</span>
            <span class="seg-count mono">{{ hasReports.length }}</span>
          </button>
        </div>
      </div>

      <!-- 等待报告 → 紧凑列表 -->
      <template v-if="sentSubFilter === 'waiting'">
        <div v-if="waitingReports.length === 0" class="bg-soft-empty">
          <IconifyIconOffline
            icon="ph/hourglass-medium"
            class="bs-empty-icon"
          />
          没有等待中的报告 · 「待送检」tab 复制送外检后,商标会进这里
        </div>
        <div v-else class="bg-list">
          <div
            v-for="row in waitingReports"
            :key="row.id"
            class="bg-row"
            :title="`${row.is_mine ? '我' : row.user_name || '匿名'} · 已送检 ${row.updated_at.slice(0, 16).replace('T', ' ')}`"
          >
            <span class="br-dot" :data-status="row.status" />
            <div class="br-brand mono">{{ row.brand_name }}</div>
            <span class="br-status" :data-status="row.status">等待报告</span>
            <!-- 创建人 + 日期已并入 row 的 title 属性,行内不显示 -->

            <span class="br-actions">
              <button
                type="button"
                class="br-btn-copy"
                title="复制商标名(不改状态)"
                @click="copyBrand(row)"
              >
                <IconifyIconOffline icon="ph/copy" class="br-btn-copy-icon" />
                <span>复制</span>
              </button>
              <a
                :href="row.wipo_url"
                target="_blank"
                rel="noopener noreferrer"
                class="br-ibtn"
                title="在 WIPO 查看"
              >
                <IconifyIconOffline
                  icon="ph/arrow-square-out"
                  class="br-ibtn-icon"
                />
              </a>
              <button
                class="br-ibtn br-ibtn-danger"
                title="删除"
                @click="onDelete(row)"
              >
                <IconifyIconOffline icon="ph/x" class="br-ibtn-icon" />
              </button>
            </span>
          </div>
        </div>
      </template>

      <!-- 已有报告 → 画廊 + 「标记已使用」按钮 -->
      <template v-else>
        <div v-if="hasReports.length === 0" class="bg-soft-empty">
          <IconifyIconOffline icon="ph/file-search" class="bs-empty-icon" />
          暂无报告 · 第三方 PDF 回来后点上方「导入报告」上传
        </div>
        <div v-else class="bg-gallery">
          <article v-for="row in hasReports" :key="row.id" class="bg-gcard">
            <!-- 头:商标名 + 状态 -->
            <div class="bgg-head">
              <div class="bgg-brand mono">{{ row.brand_name }}</div>
              <span class="bgg-status" :data-status="row.status">
                {{
                  row.status === "used"
                    ? "已使用"
                    : row.status === "sent"
                      ? "已送检"
                      : row.status === "usable"
                        ? "可用"
                        : row.status === "unusable"
                          ? "不可用"
                          : row.status
                }}
              </span>
            </div>
            <div class="bgg-meta">
              <span>{{ row.is_mine ? "我" : row.user_name || "匿名" }}</span>
              <span class="bgg-meta-sep">·</span>
              <span class="mono">{{ row.created_at.slice(0, 10) }}</span>
              <span class="bgg-meta-sep">·</span>
              <span class="bgg-meta-tag">已有报告</span>
            </div>

            <!-- 截图 -->
            <div class="bgg-media">
              <img
                :src="row.report_image_url!"
                :alt="`${row.brand_name} 核名报告截图`"
                class="bgg-img"
                loading="lazy"
                @click="openViewer(row.report_image_url!)"
              />
            </div>

            <!-- 操作 footer · 加「标记已使用」(仅这里露出) -->
            <div class="bgg-actions">
              <button
                v-if="row.status !== 'used'"
                type="button"
                class="bgga bgga-promote"
                title="确认使用 · 升级为已使用"
                @click="markUsed(row)"
              >
                <IconifyIconOffline icon="ph/check-square" class="bgga-glyph" />
                <span>标记已使用</span>
              </button>
              <span v-else class="bgga bgga-done">
                <IconifyIconOffline icon="ph/seal-check" class="bgga-glyph" />
                <span>已使用</span>
              </span>
              <a
                :href="row.wipo_url"
                target="_blank"
                rel="noopener noreferrer"
                class="bgga"
                title="在 WIPO 查看"
              >
                <IconifyIconOffline
                  icon="ph/arrow-square-out"
                  class="bgga-glyph"
                />
                <span>WIPO</span>
              </a>
              <a
                :href="row.report_pdf_url!"
                target="_blank"
                rel="noopener noreferrer"
                class="bgga"
                title="下载 PDF 核名报告原件"
              >
                <IconifyIconOffline
                  icon="ph/download-simple"
                  class="bgga-glyph"
                />
                <span>PDF</span>
              </a>
              <button
                type="button"
                class="bgga bgga-danger"
                title="删除"
                @click="onDelete(row)"
              >
                <IconifyIconOffline icon="ph/x" class="bgga-glyph" />
              </button>
            </div>
          </article>
        </div>
      </template>
    </section>

    <!-- ─────── 完整历史(折叠区,只在「已送检」tab 露出。仅含 unusable)─────── -->
    <section
      v-if="tab === 'sent' && archiveList.length > 0"
      class="bg-section bg-archive"
    >
      <button
        type="button"
        class="bg-archive-toggle"
        @click="showArchive = !showArchive"
      >
        <IconifyIconOffline
          :icon="showArchive ? 'ph/caret-down' : 'ph/caret-right'"
          class="bgat-arrow"
        />
        <span class="bgat-label"
          >{{ showArchive ? "收起" : "展开" }}已排除</span
        >
        <span class="bgat-count">{{ archiveList.length }}</span>
      </button>

      <div v-if="showArchive" class="bg-list bg-archive-list">
        <div
          v-for="row in archiveList"
          :key="row.id"
          class="bg-row bg-row-muted"
        >
          <span class="br-dot" :data-status="row.status" />
          <div class="br-brand mono">{{ row.brand_name }}</div>
          <span class="br-status" :data-status="row.status">
            {{
              row.status === "used"
                ? "已使用"
                : row.status === "unusable"
                  ? "不可用"
                  : row.status
            }}
          </span>
          <!-- 创建人 + 日期已并入 row 的 title 属性,行内不显示 -->

          <span class="br-actions">
            <a
              :href="row.wipo_url"
              target="_blank"
              rel="noopener noreferrer"
              class="br-ibtn"
              title="在 WIPO 查看"
            >
              <IconifyIconOffline
                icon="ph/arrow-square-out"
                class="br-ibtn-icon"
              />
            </a>
            <button
              class="br-ibtn br-ibtn-danger"
              title="删除"
              @click="onDelete(row)"
            >
              <IconifyIconOffline icon="ph/x" class="br-ibtn-icon" />
            </button>
          </span>
        </div>
      </div>
    </section>

    <!-- el-image-viewer · 单根节点要求,放 main 内 -->
    <el-image-viewer
      v-if="viewerOpen"
      :url-list="viewerSrc"
      teleported
      hide-on-click-modal
      @close="viewerOpen = false"
    />
  </main>
</template>

<style scoped lang="scss">
/* ==========================================================================
 * Brand Generator — 商标评估工作流(3 tab)
 * STYLE.md Apple-HIG 式清晰克制:紧凑 toolbar、token only、字号红线 ≥ 13.5px
 * mono 仅留商标名(wordmark)与数字计数;其余 sans。
 * ========================================================================== */
.bg {
  padding: 28px 48px 60px;
  width: 100%;
  max-width: 1400px;
  margin: 0 auto;
  box-sizing: border-box;
}

.bg-file-input {
  display: none;
}

/* ─────────────────────────────────────────────────────────────
 * 紧凑 toolbar — 金标(profit-calculator 同款):标题 + margin-left:auto 外链
 * ───────────────────────────────────────────────────────────── */
.bg-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 14px;
  align-items: center;
  padding-bottom: 10px;
  margin-bottom: 14px;
  border-bottom: 1px solid var(--line);
}
.bg-title {
  margin: 0;
  color: var(--ink-strong);
  font-size: 16px;
  font-weight: 700;
}
/* WIPO 外链 — sans label + 外链图标,推到右侧 */
.bg-wipo-link {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 11px;
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  color: var(--ink-muted);
  text-decoration: none;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  transition: all 0.15s ease-out;

  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 5%, transparent);
  }
}

/* ─────────────────────────────────────────────────────────────
 * Tabs · §3.5 STYLE.md(扁平 + 2px brand 下划 + mono count chip)
 * 沿用 v2 的 .bg-tabs / .tab / .tab-count(v3 删除后 v4 重新加上)
 * ───────────────────────────────────────────────────────────── */
.bg-tabs {
  display: flex;
  border-bottom: 1px solid var(--line);
  margin-bottom: 24px;
  gap: 0;
}
.tab {
  background: transparent;
  border: 0;
  padding: 10px 18px 12px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 10px;
  font-family: var(--font-sans);
  font-size: 14px;
  font-weight: 500;
  color: var(--ink-muted);
  position: relative;
  transition: color 0.15s ease-out;

  &::after {
    content: "";
    position: absolute;
    left: 14px;
    right: 14px;
    bottom: -1px;
    height: 2px;
    background: transparent;
    transition: background 0.15s ease-out;
  }
  &:hover {
    color: var(--ink-strong);
  }
  &.active {
    color: var(--ink-strong);
    &::after {
      background: var(--brand-600);
    }
    .tab-count {
      color: var(--brand-600);
      border-color: var(--brand-600);
    }
  }
}
.tab-label {
  letter-spacing: -0.005em;
}
.tab-count {
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 500;
  color: var(--ink-faint);
  letter-spacing: 0.01em;
  padding: 2px 6px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  transition:
    color 0.15s ease-out,
    border-color 0.15s ease-out;
}

/* tab 内顶部 slim 动作条 — sans 说明 + margin-left:auto 右侧操作 */
.bg-tab-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 14px;
  padding-bottom: 14px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--line);
}
.bg-tab-hint {
  font-family: var(--font-sans);
  font-size: 13px;
  letter-spacing: 0.01em;
  color: var(--ink-muted);
  font-weight: 500;
}
/* helper 行内 ✓/✗ 用真图标(对齐三态按钮的 ph/check·ph/x),不用裸 Unicode 字形 */
.bg-hint-ico {
  display: inline-block;
  width: 14px;
  height: 14px;
  vertical-align: -2px;
  margin: 0 3px;
}
.bg-hint-ok {
  color: var(--success);
}
.bg-hint-no {
  color: var(--danger);
}
.bg-tab-action {
  margin-left: auto;
}

/* ─────────────────────────────────────────────────────────────
 * Section · 3 大段顺序铺
 * ───────────────────────────────────────────────────────────── */
.bg-section {
  margin-bottom: 36px;
}
.bg-section:last-child {
  margin-bottom: 0;
}

/* 二级按钮(灰边,文字 brand) */
.bg-secondary-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  background: var(--surface-panel);
  color: var(--brand-600);
  border: 1px solid color-mix(in srgb, var(--brand-600) 36%, transparent);
  border-radius: var(--radius-sm);
  cursor: pointer;
  letter-spacing: 0.01em;
  transition: all 0.15s ease-out;

  &:hover:not(:disabled) {
    border-color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));
  }
  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}

/* 主按钮(实心 brand) */
.bg-primary-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 14px;
  background: var(--brand-600);
  color: var(--ink-0);
  border: 1px solid var(--brand-600);
  border-radius: var(--radius-sm);
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  letter-spacing: 0.005em;
  transition: all 0.15s ease-out;

  &:hover:not(:disabled) {
    background: var(--brand-700, var(--brand-600));
    box-shadow: 0 2px 10px color-mix(in srgb, var(--brand-600) 28%, transparent);
  }
  &:disabled {
    opacity: 0.55;
    cursor: not-allowed;
  }
}

.bg-upload-progress {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-family: var(--font-sans);
  font-size: 13px;
  letter-spacing: 0.01em;
  color: var(--ink-muted);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

/* 软空态 — 不用大占位,只放一行提示 */
.bg-soft-empty {
  padding: 18px 18px;
  background: var(--surface-panel);
  border: 1px dashed var(--line-strong);
  border-radius: var(--radius-md);
  color: var(--ink-faint);
  font-family: var(--font-sans);
  font-size: 13.5px;
  letter-spacing: 0.005em;
  text-align: center;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
}

/* ─────────────────────────────────────────────────────────────
 * v5: 待送检 bulk bar(brand-tinted)+ 行内 checkbox
 * ───────────────────────────────────────────────────────────── */
.bg-bulk {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  margin-bottom: 14px;
  background: color-mix(in srgb, var(--brand-600) 6%, transparent);
  border: 1px solid color-mix(in srgb, var(--brand-600) 24%, transparent);
  border-radius: var(--radius-sm);
}
.bg-bulk-label {
  font-family: var(--font-sans);
  font-size: 13px;
  letter-spacing: 0.01em;
  font-weight: 600;
  color: var(--brand-600);
}
.bg-bulk-sep {
  color: color-mix(in srgb, var(--brand-600) 36%, var(--ink-faint));
  font-size: 13px;
}
.bg-bulk-total {
  font-family: var(--font-sans);
  font-size: 13px;
  letter-spacing: 0.01em;
  color: var(--ink-muted);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.bg-bulk-spacer {
  flex: 1;
}

/* 圆形 checkbox(v2 已用过,v3/v4 删了 v5 加回)
   - 行内:选中后 brand fill + ✓ 字
   - thead 全选:稍微小一档 + indeterminate(partial)态用 brand-tinted 减号 */
.bg-hist-check {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  border: 1.5px solid var(--line-strong);
  background: transparent;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--ink-0);
  font-size: 12px;
  font-weight: 700;
  flex-shrink: 0;
  cursor: pointer;
  padding: 0;
  transition: all 0.15s ease-out;

  &:hover {
    border-color: var(--brand-600);
  }
  &.checked {
    background: var(--brand-600);
    border-color: var(--brand-600);
    box-shadow: 0 0 0 2px color-mix(in srgb, var(--brand-600) 14%, transparent);
  }
  &.partial {
    background: color-mix(in srgb, var(--brand-600) 14%, transparent);
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
  &.is-thead {
    width: 18px;
    height: 18px;
    border-color: var(--ink-muted);
    &:hover {
      border-color: var(--brand-600);
    }
  }
}

/* row 选中态(行底色) — v2 通用 */
.bg-row.is-selected {
  background: color-mix(in srgb, var(--brand-600) 5%, transparent);
  &:hover {
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
  }
}

/* 已选 strip(在 tab head 处,可选)*/
.bg-sel-strip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  font-weight: 600;
  color: var(--brand-600);
  padding: 3px 8px;
  border: 1px solid color-mix(in srgb, var(--brand-600) 28%, transparent);
  background: color-mix(in srgb, var(--brand-600) 6%, transparent);
  border-radius: var(--radius-sm);
}

/* ─────────────────────────────────────────────────────────────
 * v5: 已送检 tab 子筛选 segmented
 * ───────────────────────────────────────────────────────────── */
.bg-sub-filter {
  margin: 0 0 18px;
  display: flex;
  align-items: center;
}
.seg {
  display: inline-flex;
  align-items: stretch;
  background: var(--surface-base);
  padding: 3px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--line);
  gap: 2px;
}
.seg-btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 14px;
  background: transparent;
  border: 0;
  cursor: pointer;
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  color: var(--ink-muted);
  border-radius: 2px;
  transition: all 0.15s ease-out;

  &:hover:not(.active) {
    color: var(--ink-strong);
  }
  &.active {
    background: var(--surface-panel);
    color: var(--ink-strong);
    box-shadow: 0 1px 3px rgb(10 14 20 / 0.06);
    .seg-count {
      color: var(--brand-600);
      border-color: color-mix(in srgb, var(--brand-600) 40%, var(--line));
    }
  }
}
.seg-label {
  letter-spacing: -0.005em;
}
.seg-count {
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 500;
  letter-spacing: 0.08em;
  color: var(--ink-faint);
  padding: 1px 6px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  transition:
    color 0.15s,
    border-color 0.15s;
}

/* ─────────────────────────────────────────────────────────────
 * v5: 状态 pill 加 sent(琥珀色,承上启下的过渡)
 * ───────────────────────────────────────────────────────────── */
.br-status[data-status="sent"],
.bgg-status[data-status="sent"] {
  color: var(--warning);
  border-color: color-mix(in srgb, var(--warning) 32%, transparent);
  background: color-mix(in srgb, var(--warning) 8%, transparent);
}
/* 行内圆点状态 */
.br-dot[data-status="sent"] {
  background: var(--warning);
}

/* 「已有报告」meta tag */
.bgg-meta-tag {
  color: var(--brand-600);
  padding: 1px 6px;
  border: 1px solid color-mix(in srgb, var(--brand-600) 28%, transparent);
  border-radius: var(--radius-sm);
  font-size: 13px;
  letter-spacing: 0.01em;
}

/* ─────────────────────────────────────────────────────────────
 * v5: 已有报告卡片底部「标记已使用」按钮
 * 已 used 后变 .bgga-done 禁用态(显示 ✓ 已使用)
 * ───────────────────────────────────────────────────────────── */
.bgga-promote {
  color: var(--success) !important;
  background: color-mix(in srgb, var(--success) 6%, transparent);
  border-right-color: color-mix(
    in srgb,
    var(--success) 24%,
    transparent
  ) !important;

  &:hover {
    background: var(--success) !important;
    color: var(--ink-0) !important;
  }
}
.bgga-done {
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 8%, transparent);
  cursor: default;
  font-weight: 600;
  border-right: 1px solid color-mix(in srgb, var(--brand-600) 18%, transparent);
}

.bg-inline-loading {
  padding: 32px 0;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  font-family: var(--font-sans);
  font-size: 13.5px;
  letter-spacing: 0.01em;
  color: var(--ink-muted);
}

/* ─────────────────────────────────────────────────────────────
 * STEP 1 · 候选网格 + 紧凑卡片
 * 候选卡 v3:删 BR·CANDIDATE eyebrow 和 X CHARS·UNCLAIMED 副标(纯装饰)
 * 留 3 件事:商标名 · WIPO · 三态切换
 * ───────────────────────────────────────────────────────────── */
.bg-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 14px;
  position: relative;
}

.bg-card {
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: calc(var(--radius-lg) + 8px);
  padding: 18px 16px 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  position: relative;
  overflow: hidden;
  transition:
    border-color 0.2s ease-out,
    box-shadow 0.2s ease-out;

  &:hover {
    border-color: color-mix(in srgb, var(--brand-600) 36%, var(--line));
    box-shadow: 0 2px 10px rgb(10 14 20 / 0.06);
  }

  /* 评估过的状态 — 卡片背景轻染色,让候选区一眼能看出哪些标过 */
  &[data-status="usable"] {
    background: color-mix(in srgb, var(--success) 4%, var(--surface-panel));
  }
  &[data-status="unusable"] {
    background: color-mix(in srgb, var(--danger) 4%, var(--surface-panel));
  }
}

.bg-card-name {
  font-family: var(--font-mono);
  font-size: 21px;
  font-weight: 700;
  letter-spacing: 0.04em;
  color: var(--ink-strong);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  text-transform: uppercase;
  word-break: break-all;
}

.bg-card-wipo {
  margin: 0 0 0 0;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 9px 12px;
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  letter-spacing: 0.01em;
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 7%, transparent);
  border: 1px solid color-mix(in srgb, var(--brand-600) 28%, transparent);
  border-radius: var(--radius-lg);
  text-decoration: none;
  cursor: pointer;
  transition: all 0.18s ease-out;

  &:hover {
    background: var(--brand-600);
    color: var(--ink-0);
    border-color: var(--brand-600);
  }
}
.bgcw-glyph {
  width: 15px;
  height: 15px;
  display: block;
  flex-shrink: 0;
}
.bgcw-label {
  letter-spacing: 0.01em;
}

/* 三态切换器 — segmented,每段一种状态 */
.bg-tri {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  border-top: 1px solid var(--line);
  margin: 4px -16px 0;
}
.bgt-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 11px 4px;
  background: transparent;
  border: 0;
  border-right: 1px solid var(--line);
  cursor: pointer;
  color: var(--ink-muted);
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  letter-spacing: 0.01em;
  transition: all 0.15s ease-out;

  &:last-child {
    border-right: 0;
  }
  &:disabled {
    cursor: default;
  }

  /* fresh active = 默认弱态,无强调 */
  &.active {
    background: color-mix(in srgb, var(--ink-300) 18%, transparent);
    color: var(--ink-strong);
    font-weight: 600;
  }

  &.bgt-usable {
    &:hover:not(:disabled):not(.active) {
      background: color-mix(in srgb, var(--success) 8%, transparent);
      color: var(--success);
    }
    &.active {
      background: color-mix(in srgb, var(--success) 14%, transparent);
      color: var(--success);
    }
  }
  &.bgt-unusable {
    &:hover:not(:disabled):not(.active) {
      background: color-mix(in srgb, var(--danger) 8%, transparent);
      color: var(--danger);
    }
    &.active {
      background: color-mix(in srgb, var(--danger) 14%, transparent);
      color: var(--danger);
    }
  }
}
.bgt-glyph {
  width: 14px;
  height: 14px;
  display: block;
  flex-shrink: 0;
}
.bgt-label {
  letter-spacing: 0.02em;
}

/* TransitionGroup — 入场 only,无 leave(候选不再"消失")*/
.card-enter-active {
  transition:
    opacity 0.45s ease-out,
    transform 0.55s cubic-bezier(0.34, 1.56, 0.64, 1);
}
.card-enter-from {
  opacity: 0;
  transform: translateY(14px) scale(0.94);
}

/* ─────────────────────────────────────────────────────────────
 * 紧凑列表(STEP 2 待送检 / 完整历史)
 * ───────────────────────────────────────────────────────────── */
.bg-list {
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-panel);
  overflow: hidden;
}
.bg-row {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--line);
  transition: background 0.12s ease-out;

  &:last-child {
    border-bottom: 0;
  }
  &:hover {
    background: var(--surface-sunken);
  }
}
.bg-row-muted {
  opacity: 0.78;
}

.br-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--ink-300);
  flex-shrink: 0;

  &[data-status="usable"] {
    background: var(--success);
  }
  &[data-status="unusable"] {
    background: var(--danger);
  }
  &[data-status="used"] {
    background: var(--brand-600);
  }
}

.br-brand {
  font-family: var(--font-mono);
  font-size: 16px;
  font-weight: 700;
  letter-spacing: 0.03em;
  color: var(--ink-strong);
  text-transform: uppercase;
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.br-status {
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  letter-spacing: 0.01em;
  padding: 2px 8px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  color: var(--ink-muted);

  &[data-status="used"] {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 28%, transparent);
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
  }
  &[data-status="unusable"] {
    color: var(--danger);
    border-color: color-mix(in srgb, var(--danger) 28%, transparent);
    background: color-mix(in srgb, var(--danger) 8%, transparent);
  }
}

.br-user {
  font-size: 11.5px;
  color: var(--ink-muted);
  letter-spacing: 0.04em;
}
.br-date {
  font-size: 11px;
  color: var(--ink-faint);
  letter-spacing: 0.08em;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

.br-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.br-btn-copy {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  border: 1px solid color-mix(in srgb, var(--brand-600) 32%, transparent);
  background: color-mix(in srgb, var(--brand-600) 7%, transparent);
  color: var(--brand-600);
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.15s ease-out;
  letter-spacing: 0.01em;

  &:hover {
    background: var(--brand-600);
    color: var(--ink-0);
    border-color: var(--brand-600);
  }
}

.br-ibtn {
  width: 22px;
  height: 22px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: transparent;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  color: var(--ink-muted);
  font-family: var(--font-mono);
  font-size: 12px;
  cursor: pointer;
  text-decoration: none;
  transition: all 0.15s ease-out;

  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
  &.br-ibtn-danger:hover {
    border-color: var(--danger);
    color: var(--danger);
  }
}

/* 删除按钮:hover row 才出现(GitHub-style 安静 UI)
   - 默认 opacity 0,所有行视觉一致(不打扰阅读)
   - 行 hover 时浮现可点 */
.br-ibtn-danger {
  opacity: 0;
  transition:
    opacity 0.12s ease-out,
    border-color 0.15s ease-out,
    color 0.15s ease-out;
}
.bg-row:hover .br-ibtn-danger {
  opacity: 1;
}

/* ─────────────────────────────────────────────────────────────
 * STEP 3 · 画廊
 * ───────────────────────────────────────────────────────────── */
.bg-gallery {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 18px;
}

.bg-gcard {
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: calc(var(--radius-lg) + 8px);
  overflow: hidden;
  display: flex;
  flex-direction: column;
  transition:
    border-color 0.18s ease-out,
    box-shadow 0.18s ease-out;

  &:hover {
    border-color: color-mix(in srgb, var(--brand-600) 32%, var(--line));
    box-shadow: 0 6px 18px rgb(10 14 20 / 0.07);
  }
}

.bgg-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 14px 0;
}
.bgg-brand {
  font-family: var(--font-mono);
  font-size: 18px;
  font-weight: 700;
  letter-spacing: 0.03em;
  color: var(--ink-strong);
  text-transform: uppercase;
  word-break: break-all;
}
.bgg-status {
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  letter-spacing: 0.01em;
  padding: 3px 8px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  color: var(--ink-muted);

  .mono {
    font-family: var(--font-sans);
  }

  &[data-status="used"] {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 28%, transparent);
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
  }
  &[data-status="usable"] {
    color: var(--success);
    border-color: color-mix(in srgb, var(--success) 28%, transparent);
    background: color-mix(in srgb, var(--success) 8%, transparent);
  }
  &[data-status="unusable"] {
    color: var(--danger);
    border-color: color-mix(in srgb, var(--danger) 28%, transparent);
    background: color-mix(in srgb, var(--danger) 8%, transparent);
  }
}
.bgg-meta {
  padding: 2px 14px 0;
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--ink-faint);
  letter-spacing: 0.01em;
  display: flex;
  align-items: center;
  gap: 6px;
}
.bgg-meta-sep {
  opacity: 0.55;
}

.bgg-media {
  margin: 8px 14px 12px;
  aspect-ratio: 1083 / 536;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  overflow: hidden;
}
.bgg-img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
  cursor: zoom-in;
  background: var(--surface-panel);
  transition: transform 0.25s ease-out;

  &:hover {
    transform: scale(1.02);
  }
}

.bgg-actions {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr auto;
  border-top: 1px solid var(--line);
}
.bgga {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 10px 8px;
  background: transparent;
  border: 0;
  border-right: 1px solid var(--line);
  cursor: pointer;
  color: var(--ink-muted);
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  text-decoration: none;
  letter-spacing: 0.01em;
  transition: all 0.12s ease-out;

  &:last-child {
    border-right: 0;
  }
  &:hover {
    color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 6%, transparent);
  }
  &.bgga-danger:hover {
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 6%, transparent);
  }
}
.bgga-glyph {
  width: 14px;
  height: 14px;
  display: block;
  flex-shrink: 0;
}

/* 通用 icon 工具 class — 给新加的 Phosphor SVG 用 */
.bg-btn-icon,
.bg-check-icon,
.bg-wipo-link-icon,
.br-ibtn-icon,
.br-btn-copy-icon,
.bs-empty-icon {
  display: block;
  flex-shrink: 0;
}
.bg-btn-icon {
  width: 14px;
  height: 14px;
}
.bg-check-icon {
  width: 12px;
  height: 12px;
}
.bg-wipo-link-icon {
  width: 12px;
  height: 12px;
}
.br-ibtn-icon {
  width: 13px;
  height: 13px;
}
.br-btn-copy-icon {
  width: 13px;
  height: 13px;
}
.bs-empty-icon {
  width: 16px;
  height: 16px;
  display: inline-block;
  vertical-align: -3px;
  margin-right: 4px;
  color: var(--ink-faint);
}

/* archive 折叠箭头 svg */
.bgat-arrow {
  width: 12px;
  height: 12px;
  display: block;
  flex-shrink: 0;
  color: var(--ink-faint);
}

/* ─────────────────────────────────────────────────────────────
 * 完整历史折叠区
 * ───────────────────────────────────────────────────────────── */
.bg-archive {
  margin-top: 12px;
}
.bg-archive-toggle {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  padding: 10px 16px;
  background: transparent;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  cursor: pointer;
  color: var(--ink-muted);
  font-family: var(--font-sans);
  font-size: 13.5px;
  letter-spacing: 0.005em;
  transition: all 0.15s ease-out;
  margin-bottom: 12px;

  &:hover {
    color: var(--ink-strong);
    border-color: var(--ink-muted);
    background: var(--surface-sunken);
  }
}
.bgat-label {
  font-family: var(--font-sans);
  font-size: 13.5px;
  font-weight: 500;
  letter-spacing: -0.005em;
  color: var(--ink-strong);
}
.bgat-count {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--ink-faint);
  padding: 1px 6px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

/* ─────────────────────────────────────────────────────────────
 * Responsive
 * ───────────────────────────────────────────────────────────── */
@media (max-width: 1080px) {
  .bg-gallery {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 900px) {
  .bg-grid {
    grid-template-columns: repeat(2, 1fr);
  }
  .bg-card-name {
    font-size: 20px;
  }
}
@media (max-width: 640px) {
  .bg {
    padding: 20px 16px 36px;
  }
  .bg-grid {
    grid-template-columns: 1fr;
  }
  .bg-tab-head {
    gap: 8px 10px;
  }
  .bg-row {
    flex-wrap: wrap;
    gap: 8px 10px;
  }
  .bg-row .br-brand {
    flex: 1 1 100%;
  }
  .bgg-brand {
    font-size: 18px;
  }
}
</style>
