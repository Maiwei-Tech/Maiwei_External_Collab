<script setup lang="ts">
import { computed, ref, onMounted, watch } from "vue";
import { usePublicImageDisplay } from "@/composables/usePublicImageDisplay";
import { ElMessage, ElMessageBox } from "element-plus";
import { useUserStoreHook } from "@/store/modules/user";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import {
  getPurchaseExceptions,
  getItemTimeline,
  updateException,
  reviewException,
  uploadWarehouseImage,
  type PurchaseExceptionRaw,
  type FlowTimelineNode
} from "@/api/purchase-warehouse";

const RESOLUTION_OPTIONS: ResolutionStatus[] = [
  "待采购确认",
  "等待供应商",
  "待返工重检",
  "待关闭复核",
  "已关闭"
];
// 抽屉里可手动选的处理状态:排除「已关闭」(只能由管理员复核批准产生,防绕过复核)
const MANUAL_STATUS_OPTIONS = RESOLUTION_OPTIONS.filter(s => s !== "已关闭");

defineOptions({ name: "PurchaseWarehouseExceptions" });

type NodeCode = "qc" | "assembly_pack";
type NodeStatus =
  | "exception"
  | "reworked"
  | "done"
  | "pending"
  | "in_progress"
  | "cancelled";
type ResolutionStatus =
  | "待采购确认"
  | "等待供应商"
  | "待返工重检"
  | "待关闭复核"
  | "已关闭";

interface ExceptionRecord {
  id: number;
  sourceRowId: number;
  orderSn: string;
  purchaseOrderSn: string;
  itemId: number;
  productName: string;
  sku: string;
  supplierName: string;
  warehouseName: string;
  logisticsCompany: string;
  logisticsOrderNo: string;
  nodeCode: NodeCode;
  nodeName: string;
  nodeStatus: NodeStatus;
  attemptNo: number;
  quantityExpected: number;
  quantityActual: number;
  quantityException: number;
  exceptionType: string;
  exceptionDetail: string;
  sizeRemark: string;
  remark: string;
  handlerName: string;
  reviewerName: string;
  developer?: string;
  purchaser?: string;
  createdAt: string;
  updatedAt: string;
  attachments?: { url: string; name?: string }[];
  extra: {
    resolutionStatus: ResolutionStatus;
    rejectReason?: string;
    reviewedAt?: string;
  };
}

const records = ref<ExceptionRecord[]>([]);
const loading = ref(false);

function fmtTime(s?: string | null) {
  if (!s) return "";
  return s.replace("T", " ").slice(0, 16);
}
function mapRecord(r: PurchaseExceptionRaw): ExceptionRecord {
  return {
    id: r.id,
    sourceRowId: r.source_row_id,
    orderSn: r.order_sn,
    purchaseOrderSn: r.purchase_order_sn,
    itemId: r.item_id,
    productName: r.product_name,
    sku: r.sku,
    supplierName: r.supplier_name,
    warehouseName: r.warehouse_name,
    logisticsCompany: r.logistics_company,
    logisticsOrderNo: r.logistics_order_no,
    nodeCode: (r.node_code as NodeCode) ?? "qc",
    nodeName: r.node_name,
    nodeStatus: (r.node_status as NodeStatus) ?? "exception",
    attemptNo: r.attempt_no,
    quantityExpected: r.quantity_expected,
    quantityActual: r.quantity_actual,
    quantityException: r.quantity_exception,
    exceptionType: r.exception_type,
    exceptionDetail: r.exception_detail,
    sizeRemark: r.size_remark || "",
    remark: r.remark || "",
    handlerName: r.handler_name || "",
    reviewerName: r.reviewer_name || "",
    developer: r.developer || "",
    purchaser: r.purchaser || "",
    createdAt: fmtTime(r.created_at),
    updatedAt: fmtTime(r.updated_at),
    attachments: r.attachments || [],
    extra: {
      resolutionStatus: (r.extra?.resolution_status ||
        "待采购确认") as ResolutionStatus,
      rejectReason: r.extra?.reject_reason || "",
      reviewedAt: r.extra?.reviewed_at || ""
    }
  };
}
async function loadExceptions() {
  loading.value = true;
  try {
    const res = await getPurchaseExceptions();
    const fetched = (res?.records || []).map(mapRecord);
    // 空就是空,显示空态。原先这里在接口返回空数组时会回落成硬编码假单,
    // 其中一条 nodeStatus="reworked" 自称「返工记录」—— 而后端从未写过这个值,
    // 真实异常为 0 时会上屏,验收极易误判为「返工已实现」。
    records.value = fetched;
  } catch {
    ElMessage.error("加载异常列表失败");
    records.value = [];
  } finally {
    loading.value = false;
  }
}
onMounted(loadExceptions);

const warehouse = ref("");
const nodeFilter = ref("");
const resolution = ref("");
const selectedId = ref(records.value[0]?.id ?? 0);
const drawerOpen = ref(false);
const draftRemark = ref(records.value[0]?.remark ?? "");
const draftStatus = ref<string>(
  records.value[0]?.extra.resolutionStatus ?? "待采购确认"
);
const saving = ref(false);
const addingImg = ref(false);
const imgInput = ref<HTMLInputElement | null>(null);

const nodeStatusLabel: Record<NodeStatus, string> = {
  exception: "异常",
  reworked: "返工/重检",
  pending: "待处理",
  in_progress: "处理中",
  done: "已完成",
  cancelled: "已作废"
};

const nodeStatusClass: Partial<Record<NodeStatus, string>> = {
  exception: "danger",
  reworked: "warning",
  in_progress: "brand",
  done: "success"
};

// 处理状态徽章配色(已关闭=绿表已了结;待复核/待返工=琥珀;其余=默认灰)
const resolutionClass: Record<string, string> = {
  已关闭: "success",
  待关闭复核: "warning",
  待返工重检: "warning"
};

const selectedRecord = computed(() => {
  return (
    records.value.find(item => item.id === selectedId.value) ?? records.value[0]
  );
});

// 复核关闭:仅管理员可批准/驳回「待关闭复核」;「已关闭」为只读终态
const isAdmin = computed(() =>
  (useUserStoreHook().roles ?? []).includes("admin")
);
const isClosed = computed(
  () => selectedRecord.value?.extra.resolutionStatus === "已关闭"
);
const isReviewPending = computed(
  () => selectedRecord.value?.extra.resolutionStatus === "待关闭复核"
);
const reviewing = ref(false);

// 异常照片弹层查看器(复用 product-ops 的 el-image-viewer:内页预览 + 左右切换,不再跳新标签页)
const localProductImage = usePublicImageDisplay(() => (selectedRecord.value?.attachments || []).map(photo => photo.url));
const viewerOpen = ref(false);
const viewerSrc = ref<string[]>([]);
const viewerInitialIndex = ref(0);
function openPhotoViewer(i: number) {
  const list = (selectedRecord.value?.attachments ?? [])
    .map(p => localProductImage(p.url))
    .filter(Boolean);
  if (!list.length) return;
  viewerSrc.value = list;
  viewerInitialIndex.value = Math.max(0, i);
  viewerOpen.value = true;
}

// 选中记录变化时:同步「处理备注」草稿 + 拉该采购明细行(itemId)的真实节点时间线
watch(
  selectedRecord,
  record => {
    draftRemark.value = record?.remark ?? "";
    draftStatus.value = record?.extra.resolutionStatus ?? "待采购确认";
    loadTimeline(record?.itemId);
  },
  { immediate: true }
);

const warehouses = computed(() =>
  Array.from(new Set(records.value.map(item => item.warehouseName)))
);

function stageMatches(record: ExceptionRecord, stage: string) {
  if (!stage) return true;
  if (stage === "review") return record.extra.resolutionStatus === "待关闭复核";
  if (stage === "reworked")
    return (
      record.nodeStatus === "reworked" ||
      record.extra.resolutionStatus === "待返工重检"
    );
  return record.nodeCode === stage;
}

const filteredRecords = computed(() => {
  return records.value.filter(record => {
    return (
      (!warehouse.value || record.warehouseName === warehouse.value) &&
      stageMatches(record, nodeFilter.value) &&
      (!resolution.value || record.extra.resolutionStatus === resolution.value)
    );
  });
});

const metrics = computed(() => {
  const list = records.value;
  // 已关闭视为已了结,不计入活跃异常计数(否则同一条在多张卡重复计,像 bug)
  const active = list.filter(item => item.extra.resolutionStatus !== "已关闭");
  return {
    current: active.filter(item =>
      ["exception", "reworked"].includes(item.nodeStatus)
    ).length,
    qc: active.filter(item => item.nodeCode === "qc").length,
    assembly: active.filter(item => item.nodeCode === "assembly_pack").length,
    rework: active.filter(
      item =>
        item.nodeStatus === "reworked" ||
        item.extra.resolutionStatus === "待返工重检"
    ).length,
    review: list.filter(item => item.extra.resolutionStatus === "待关闭复核")
      .length,
    closed: list.filter(item => item.extra.resolutionStatus === "已关闭").length
  };
});

// 真实节点时间线:按记录的 itemId(稳定键)拉 flow_nodes 历史,替代原派生的固定 5 步示意
interface TimelineStep {
  name: string;
  sub: string;
  state: string;
  badge: string;
  badgeClass: string;
}
const timeline = ref<TimelineStep[]>([]);
const timelineLoading = ref(false);

function mapTimelineNode(n: FlowTimelineNode): TimelineStep {
  const status = n.node_status as NodeStatus;
  const parts: string[] = [];
  if (n.handler_name) parts.push(n.handler_name);
  const t = fmtTime(n.completed_at || n.created_at);
  if (t) parts.push(t);
  if (n.node_status === "exception" && n.exception_type)
    parts.push(`异常:${n.exception_type}`);
  const qty: string[] = [];
  if (n.quantity_actual != null) qty.push(`实检 ${n.quantity_actual}`);
  if (n.quantity_exception) qty.push(`异常 ${n.quantity_exception}`);
  if (qty.length) parts.push(qty.join(" / "));
  return {
    name: n.node_name + (n.attempt_no > 1 ? `（第 ${n.attempt_no} 次）` : ""),
    badge: nodeStatusLabel[status] || n.node_status,
    badgeClass: nodeStatusClass[status] || "default",
    sub: parts.join(" · ") || "—",
    state: n.node_status === "done" ? "done" : "active"
  };
}

async function loadTimeline(itemId?: number) {
  if (!itemId) {
    timeline.value = [];
    return;
  }
  timelineLoading.value = true;
  try {
    const res = await getItemTimeline(itemId);
    timeline.value = (res?.nodes || []).map(mapTimelineNode);
  } catch {
    timeline.value = [];
  } finally {
    timelineLoading.value = false;
  }
}

function selectRecord(record: ExceptionRecord) {
  selectedId.value = record.id;
  draftRemark.value = record.remark;
  draftStatus.value = record.extra.resolutionStatus;
  drawerOpen.value = true;
}

function refreshMock() {
  loadExceptions();
}

// 保存跟进:处理状态 + 处理备注落库
async function saveFollowup() {
  const record = selectedRecord.value;
  if (!record) return;
  saving.value = true;
  try {
    await updateException(record.id, {
      resolution_status: draftStatus.value,
      remark: draftRemark.value
    });
    record.remark = draftRemark.value;
    record.extra.resolutionStatus = draftStatus.value as ResolutionStatus;
    ElMessage.success("已保存");
    drawerOpen.value = false; // 处理完成(保存跟进/转返工/申请关闭)自动收起抽屉;补充图片不走此路
  } catch {
    ElMessage.error("保存失败");
  } finally {
    saving.value = false;
  }
}

// 状态流转快捷键(转返工 / 申请关闭):设状态并立即落库
async function setStatus(status: ResolutionStatus) {
  draftStatus.value = status;
  await saveFollowup();
}

// 复核「申请关闭」(仅管理员):批准→已关闭;驳回→回退 prev_status + 必填原因
async function reviewExc(action: "approve" | "reject") {
  const record = selectedRecord.value;
  if (!record) return;
  let reason: string | undefined;
  if (action === "reject") {
    try {
      const { value } = await ElMessageBox.prompt(
        "请填写驳回原因",
        "驳回申请关闭",
        {
          confirmButtonText: "确认驳回",
          cancelButtonText: "取消",
          inputType: "textarea",
          inputValidator: v => (v && v.trim() ? true : "驳回原因不能为空")
        }
      );
      reason = (value || "").trim();
    } catch {
      return; // 用户取消
    }
  }
  reviewing.value = true;
  try {
    await reviewException(record.id, action, reason);
    ElMessage.success(action === "approve" ? "已批准关闭" : "已驳回");
    drawerOpen.value = false;
    // 驳回回退到 prev_status(前端无从精确得知)、批准置已关闭:统一重拉列表拿后端真实态
    await loadExceptions();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "复核失败");
  } finally {
    reviewing.value = false;
  }
}

// 补充图片:图床上传 → 追加进该异常节点
function triggerAddImage() {
  imgInput.value?.click();
}
const MAX_ATTACHMENTS = 9; // 与质检页一致:异常照片 + 补充图片总数上限
async function onAddImage(e: Event) {
  const input = e.target as HTMLInputElement;
  let files = Array.from(input.files ?? []);
  const record = selectedRecord.value;
  if (!files.length || !record) {
    input.value = "";
    return;
  }
  const remaining = MAX_ATTACHMENTS - (record.attachments?.length ?? 0);
  if (remaining <= 0) {
    ElMessage.warning(`最多 ${MAX_ATTACHMENTS} 张,已达上限`);
    input.value = "";
    return;
  }
  let truncated = false;
  if (files.length > remaining) {
    files = files.slice(0, remaining);
    truncated = true;
  }
  addingImg.value = true;
  try {
    const urls: string[] = [];
    for (const file of files) {
      const up = await uploadWarehouseImage(file);
      if (up?.url) urls.push(up.url);
    }
    if (urls.length) {
      const added = urls.map(url => ({ url }));
      await updateException(record.id, { add_attachments: added });
      record.attachments = [...(record.attachments ?? []), ...added];
      if (truncated) {
        ElMessage.warning(
          `最多 ${MAX_ATTACHMENTS} 张,本次仅补充前 ${urls.length} 张`
        );
      } else if (urls.length === files.length) {
        ElMessage.success(`已补充 ${urls.length} 张图片`);
      } else {
        ElMessage.warning(
          `已补充 ${urls.length}/${files.length} 张,其余上传失败`
        );
      }
    } else {
      ElMessage.error("图片上传失败");
    }
  } catch {
    ElMessage.error("补充图片失败");
  } finally {
    addingImg.value = false;
    input.value = "";
  }
}

// 导出当前筛选结果为 CSV(前端生成,带 BOM 供 Excel 正确识别中文)
function exportCsv() {
  const rows = filteredRecords.value;
  if (!rows.length) {
    ElMessage.info("当前没有可导出的记录");
    return;
  }
  const cols: [string, (r: ExceptionRecord) => unknown][] = [
    ["采购单", r => r.purchaseOrderSn || r.orderSn],
    ["SKU", r => r.sku],
    ["品名", r => r.productName],
    ["供应商", r => r.supplierName],
    ["仓库", r => r.warehouseName],
    ["物流单", r => r.logisticsOrderNo],
    ["节点", r => r.nodeName],
    ["节点状态", r => nodeStatusLabel[r.nodeStatus] || r.nodeStatus],
    ["异常类型", r => r.exceptionType],
    ["异常数", r => r.quantityException],
    ["异常说明", r => r.exceptionDetail],
    ["开发", r => r.developer],
    ["采购", r => r.purchaser],
    ["处理状态", r => r.extra.resolutionStatus],
    ["处理备注", r => r.remark],
    ["更新时间", r => r.updatedAt]
  ];
  const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const csv =
    "﻿" +
    cols.map(c => c[0]).join(",") +
    "\n" +
    rows.map(r => cols.map(c => esc(c[1](r))).join(",")).join("\n");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `来货异常_${rows.length}条.csv`;
  a.click();
  URL.revokeObjectURL(a.href);
}
</script>

<template>
  <div class="purchase-exception-page">
    <PageHeader title="来货异常处理">
      <el-button @click="exportCsv">导出当前筛选</el-button>
      <el-button type="primary" :loading="loading" @click="refreshMock"
        >刷新</el-button
      >
    </PageHeader>

    <MetricGrid class="metrics">
      <MetricCard label="当前异常节点" :value="metrics.current" tone="danger" />
      <MetricCard label="质检异常" :value="metrics.qc" tone="warning" />
      <MetricCard label="组装异常" :value="metrics.assembly" tone="brand" />
      <MetricCard label="返工中" :value="metrics.rework" />
      <MetricCard label="待关闭复核" :value="metrics.review" />
      <MetricCard label="已关闭" :value="metrics.closed" tone="success" />
    </MetricGrid>

    <section class="workspace">
      <div class="list-panel">
        <div class="filters">
          <el-select v-model="warehouse" clearable placeholder="全部仓库">
            <el-option
              v-for="item in warehouses"
              :key="item"
              :label="item"
              :value="item"
            />
          </el-select>
          <el-select v-model="nodeFilter" clearable placeholder="全部节点">
            <el-option label="质检异常" value="qc" />
            <el-option label="组装异常" value="assembly_pack" />
            <el-option label="返工/重检" value="reworked" />
            <el-option label="关闭复核" value="review" />
          </el-select>
          <el-select v-model="resolution" clearable placeholder="全部处理状态">
            <el-option label="待采购确认" value="待采购确认" />
            <el-option label="等待供应商" value="等待供应商" />
            <el-option label="待返工重检" value="待返工重检" />
            <el-option label="待关闭复核" value="待关闭复核" />
            <el-option label="已关闭" value="已关闭" />
          </el-select>
        </div>

        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>节点时间</th>
                <th>仓库 / 节点</th>
                <th>PO / SKU</th>
                <th>异常类型 / 说明</th>
                <th>供应商</th>
                <th class="num-col">异常数</th>
                <th>节点状态</th>
                <th>处理状态</th>
                <th>处理备注</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="filteredRecords.length === 0">
                <td colspan="9" class="empty-cell">没有匹配的异常记录</td>
              </tr>
              <tr
                v-for="record in filteredRecords"
                :key="record.id"
                :class="{
                  selected: selectedRecord?.id === record.id,
                  closed: record.extra.resolutionStatus === '已关闭'
                }"
                @click="selectRecord(record)"
              >
                <td class="mono" data-label="更新">{{ record.updatedAt }}</td>
                <td data-label="仓库 / 节点">
                  <div class="stack">
                    <strong>{{ record.warehouseName }}</strong>
                    <span
                      >{{ record.nodeName }} / 第
                      {{ record.attemptNo }} 次</span
                    >
                  </div>
                </td>
                <td class="card-title">
                  <div class="stack">
                    <strong class="mono">{{
                      record.purchaseOrderSn || record.orderSn
                    }}</strong>
                    <span class="mono">{{ record.sku }}</span>
                  </div>
                </td>
                <td class="desc-cell" data-label="异常类型 / 说明">
                  <strong>{{ record.exceptionType }}</strong>
                  <span>：{{ record.exceptionDetail }}</span>
                </td>
                <td data-label="供应商">{{ record.supplierName }}</td>
                <td class="mono num-col" data-label="异常数">
                  {{ record.quantityException }}
                </td>
                <td data-label="节点状态">
                  <span
                    :class="[
                      'status-badge',
                      nodeStatusClass[record.nodeStatus] || 'default'
                    ]"
                  >
                    {{ nodeStatusLabel[record.nodeStatus] }}
                  </span>
                </td>
                <td data-label="处理状态">
                  <span
                    :class="[
                      'status-badge',
                      resolutionClass[record.extra.resolutionStatus] ||
                        'default'
                    ]"
                  >
                    {{ record.extra.resolutionStatus }}
                  </span>
                </td>
                <td class="desc-cell" data-label="处理备注">
                  {{ record.remark }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <el-drawer
        v-model="drawerOpen"
        :title="
          selectedRecord
            ? `${selectedRecord.nodeName}异常 · ${selectedRecord.sku}`
            : '异常详情'
        "
        direction="rtl"
        size="460px"
        class="exception-drawer"
      >
        <div v-if="selectedRecord" class="inspector">
          <p class="drawer-summary">{{ selectedRecord.exceptionDetail }}</p>
          <div class="inspector-body">
            <section>
              <h3>单据字段</h3>
              <dl class="field-grid">
                <dt>PO 单号</dt>
                <dd class="mono">
                  {{ selectedRecord.purchaseOrderSn || selectedRecord.orderSn }}
                </dd>
                <dt>SKU</dt>
                <dd class="mono">
                  {{ selectedRecord.productName }} / {{ selectedRecord.sku }}
                </dd>
                <dt>节点处理人</dt>
                <dd>{{ selectedRecord.handlerName || "-" }}</dd>
                <dt>开发 / 采购</dt>
                <dd>
                  {{ selectedRecord.developer || "-" }} /
                  {{ selectedRecord.purchaser || "-" }}
                </dd>
                <dt>供应商</dt>
                <dd>{{ selectedRecord.supplierName || "-" }}</dd>
                <dt>物流单号</dt>
                <dd class="mono">
                  {{ selectedRecord.logisticsOrderNo || "-" }}
                </dd>
              </dl>
            </section>

            <section v-if="selectedRecord.attachments?.length">
              <h3>异常照片</h3>
              <div class="exc-photos">
                <button
                  v-for="(p, i) in selectedRecord.attachments"
                  :key="i"
                  type="button"
                  class="exc-photo"
                  title="查看大图"
                  @click="openPhotoViewer(i)"
                >
                  <img
                    :src="localProductImage(p.url, true)"
                    referrerpolicy="no-referrer"
                    loading="lazy"
                    alt="异常照片"
                  />
                </button>
              </div>
            </section>

            <section>
              <h3>节点时间线</h3>
              <div v-if="timelineLoading" class="timeline-empty">加载中…</div>
              <div v-else-if="!timeline.length" class="timeline-empty">
                暂无节点记录
              </div>
              <div v-else class="timeline">
                <div
                  v-for="(step, i) in timeline"
                  :key="i"
                  :class="['step', step.state]"
                >
                  <span class="dot" />
                  <div>
                    <div class="step-main">
                      <span>{{ step.name }}</span>
                      <span :class="['status-badge', step.badgeClass]">{{
                        step.badge
                      }}</span>
                    </div>
                    <div class="step-sub">{{ step.sub }}</div>
                  </div>
                </div>
              </div>
            </section>

            <section v-if="isReviewPending && isAdmin" class="review-section">
              <h3>关闭复核</h3>
              <p class="review-hint">
                批准 = 直接关闭并锁定;驳回 = 弹窗填写原因后退回。
              </p>
              <div class="inspector-actions">
                <el-button
                  type="success"
                  :loading="reviewing"
                  @click="reviewExc('approve')"
                  >批准关闭</el-button
                >
                <el-button
                  type="danger"
                  :loading="reviewing"
                  @click="reviewExc('reject')"
                  >驳回</el-button
                >
              </div>
            </section>

            <section>
              <h3>处理跟进</h3>
              <div v-if="isClosed" class="closed-banner">
                已关闭 · 复核人 {{ selectedRecord.reviewerName || "-"
                }}{{
                  selectedRecord.extra.reviewedAt
                    ? " · " + selectedRecord.extra.reviewedAt
                    : ""
                }}
              </div>
              <div
                v-if="selectedRecord.extra.rejectReason && !isClosed"
                class="reject-note"
              >
                上次驳回原因:{{ selectedRecord.extra.rejectReason }}
              </div>
              <el-select
                v-if="!isClosed"
                v-model="draftStatus"
                placeholder="处理状态"
                style="width: 100%; margin-bottom: 10px"
              >
                <el-option
                  v-for="s in MANUAL_STATUS_OPTIONS"
                  :key="s"
                  :label="s"
                  :value="s"
                />
              </el-select>
              <el-input
                v-model="draftRemark"
                type="textarea"
                :rows="4"
                :disabled="isClosed"
                placeholder="记录供应商反馈、补发物流单号、退款扣款、返工结论等"
              />
            </section>

            <div v-if="!isClosed" class="inspector-actions">
              <el-button @click="setStatus('待返工重检')">转返工</el-button>
              <el-button
                :loading="addingImg"
                :disabled="(selectedRecord?.attachments?.length ?? 0) >= 9"
                @click="triggerAddImage"
                >补充图片</el-button
              >
              <el-button @click="setStatus('待关闭复核')">申请关闭</el-button>
              <el-button type="primary" :loading="saving" @click="saveFollowup"
                >保存跟进</el-button
              >
            </div>
            <input
              ref="imgInput"
              type="file"
              accept="image/*"
              multiple
              style="display: none"
              @change="onAddImage"
            />
          </div>
        </div>
      </el-drawer>
    </section>

    <el-image-viewer
      v-if="viewerOpen"
      :url-list="viewerSrc"
      :initial-index="viewerInitialIndex"
      teleported
      hide-on-click-modal
      @close="viewerOpen = false"
    />
  </div>
</template>

<style scoped lang="scss">
.purchase-exception-page {
  min-height: 100%;
  padding: 20px 24px 24px;
  color: var(--ink-strong);
}

.metrics {
  margin-bottom: 16px;
}

.workspace {
  display: block;
}

.list-panel {
  overflow: hidden;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-2);
}

.filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 12px;
  background: var(--surface-panel);
  border-bottom: 1px solid var(--line);

  :deep(.el-select) {
    width: 168px;
  }
}

.table-wrap {
  overflow: auto;
}

table {
  width: 100%;
  min-width: 1120px;
  border-collapse: collapse;
}

th,
td {
  padding: 12px 10px;
  text-align: left;
  vertical-align: top;
  border-bottom: 1px solid var(--line);
}

th {
  position: sticky;
  top: 0;
  z-index: 1;
  font-size: 12.5px;
  font-weight: 650;
  color: var(--ink-muted);
  background: var(--surface-panel);
}

tbody tr {
  cursor: pointer;
  transition: background 0.15s ease;

  &:hover {
    background: var(--ink-50);
  }

  &.selected {
    background: color-mix(in srgb, var(--brand-50), var(--surface-panel) 35%);
  }

  &.closed {
    color: var(--ink-muted);
    background: var(--surface-sunken);

    strong {
      font-weight: 500;
    }
  }
}

.mono {
  font-family: var(--font-mono);
  font-feature-settings:
    "tnum" 1,
    "zero" 1;
}

.stack {
  display: grid;
  gap: 3px;

  strong {
    font-weight: 650;
    color: var(--ink-strong);
  }

  span {
    font-size: 12.5px;
    color: var(--ink-muted);
  }
}

.desc-cell {
  max-width: 320px;
  color: var(--ink-body);
}

.num-col {
  text-align: right;
}

.status-badge {
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 8px;
  font-size: 12.5px;
  white-space: nowrap;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: 999px;

  &.brand {
    color: var(--brand-600);
    background: var(--brand-50);
    border-color: var(--brand-200);
  }

  &.success {
    color: var(--success);
    background: color-mix(in srgb, var(--success), transparent 92%);
    border-color: color-mix(in srgb, var(--success), transparent 70%);
  }

  &.warning {
    color: color-mix(in srgb, var(--warning), var(--ink-900) 32%);
    background: color-mix(in srgb, var(--warning), transparent 88%);
    border-color: color-mix(in srgb, var(--warning), transparent 58%);
  }

  &.danger {
    color: var(--danger);
    background: color-mix(in srgb, var(--danger), transparent 92%);
    border-color: color-mix(in srgb, var(--danger), transparent 70%);
  }
}

.empty-cell {
  padding: 40px 20px;
  color: var(--ink-muted);
  text-align: center;
}

.exception-drawer {
  max-width: 100%;

  :deep(.el-drawer__header) {
    padding: 16px 20px;
    margin-bottom: 0;
    color: var(--ink-strong);
    border-bottom: 1px solid var(--line);
  }

  :deep(.el-drawer__body) {
    padding: 0;
  }
}

.drawer-summary {
  padding: 14px 20px;
  margin: 0;
  line-height: 1.6;
  color: var(--ink-body);
  background: var(--surface-base);
  border-bottom: 1px solid var(--line);
}

.inspector-body {
  display: grid;
  gap: 16px;
  padding: 16px 20px 20px;

  h3 {
    margin: 0 0 8px;
    font-size: 14px;
    font-weight: 650;
  }
}

.field-grid {
  display: grid;
  grid-template-columns: 92px minmax(0, 1fr);
  gap: 9px 12px;
  margin: 0;

  dt {
    font-size: 13px;
    color: var(--ink-muted);
  }

  dd {
    min-width: 0;
    margin: 0;
    color: var(--ink-body);
    overflow-wrap: anywhere;
  }
}

.exc-photos {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;

  .exc-photo {
    padding: 0;
    border: 0;
    line-height: 0;
    background: none;
    cursor: zoom-in;
  }

  img {
    width: 64px;
    height: 64px;
    object-fit: cover;
    border: 1px solid var(--line);
    border-radius: var(--radius-md);
  }
}

.timeline {
  display: grid;
}

.timeline-empty {
  padding: 8px 0;
  font-size: 13px;
  color: var(--ink-muted);
}

.step {
  position: relative;
  display: grid;
  grid-template-columns: 18px 1fr;
  gap: 9px;
  padding-bottom: 12px;

  &:not(:last-child)::before {
    position: absolute;
    top: 18px;
    bottom: 0;
    left: 8px;
    width: 1px;
    content: "";
    background: var(--line-strong);
  }

  &.done .dot {
    background: color-mix(in srgb, var(--success), transparent 84%);
    border-color: var(--success);
  }

  &.active .dot {
    background: color-mix(in srgb, var(--warning), transparent 82%);
    border-color: var(--warning);
  }
}

.dot {
  position: relative;
  z-index: 1;
  width: 17px;
  height: 17px;
  margin-top: 2px;
  background: var(--surface-panel);
  border: 2px solid var(--line-strong);
  border-radius: 50%;
}

.step-main {
  display: flex;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
  font-weight: 600;
  color: var(--ink-strong);
}

.step-sub {
  margin-top: 2px;
  font-size: 12.5px;
  color: var(--ink-muted);
}

.inspector-actions {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;

  :deep(.el-button) {
    width: 100%;
    min-width: 0;
    margin-left: 0;
  }
}
.review-section {
  padding: 12px 14px;
  border: 1px solid var(--el-color-warning-light-5);
  border-radius: 10px;
  background: var(--el-color-warning-light-9);
}
.review-hint {
  margin: 0 0 10px;
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--ink-muted);
}
.closed-banner {
  padding: 8px 12px;
  margin-bottom: 10px;
  border-radius: 8px;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--el-color-success);
  background: var(--el-color-success-light-9);
  border: 1px solid var(--el-color-success-light-7);
}
.reject-note {
  padding: 8px 12px;
  margin-bottom: 10px;
  border-radius: 8px;
  font-size: 13.5px;
  line-height: 1.5;
  color: var(--el-color-danger);
  background: var(--el-color-danger-light-9);
  border: 1px solid var(--el-color-danger-light-7);
}

@media (max-width: 760px) {
  .purchase-exception-page {
    padding: 14px;
  }

  .filters {
    margin-bottom: 12px;
    border: 1px solid var(--line);
    border-radius: 12px;

    :deep(.el-select) {
      width: 100%;
    }

    /* 触控:筛选器提到 44px hit region */
    :deep(.el-select__wrapper) {
      min-height: 44px;
    }
  }

  .inspector-actions {
    grid-template-columns: 1fr;
  }

  .portal-page-header :deep(.el-button) {
    height: 44px;
  }

  /* 外层面板退场,筛选区与每条记录各自成卡,浮在 --surface-base 页底上 */
  .list-panel {
    overflow: visible;
    background: none;
    border: 0;
    border-radius: 0;
    box-shadow: none;
  }

  .table-wrap {
    overflow: visible;
  }

  /* 表格 reflow 成单列卡片流:桌面的 min-width:1120px 在此解除,不再横向溢出 */
  table {
    display: block;
    min-width: 0;
  }

  thead {
    display: none;
  }

  tbody {
    display: grid;
    gap: 10px;
  }

  tbody tr {
    display: grid;
    padding: 12px 14px;
    background: var(--surface-panel);
    border: 1px solid var(--line);
    border-radius: 12px;
  }

  td {
    display: grid;
    grid-template-columns: 76px minmax(0, 1fr);
    gap: 2px 10px;
    align-items: baseline;
    padding: 4px 0;

    /* 物流单号 / SKU 这类不可断长串不得撑破卡片(STYLE.md §6) */
    overflow-wrap: anywhere;
    border-bottom: 0;
  }

  /* 表头文案降级成每格的行内 label(文本恒左对齐,不跟随 .num-col 的右对齐) */
  td[data-label]::before {
    font-size: 13.5px;
    color: var(--ink-muted);
    text-align: left;
    content: attr(data-label);
  }

  /* 徽章是网格项,默认会被拉伸满列;收回内容宽度 */
  td .status-badge {
    justify-self: start;
  }

  /* 长文本:label 独占一行,正文整宽换行,不挤在 1fr 里。
     必须退回 block —— 用 grid 会把 <strong>类型</strong> 和 <span>：说明</span>
     拆成两个网格项各占一行(桌面是 table-cell,两者行内相接) */
  .desc-cell {
    display: block;
    max-width: none;

    &::before {
      display: block;
    }
  }

  /* 处理备注为空时整行收起,不留孤立 label */
  .desc-cell:empty {
    display: none;
  }

  /* PO / SKU 作卡片标题置顶;更新时间沉到卡片末尾 */
  .card-title {
    grid-template-columns: minmax(0, 1fr);
    order: -1;
    padding-top: 0;

    .stack strong {
      font-size: 15px;
    }
  }

  td[data-label="更新"] {
    order: 1;
    padding-bottom: 0;
  }

  /* 表格正文下限 13.5px(§5.3),不靠缩字解决拥挤 */
  .stack span {
    font-size: 13.5px;
  }

  .empty-cell {
    display: block;
    padding: 32px 16px;
  }

  /* 抽屉里唯一的自由输入:16px 以下 iOS 聚焦会强制放大整页 */
  .exception-drawer :deep(.el-textarea__inner) {
    font-size: 16px;
  }
}
</style>
