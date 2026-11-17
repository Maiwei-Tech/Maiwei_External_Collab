<script setup lang="ts">
/**
 * 操作日志(admin / 授权主管)。
 *
 * 记录 listing 运营台 + 美工工作台的改动型操作:谁 / 何时 / 什么动作 / 对象(SKU 或关联组)/ 详情。
 * 数据源:后端 /api/op-log/records(载体 listing_product_events)。
 * 支持按 模块 / 动作 / 操作人 / 时间段 / SKU / 组 筛选 + 分页;可切「仅真人操作」。
 */
import { ref, reactive, computed, onMounted } from "vue";
import { ElMessage } from "element-plus";
import {
  getOpLogRecords,
  getOpLogFilters,
  type OpLogItem,
  type OpLogFilters
} from "@/api/opLog";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import ListRow from "@/components/portal/ListRow.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";

defineOptions({ name: "OperationLogs" });

const IconRefresh = useRenderIcon("ph/arrow-clockwise");
const IconSearch = useRenderIcon("ph/magnifying-glass");
const IconCopy = useRenderIcon("ph/copy");

const loading = ref(false);
const errored = ref(false);
const items = ref<OpLogItem[]>([]);
const total = ref(0);
const filterOpts = ref<OpLogFilters>({
  eventTypes: [],
  actors: [],
  modules: []
});
const canViewAll = ref(true); // false = 普通员工,只看自己
const selectedId = ref<number | null>(null);

type DetailField = {
  key: string;
  label: string;
  value: string;
  mono?: boolean;
};

const DETAIL_LABELS: Record<string, string> = {
  action: "动作",
  target: "目标",
  source: "来源",
  status: "状态",
  ok: "是否成功",
  operator: "操作人",
  designer: "美工",
  newDesigner: "新美工",
  new_designer: "新美工",
  oldDesigner: "原美工",
  old_designer: "原美工",
  sets: "套数",
  sku: "SKU",
  skuCount: "SKU 数量",
  sku_count: "SKU 数量",
  image_count: "图片数量",
  imageCount: "图片数量",
  issuesCount: "问题数",
  issues_count: "问题数",
  productType: "产品类型",
  product_type: "产品类型",
  marketplaceId: "站点",
  marketplace_id: "站点",
  recordId: "关联记录 ID",
  record_id: "关联记录 ID",
  submissionId: "提交编号",
  submission_id: "提交编号",
  feed_id: "请求编号",
  feedId: "请求编号",
  groupType: "组类型",
  group_type: "组类型"
};

function isoDaysAgo(days: number): string {
  const d = new Date(Date.now() - days * 86400000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

const filters = reactive({
  module: "", // '' | 'ops' | 'artwork'
  event_type: "",
  actor_uid: "",
  sku: "",
  date_from: isoDaysAgo(7),
  date_to: "",
  real_only: false,
  page: 1,
  page_size: 50
});

const MODULE_SEG = [
  { value: "", label: "全部" },
  { value: "ops", label: "运营台" },
  { value: "artwork", label: "美工工作台" }
];

const totalPages = computed(() =>
  Math.max(1, Math.ceil(total.value / filters.page_size))
);
const selectedItem = computed(() => {
  const id = selectedId.value;
  return items.value.find(item => item.id === id) || items.value[0] || null;
});

function moduleLabel(m: string | null): string {
  if (m === "artwork") return "美工";
  if (m === "ops") return "运营台";
  return "系统";
}
function moduleClass(m: string | null): string {
  if (m === "artwork") return "m-art";
  if (m === "ops") return "m-ops";
  return "m-sys";
}

function objectLabel(it: OpLogItem): string {
  if (it.sku) return it.sku;
  if (it.groupId != null) return `组 #${it.groupId}`;
  return "—";
}

// 编辑 SKU 资料的字段名 → 中文(INFO_UPDATE 摘要用)
const FIELD_CN: Record<string, string> = {
  product_name: "品名",
  purchase_notes: "采购注意",
  supplier_name: "供应商",
  purchase_url: "采购链接",
  supplier_url1: "供应商链接",
  amazon_ref1: "竞品链接1",
  amazon_ref2: "竞品链接2",
  amazon_ref3: "竞品链接3",
  competitor_asin: "竞品ASIN",
  developer: "开发人"
};
const short = (v: unknown, n = 26): string => {
  const s = String(v ?? "").trim();
  return s.length > n ? s.slice(0, n) + "…" : s;
};

/** 详情摘要:按事件类型讲清「改了什么、从什么改成什么」。 */
function detailPreview(it: OpLogItem): string {
  const d = it.detail;
  if (d == null) return "";
  if (typeof d === "string") return d.slice(0, 110);
  const t = String(it.eventType || "");
  try {
    if (t === "ARTWORK_ASSIGN" || t === "GROUP_ASSIGN" || t === "REASSIGN") {
      const oldD = d.old_designer || d.oldDesigner || d.from;
      const newD = d.new_designer || d.newDesigner || d.designer || d.to;
      const parts = [
        oldD && oldD !== newD
          ? `美工 ${oldD} → ${newD}`
          : `分配给 ${newD || "?"}`
      ];
      if (d.reason) parts.push(`原因:${short(d.reason, 40)}`);
      if (d.source === "data_fix") parts.push("数据修正");
      return parts.join(" · ");
    }
    if (t === "ARTWORK_UNASSIGN" || t === "ARTWORK_ASSIGN_REVERT") {
      const who = d.designer || d.old_designer || "";
      return (
        `${who ? `原美工 ${who}` : ""}${
          d.reason ? ` · ${short(d.reason, 40)}` : ""
        }`.trim() || "取消/回退分配"
      );
    }
    if (t === "ARTWORK_UPLOAD") {
      return `上传 ${d.image_count ?? d.uploadedImages ?? "?"} 张成品图`;
    }
    if (t === "ARTWORK_REVISION") {
      const parts = [`修图上传 ${d.uploadedImages ?? "?"} 张`];
      if (d.prevSets !== undefined && d.newSets !== undefined) {
        parts.push(
          `套数 ${d.prevSets} → ${d.newSets}${
            Number(d.addedSets) ? `(+${d.addedSets})` : ""
          }`
        );
      }
      if (d.note) parts.push(`备注:${short(d.note, 30)}`);
      return parts.join(" · ");
    }
    if (t === "ARTWORK_IMAGE_DELETE") {
      const n = Array.isArray(d.deleted) ? d.deleted.length : "?";
      return `删除 ${n} 张${d.reason ? ` · ${short(d.reason, 50)}` : ""}`;
    }
    if (t === "ARTWORK_NOTE_IMAGE") {
      return `上传参考图 ${d.count ?? "?"} 张(给美工看,不替换主图)`;
    }
    if (t === "MAIN_IMAGE_REPLACED") return `新主图:${short(d.url, 50)}`;
    if (t === "ARTWORK_RETURNED") {
      return `打回给运营${d.operator ? `(美工 ${d.operator})` : ""}${
        d.reason ? ` · 原因:${short(d.reason, 44)}` : ""
      }`;
    }
    if (t === "INFO_UPDATE" && d.changed && typeof d.changed === "object") {
      const items = Object.entries(d.changed as Record<string, any>).map(
        ([k, v]) =>
          `${FIELD_CN[k] || k}:${short(v?.old, 14) || "(空)"} → ${short(
            v?.new,
            18
          )}`
      );
      return (
        items.slice(0, 3).join(";") +
        (items.length > 3 ? ` 等 ${items.length} 项` : "")
      );
    }
    if (t === "PRODUCT_DEVELOPER_TRANSFER") {
      const oldD = d.old_developer || d.from || d.old;
      const newD = d.new_developer || d.to || d.new || d.developer;
      return oldD || newD
        ? `开发人 ${oldD || "?"} → ${newD || "?"}`
        : "开发人移交";
    }
    if (t === "LINGXING_UPLOAD") {
      return (
        [
          d.product_name && short(d.product_name, 24),
          d.cg_price != null && `成本¥${d.cg_price}`,
          d.supplier_name && short(d.supplier_name, 18)
        ]
          .filter(Boolean)
          .join(" · ") || "领星上传"
      );
    }
    if (t === "AI_GENERATE") {
      return d.parsed?.title
        ? `标题:${short(d.parsed.title, 60)}`
        : "AI 生成文案";
    }
    if (t === "LISTING_SUBMIT" || t === "LISTING_PATCH") {
      return (
        [d.marketplaceId, d.shopName, d.status].filter(Boolean).join(" · ") ||
        "SP-API 提交"
      );
    }
  } catch {
    /* 单条摘要失败不影响整页,落到通用逻辑 */
  }
  if (d.action) return `${d.action}${d.target ? " · " + d.target : ""}`;
  const parts: string[] = [];
  if (d.status !== undefined) parts.push(`状态=${d.status}`);
  if (d.sets !== undefined && d.sets !== null) parts.push(`套数=${d.sets}`);
  if (d.skuCount !== undefined) parts.push(`共${d.skuCount}个`);
  if (d.marketplaceId) parts.push(d.marketplaceId);
  if (d.groupType) parts.push(d.groupType);
  if (parts.length) return parts.join(" · ");
  const kv = Object.entries(d)
    .filter(
      ([, v]) =>
        ["string", "number", "boolean"].includes(typeof v) &&
        String(v).trim() !== ""
    )
    .slice(0, 3)
    .map(([k, v]) => `${k}=${short(v, 24)}`);
  return kv.join(" · ") || "点开看详情";
}

function detailJson(it: OpLogItem): string {
  try {
    return JSON.stringify(it.detail, null, 2);
  } catch {
    return String(it.detail);
  }
}
function detailLabel(key: string): string {
  return (
    DETAIL_LABELS[key] ||
    key.replace(/_/g, " ").replace(/([a-z0-9])([A-Z])/g, "$1 $2")
  );
}
function detailValue(value: unknown): string {
  if (value == null) return "—";
  if (typeof value === "string") return value || "—";
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}
function detailValueIsMono(key: string, value: string): boolean {
  return (
    /(id|uid|sku|source|feed|marketplace|submission)/i.test(key) ||
    /^[A-Za-z0-9_-]{10,}$/.test(value)
  );
}
function detailFields(it: OpLogItem): DetailField[] {
  const d = it.detail;
  if (d == null) return [];
  if (typeof d !== "object" || Array.isArray(d)) {
    return [
      {
        key: "detail",
        label: "详情",
        value: detailValue(d)
      }
    ];
  }
  return Object.entries(d)
    .filter(([, value]) => value !== undefined && typeof value !== "function")
    .map(([key, value]) => {
      const text = detailValue(value);
      return {
        key,
        label: detailLabel(key),
        value: text,
        mono: detailValueIsMono(key, text)
      };
    });
}
function detailSummaryChips(it: OpLogItem): string[] {
  const chips: string[] = [moduleLabel(it.module), it.eventLabel];
  const obj = objectLabel(it);
  if (obj !== "—") chips.push(`对象 ${obj}`);
  const preview = detailPreview(it);
  if (preview) chips.push(preview);

  const d = it.detail;
  if (d && typeof d === "object" && !Array.isArray(d)) {
    const data = d as Record<string, unknown>;
    if (data.status !== undefined)
      chips.push(`状态 ${detailValue(data.status)}`);
    if (data.image_count !== undefined) {
      chips.push(`图片 ${detailValue(data.image_count)} 张`);
    }
    if (data.imageCount !== undefined) {
      chips.push(`图片 ${detailValue(data.imageCount)} 张`);
    }
    if (data.sets !== undefined && data.sets !== null) {
      chips.push(`套数 ${detailValue(data.sets)}`);
    }
    if (data.skuCount !== undefined) {
      chips.push(`SKU ${detailValue(data.skuCount)} 个`);
    }
    const feedId = data.feed_id ?? data.feedId;
    if (feedId !== undefined) chips.push(`请求 ${detailValue(feedId)}`);
  }

  return [...new Set(chips.filter(Boolean))].slice(0, 6);
}
function detailTitle(it: OpLogItem): string {
  const obj = objectLabel(it);
  return obj !== "—" ? obj : it.eventLabel;
}
function detailMetaLine(it: OpLogItem): string {
  return `${it.eventLabel} · ${it.actor || "系统"} · ${it.occurredAt || "—"}`;
}
function detailInspectorFields(it: OpLogItem): DetailField[] {
  const fields = detailFields(it);
  const used = new Set(fields.map(field => field.key));
  const extras: DetailField[] = [
    {
      key: "record_id",
      label: "记录 ID",
      value: `#${it.id}`,
      mono: true
    },
    {
      key: "object",
      label: "对象",
      value: objectLabel(it),
      mono: true
    },
    {
      key: "actor",
      label: "操作人",
      value: it.actor || "系统"
    },
    {
      key: "occurred_at",
      label: "发生时间",
      value: it.occurredAt || "—",
      mono: true
    }
  ];

  for (const field of extras) {
    if (!used.has(field.key) && field.value !== "—") fields.push(field);
  }
  return fields;
}
async function copyDetailJson(it: OpLogItem) {
  try {
    await navigator.clipboard.writeText(detailJson(it));
    ElMessage.success("已复制详情 JSON");
  } catch {
    ElMessage.error("复制失败,请手动选择文本复制");
  }
}
function selectRow(it: OpLogItem) {
  selectedId.value = it.id;
}

async function loadFilters() {
  try {
    filterOpts.value = await getOpLogFilters();
    canViewAll.value = filterOpts.value.canViewAll !== false;
  } catch {
    /* 下拉失败不致命 */
  }
}

async function load() {
  loading.value = true;
  try {
    const res = await getOpLogRecords({
      module: filters.module || undefined,
      event_type: filters.event_type || undefined,
      actor_uid: filters.actor_uid || undefined,
      sku: filters.sku.trim() || undefined,
      date_from: filters.date_from || undefined,
      date_to: filters.date_to || undefined,
      real_only: filters.real_only || undefined,
      page: filters.page,
      page_size: filters.page_size
    });
    items.value = res.items;
    total.value = res.total;
    if (!res.items.length) selectedId.value = null;
    else if (!res.items.some(item => item.id === selectedId.value)) {
      selectedId.value = res.items[0].id;
    }
    errored.value = false;
  } catch {
    errored.value = true;
    ElMessage.error("加载操作日志失败");
  } finally {
    loading.value = false;
  }
}

function reload() {
  filters.page = 1;
  load();
}
function setModule(m: string) {
  filters.module = m;
  reload();
}
function prevPage() {
  if (filters.page > 1) {
    filters.page -= 1;
    load();
  }
}
function nextPage() {
  if (filters.page < totalPages.value) {
    filters.page += 1;
    load();
  }
}

onMounted(async () => {
  await loadFilters();
  await load();
});
</script>

<template>
  <div class="oplog">
    <PageHeader
      title="操作日志"
      icon="ri/history-line"
      :subtitle="
        canViewAll
          ? `运营台 + 美工工作台操作审计 · 共 ${total} 条`
          : `我的操作记录 · 共 ${total} 条（仅本人）`
      "
    >
      <el-button
        class="studio-ghost"
        :icon="IconRefresh"
        :disabled="loading"
        @click="reload"
      >
        刷新
      </el-button>
    </PageHeader>

    <!-- 左:筛选 + 细线行列表;右:当前记录的详情票据(STYLE.md §4.3 队列 + 右侧票据) -->
    <div class="op-console">
      <SectionCard flush class="op-list">
        <div class="op-tools">
          <SegmentedControl
            :model-value="filters.module"
            :options="MODULE_SEG"
            aria-label="模块"
            @update:model-value="setModule"
          />
          <el-select
            v-model="filters.event_type"
            class="tool-action"
            placeholder="全部"
            aria-label="动作"
            @change="reload"
          >
            <template #prefix>
              <span class="tool-prefix">动作</span>
            </template>
            <el-option label="全部" value="" />
            <el-option
              v-for="e in filterOpts.eventTypes"
              :key="e.value"
              :label="e.label"
              :value="e.value"
            />
          </el-select>
          <el-select
            v-if="canViewAll"
            v-model="filters.actor_uid"
            class="tool-actor"
            placeholder="全部"
            aria-label="操作人"
            @change="reload"
          >
            <template #prefix>
              <span class="tool-prefix">操作人</span>
            </template>
            <el-option label="全部" value="" />
            <el-option
              v-for="a in filterOpts.actors"
              :key="a.actorUid"
              :label="`${a.actor} (${a.count})`"
              :value="a.actorUid"
            />
          </el-select>
          <span class="tool-dates">
            <span class="tool-label">从</span>
            <el-date-picker
              v-model="filters.date_from"
              type="date"
              value-format="YYYY-MM-DD"
              placeholder="选择日期"
              aria-label="开始日期"
              @change="reload"
            />
            <span class="tool-label">到</span>
            <el-date-picker
              v-model="filters.date_to"
              type="date"
              value-format="YYYY-MM-DD"
              placeholder="选择日期"
              aria-label="结束日期"
              @change="reload"
            />
          </span>
          <el-input
            v-model="filters.sku"
            class="tool-search"
            :prefix-icon="IconSearch"
            placeholder="按 SKU 搜索，回车"
            clearable
            @keyup.enter="reload"
            @clear="reload"
          />
          <el-checkbox
            v-if="canViewAll"
            v-model="filters.real_only"
            class="tool-real"
            @change="reload"
          >
            仅真人操作
          </el-checkbox>
        </div>

        <!-- 结果区:重读时旧行留着但置灰 + inert,并标明是上次的结果;筛选条不遮 -->
        <div class="rows-wrap">
          <StatusBadge
            v-if="loading && items.length"
            tone="brand"
            class="stale-badge"
          >
            正在读取 · 下面是上次已加载结果
          </StatusBadge>
          <div
            :class="['op-rows', { 'is-stale': loading && items.length }]"
            :inert="loading && items.length > 0"
            :aria-busy="loading"
          >
            <div
              v-if="loading && !items.length"
              class="op-skeleton"
              aria-hidden="true"
            >
              <div v-for="i in 8" :key="i" class="sk-row">
                <span class="sk-lines">
                  <span class="motion-skeleton sk-l1" />
                  <span class="motion-skeleton sk-l2" />
                </span>
                <span class="sk-lines sk-end">
                  <span class="motion-skeleton sk-time" />
                  <span class="motion-skeleton sk-who" />
                </span>
              </div>
            </div>
            <EmptyState
              v-else-if="errored"
              size="compact"
              icon="ph/warning"
              title="读取失败"
              description="请检查后端服务。"
            />
            <EmptyState
              v-else-if="!items.length"
              size="compact"
              icon="ph/tray"
              title="暂无操作记录"
              description="当前筛选没有匹配的记录。"
            />
            <template v-else>
              <!-- 整行是原生按钮:点一下 / 回车 / 空格都是选中这一条 -->
              <ListRow
                v-for="it in items"
                :key="it.id"
                as="button"
                :chevron="false"
                :active="selectedItem?.id === it.id"
                :meta="detailPreview(it)"
                class="op-row"
                @click="selectRow(it)"
              >
                <template #title>
                  <span class="op-title">
                    <span class="op-event">{{ it.eventLabel }}</span>
                    <span v-if="objectLabel(it) !== '—'" class="op-obj">{{
                      objectLabel(it)
                    }}</span>
                  </span>
                </template>
                <template #trailing>
                  <span class="op-when">
                    <span class="op-time">{{ it.occurredAt || "" }}</span>
                    <span class="op-who">
                      <span :class="{ 'is-system': !it.actorUid }">{{
                        it.actor || "系统"
                      }}</span>
                      <span :class="['op-module', moduleClass(it.module)]">{{
                        moduleLabel(it.module)
                      }}</span>
                    </span>
                  </span>
                </template>
              </ListRow>
            </template>
          </div>
        </div>

        <template #footer>
          <div class="op-pager">
            <span class="op-pager-info">
              第 <b>{{ filters.page }}</b> / {{ totalPages }} 页 · 共
              {{ total }} 条
            </span>
            <span class="op-pager-btns">
              <el-button
                class="studio-ghost"
                size="small"
                :disabled="filters.page <= 1 || loading"
                @click="prevPage"
              >
                上一页
              </el-button>
              <el-button
                class="studio-ghost"
                size="small"
                :disabled="filters.page >= totalPages || loading"
                @click="nextPage"
              >
                下一页
              </el-button>
            </span>
          </div>
        </template>
      </SectionCard>

      <!-- 右:详情。换一条时内容淡出淡入(动效件 ⑤) -->
      <SectionCard class="op-detail">
        <Transition name="motion-swap" mode="out-in">
          <div v-if="selectedItem" :key="selectedItem.id" class="insp">
            <div class="insp-head">
              <div class="insp-name">
                <span
                  :class="{ 'is-code': objectLabel(selectedItem) !== '—' }"
                  >{{ detailTitle(selectedItem) }}</span
                >
                <StatusBadge :dot="false">
                  {{ moduleLabel(selectedItem.module) }}
                </StatusBadge>
              </div>
              <div class="insp-sub">{{ detailMetaLine(selectedItem) }}</div>
              <el-button
                class="studio-ghost insp-copy"
                size="small"
                :icon="IconCopy"
                @click="copyDetailJson(selectedItem)"
              >
                复制完整详情
              </el-button>
            </div>

            <section class="insp-sec">
              <h3 class="insp-sec-title">操作时间线</h3>
              <ol class="timeline">
                <li class="tl-item">
                  <b>{{ selectedItem.eventLabel }}</b>
                  <span>
                    {{ selectedItem.occurredAt || "—" }} ·
                    {{ moduleLabel(selectedItem.module) }} ·
                    {{ selectedItem.actor || "系统" }}
                  </span>
                </li>
                <li class="tl-item is-muted">
                  <b>当前选中记录</b>
                  <span class="is-code">#{{ selectedItem.id }}</span>
                </li>
              </ol>
            </section>

            <section class="insp-sec">
              <h3 class="insp-sec-title">业务摘要</h3>
              <div class="chips">
                <span
                  v-for="chip in detailSummaryChips(selectedItem)"
                  :key="chip"
                  class="chip"
                >
                  {{ chip }}
                </span>
              </div>
            </section>

            <section class="insp-sec">
              <h3 class="insp-sec-title">字段详情</h3>
              <FactList v-if="detailInspectorFields(selectedItem).length">
                <FactItem
                  v-for="field in detailInspectorFields(selectedItem)"
                  :key="field.key"
                  :label="field.label"
                >
                  <span :class="{ 'is-code': field.mono }">{{
                    field.value
                  }}</span>
                </FactItem>
              </FactList>
              <p v-else class="insp-empty">暂无更多结构化详情</p>
            </section>

            <details class="raw">
              <summary>
                <IconifyIconOffline
                  icon="ph/caret-right"
                  class="raw-caret is-closed"
                  aria-hidden="true"
                />
                <IconifyIconOffline
                  icon="ph/caret-down"
                  class="raw-caret is-open"
                  aria-hidden="true"
                />
                原始 JSON
              </summary>
              <pre class="raw-json">{{ detailJson(selectedItem) }}</pre>
            </details>
          </div>
          <EmptyState
            v-else
            key="none"
            size="compact"
            icon="ph/file-search"
            title="选择一条日志后在这里查看详情"
          />
        </Transition>
      </SectionCard>
    </div>

    <p class="op-note">
      仅记录改动型操作（创建、编辑、分配、提交、上传等）与关键点击 ·
      浏览页面记录见「使用情况」
    </p>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * 操作日志 · 队列 + 右侧票据(STYLE.md §4.3)
 *   PageHeader(刷新)→ 左:筛选条 + 细线行列表 + 翻页;右:当前记录详情(事实列表)
 *   按页面自己的宽度排(容器查询 oplog):宽 ≥ 960 两栏,列表内部滚动、详情吸顶;再窄一栏
 * ============================================================ */
.oplog {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 0 20px 56px;
  container: oplog / inline-size;
}

.op-console {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

@container oplog (width >= 960px) {
  .op-console {
    grid-template-columns: minmax(0, 1fr) minmax(320px, 380px);
  }

  .op-rows {
    max-height: max(360px, calc(100vh - 380px));
    overflow: auto;
  }

  .op-detail {
    position: sticky;
    top: 16px;
  }

  .insp {
    max-height: calc(100vh - 150px);
    overflow: auto;
  }
}

/* ---------- 筛选条 ---------- */
.op-tools {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 12px;
  align-items: center;
  padding: 12px 16px;
  border-bottom: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
}

.tool-prefix,
.tool-label {
  font-size: var(--text-sm);
  color: var(--ink-muted);
  white-space: nowrap;
}

.tool-action {
  width: 200px;
}

.tool-actor {
  width: 180px;
}

.tool-dates {
  display: inline-flex;
  gap: 8px;
  align-items: center;

  :deep(.el-date-editor) {
    --el-date-editor-width: 150px;
  }
}

.tool-search {
  flex: 1 1 180px;
  min-width: 0;
}

.tool-real {
  margin-right: 0;
}

/* ---------- 列表 ---------- */
.rows-wrap {
  position: relative;
}

.stale-badge {
  position: absolute;
  top: 10px;
  right: 16px;
  z-index: 1;
}

.op-rows {
  transition: opacity var(--motion-fast) var(--ease-out);

  &.is-stale {
    opacity: 0.55;
  }
}

.op-title {
  display: inline-flex;
  gap: 10px;
  align-items: baseline;
  min-width: 0;
}

.op-event {
  font-weight: 600;
  color: var(--ink-strong);
}

/* SKU / 组号:机器短码 */
.op-obj {
  overflow: hidden;
  text-overflow: ellipsis;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  font-weight: 500;
  color: var(--ink-body);
}

.op-when {
  display: flex;
  flex-direction: column;
  gap: 1px;
  align-items: flex-end;
}

.op-time {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  font-variant-numeric: tabular-nums;
  color: var(--ink-body);
  white-space: nowrap;
}

.op-who {
  display: inline-flex;
  gap: 8px;
  font-size: var(--text-sm);
  color: var(--ink-body);
  white-space: nowrap;
}

/* 系统写入的记录(没有真人操作人)整体压一档,和原来的灰色「系统」标签同一个意思 */
.op-module {
  color: var(--ink-body);
}

.is-system,
.op-module.m-sys {
  color: var(--ink-muted);
}

@container oplog (width < 560px) {
  .op-row {
    flex-wrap: wrap;
  }

  .op-row :deep(.prow-main) {
    flex-basis: 100%;
  }

  .op-when {
    flex-direction: row;
    gap: 10px;
    align-items: baseline;
  }
}

/* ---------- 占位 ---------- */
.sk-row {
  display: flex;
  gap: 16px;
  align-items: center;
  padding: 14px 16px;

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
  }
}

.sk-lines {
  display: grid;
  flex: 1;
  gap: 6px;
}

.sk-end {
  flex: none;
  justify-items: end;
}

.sk-l1 {
  width: 38%;
  height: 13px;
  border-radius: var(--radius-md);
}

.sk-l2 {
  width: 66%;
  height: 11px;
  border-radius: var(--radius-md);
}

.sk-time {
  width: 136px;
  height: 11px;
  border-radius: var(--radius-md);
}

.sk-who {
  width: 88px;
  height: 11px;
  border-radius: var(--radius-md);
}

/* ---------- 翻页 ---------- */
.op-pager {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  justify-content: space-between;
}

.op-pager-info {
  font-size: var(--text-reading);
  color: var(--ink-muted);

  b {
    font-family: var(--font-mono);
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: var(--ink-strong);
  }
}

.op-pager-btns {
  display: inline-flex;
  gap: 8px;

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
}

/* ---------- 右:详情 ---------- */
.insp {
  display: grid;
  gap: 18px;
}

.insp-head {
  display: grid;
  gap: 6px;
  justify-items: start;
}

.insp-name {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;
  font-size: var(--text-md);
  font-weight: 600;
  line-height: 1.4;
  color: var(--ink-strong);
  overflow-wrap: anywhere;
}

.insp-sub {
  font-size: var(--text-reading);
  line-height: 1.5;
  color: var(--ink-muted);
}

.insp-copy {
  margin-top: 4px;
}

.insp-sec-title {
  margin: 0 0 10px;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--ink-muted);
}

.timeline {
  display: grid;
  gap: 10px;
  padding: 0;
  margin: 0;
  list-style: none;
}

.tl-item {
  position: relative;
  display: grid;
  gap: 1px;
  min-width: 0;
  padding-left: 18px;

  &::before {
    position: absolute;
    top: 7px;
    left: 1px;
    width: 7px;
    height: 7px;
    content: "";
    background: var(--ink-body);
    border-radius: 50%;
  }

  &.is-muted::before {
    background: transparent;
    box-shadow: inset 0 0 0 1.5px var(--ink-ghost);
  }

  b {
    font-size: var(--text-reading);
    font-weight: 600;
    line-height: 1.4;
    color: var(--ink-strong);
  }

  span {
    font-size: var(--text-reading);
    color: var(--ink-muted);
    overflow-wrap: anywhere;
  }
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip {
  display: inline-flex;
  align-items: center;
  padding: 1px 8px;
  font-size: var(--text-sm);
  line-height: 1.6;
  color: var(--ink-body);
  background: var(--surface-sunken);
  border: 1px solid color-mix(in srgb, var(--line) 90%, transparent);
  border-radius: var(--radius-control);
}

.insp-empty {
  margin: 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

/* ID、SKU、请求编号这类机器文字 */
.is-code {
  font-family: var(--font-mono);
}

.raw {
  border-top: 1px solid color-mix(in srgb, var(--line) 80%, transparent);

  summary {
    display: flex;
    gap: 6px;
    align-items: center;
    padding: 12px 0 4px;
    font-size: var(--text-sm);
    font-weight: 600;
    color: var(--ink-muted);
    cursor: pointer;
    list-style: none;
    transition: color var(--motion-fast) var(--ease-out);

    &::-webkit-details-marker {
      display: none;
    }

    &:hover {
      color: var(--ink-strong);
    }

    &:focus-visible {
      outline: 2px solid var(--brand-600);
      outline-offset: 2px;
      border-radius: var(--radius-control);
    }
  }
}

.raw-caret {
  font-size: var(--text-base);
}

.raw-caret.is-open,
.raw[open] .raw-caret.is-closed {
  display: none;
}

.raw[open] .raw-caret.is-open {
  display: inline-block;
}

.raw-json {
  max-height: 260px;
  padding: 10px 12px;
  margin: 8px 0 0;
  overflow: auto;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  line-height: 1.55;
  color: var(--ink-body);
  word-break: break-word;
  white-space: pre-wrap;
  background: var(--surface-sunken);
  border: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
  border-radius: var(--radius-control);
}

.op-note {
  margin: 12px 2px 0;
  font-size: var(--text-sm);
  color: var(--ink-muted);
}
</style>
