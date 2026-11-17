<script setup lang="ts">
import { onMounted, ref } from "vue";
import { http } from "@/utils/http";
import ComposeDialog from "./ComposeDialog.vue";
import {
  shippingError,
  planStatus,
  approvalProgress,
  shippingChannel,
  trackingReadError
} from "./copy";
import DispatchDialog from "./DispatchDialog.vue";

const props = defineProps<{ taskId?: number }>();
const emit = defineEmits<{ close: [] }>();
interface Approval {
  instanceCode: string;
  serial: string;
  status: string;
  startedAt: string;
  handler: string;
  node: string;
  fbaCodes: string[];
}
interface Ticket {
  id: number;
  code: string;
  store: string;
  adviceDate: string;
  planDate?: string | null;
  channel: string;
  ledgerStatus: string;
  progress: string;
  quantity: number;
  weightKg: number;
  version: number;
  fingerprint: string;
  canLink: boolean;
  canDownload: boolean;
  manualLinked: boolean;
  sourceLinked: boolean;
  fileName: string | null;
  approval: Approval | null;
  candidates: Approval[];
  lines: {
    asin: string;
    msku: string;
    sku: string;
    name: string;
    quantity: number;
  }[];
  events: {
    before: string | null;
    after: string | null;
    reason: string;
    actor: string;
    at: string;
  }[];
}
const data = ref<{
  taskProgress?: {
    store: string;
    productName: string;
    sellerSku: string;
    snapshotDate: string | null;
    transit: number | null;
    approvals: {
      serial: string;
      started_at: string;
      qty: number;
      label: string;
      eta: string | null;
      current_node: string | null;
      current_handler: string | null;
      fba_codes: string[] | null;
    }[];
    suspectedSerials: string[];
  } | null;
  items: Ticket[];
  latestImports: Record<string, string>;
  bindingReady: boolean;
}>();
const composing = ref(false);
const busy = ref(false);
const startDate = ref("");
const store = ref("");
const error = ref("");
const success = ref("");
const editing = ref<Ticket | null>(null);
const dispatching = ref<Ticket | null>(null);
const instance = ref("");
const reason = ref("");
const checked = ref(false);
const base = "/api/puhuo-supply/shipments";
function approvalLabel(status: string) {
  return (
    (
      {
        PENDING: "审批中",
        APPROVED: "审批通过",
        REJECTED: "已驳回",
        CANCELED: "已取消"
      } as Record<string, string>
    )[status] || "状态待核实"
  );
}
async function run(fn: () => Promise<void>, readOnly = false) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  success.value = "";
  try {
    await fn();
  } catch (e: any) {
    error.value =
      typeof e?.response?.data?.detail === "string"
        ? shippingError(e.response.data.detail)
        : readOnly
          ? trackingReadError(e, "发货计划")
          : "请求未完成，请刷新核对结果后重试。";
  } finally {
    busy.value = false;
  }
}
async function read() {
  data.value = await http.request("get", base, {
    params: {
      task_id: props.taskId,
      start_date: startDate.value || undefined,
      store: store.value || undefined
    }
  });
}
function refresh() {
  editing.value = null;
  void run(read, true);
}
function edit(ticket: Ticket) {
  editing.value = ticket;
  instance.value = ticket.approval?.instanceCode || "";
  reason.value = "";
  checked.value = false;
}
function save() {
  const ticket = editing.value;
  if (!ticket || !checked.value || !reason.value.trim()) return;
  void run(async () => {
    await http.request("patch", `${base}/${ticket.id}/approval`, {
      data: {
        version: ticket.version,
        fingerprint: ticket.fingerprint,
        instance_code: instance.value || null,
        reason: reason.value,
        confirmed: checked.value
      }
    });
    editing.value = null;
    await read();
    success.value = instance.value
      ? "审批关联已保存，不会新建或重新提交审批。"
      : "已保存为不关联审批，不会撤销飞书审批或取消发货计划。";
  });
}
function download(ticket: Ticket) {
  void run(async () => {
    const blob = await http.request<Blob>("get", `${base}/${ticket.id}/file`, {
      responseType: "blob"
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = ticket.fileName || "发货计划.xlsx";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
}
function cancelTicket(ticket: Ticket) {
  void run(async () => {
    await http.request("post", `${base}/compose/${ticket.id}/cancel`);
    await read();
    success.value = "未提交审批的计划已取消，数量已释放。";
  });
}
onMounted(refresh);
</script>

<template>
  <el-drawer
    :model-value="true"
    :title="taskId ? '该商品的发货计划与审批进度' : '发货计划与审批进度'"
    class="studio-drawer"
    size="min(960px, calc(100vw - 24px))"
    :before-close="
      done => {
        if (!busy) done();
      }
    "
    @closed="emit('close')"
  >
    <div class="shipping-panel">
      <p>
        {{
          taskId
            ? "这里查看该商品的已有发货记录，以及在门户创建的发货计划。新建计划请从页头“发货计划”或备货批次进入。"
            : "这里可以创建发货计划、下载Excel、提交审批和查看审批进度。"
        }}
        生成计划或下载文件，都不代表货物已经发出。
      </p>
      <p v-if="taskId">
        查询范围从任务首次进入跟踪的当天开始，只显示包含该店铺该商品的计划。展开可查看整份计划的商品和审批进度。
      </p>
      <el-alert
        v-if="error"
        :title="error"
        type="error"
        :closable="false"
        show-icon
      />
      <el-alert
        v-if="success"
        :title="success"
        type="success"
        :closable="false"
        show-icon
      />
      <el-button
        v-if="!taskId"
        class="studio-primary"
        :disabled="busy || !data"
        @click="composing = true"
        >新建发货计划</el-button
      >
      <el-button class="studio-ghost" :loading="busy" @click="refresh"
        >刷新发货计划</el-button
      >
      <el-form
        v-if="!taskId"
        label-position="top"
        :disabled="busy"
        class="filters"
      >
        <el-form-item label="计划创建日期从（默认最近90天）"
          ><el-date-picker
            v-model="startDate"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="选择起始日期"
        /></el-form-item>
        <el-form-item label="店铺（不填则查全部授权店铺）"
          ><el-input v-model="store" placeholder="例如 DEMO-06BF-AU" clearable
        /></el-form-item>
        <el-button class="studio-ghost" @click="refresh">查询</el-button>
      </el-form>
      <p v-if="busy" role="status">正在读取或保存，请稍候…</p>
      <div v-if="data" :inert="busy">
        <section v-if="data.taskProgress" aria-label="商品发货记录">
          <h3>
            {{ data.taskProgress.store }} · {{ data.taskProgress.productName }}
          </h3>
          <p>
            {{ data.taskProgress.sellerSku }} · 任务数据日期
            {{ data.taskProgress.snapshotDate || "未记录" }}
          </p>
          <h4>已有发货记录</h4>
          <p>
            按本任务的店铺和MSKU匹配，包含从其他入口创建的审批；不会自动关联到门户计划。
          </p>
          <div
            v-if="data.taskProgress.approvals.length"
            class="lines"
            tabindex="0"
            role="region"
            aria-label="已有发货记录，可左右滚动查看"
          >
            <table class="progress-table">
              <thead>
                <tr>
                  <th>审批号 / 发起时间</th>
                  <th>该商品数量</th>
                  <th>进度 / 预计到货</th>
                  <th>当前节点 / 处理人</th>
                  <th>FBA货件号</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="a in data.taskProgress.approvals" :key="a.serial">
                  <td>
                    {{ a.serial }}<br />{{
                      a.started_at?.replace("T", " ").slice(0, 16) || "未记录"
                    }}
                  </td>
                  <td>{{ a.qty ?? "未提供" }}</td>
                  <td>
                    {{ a.label || "进度未提供" }}<br /><span v-if="a.eta"
                      >预计 {{ a.eta }}</span
                    >
                  </td>
                  <td>
                    {{
                      [a.current_node, a.current_handler]
                        .filter(Boolean)
                        .join(" · ") || "未提供"
                    }}
                  </td>
                  <td>{{ (a.fba_codes || []).join("、") || "未匹配" }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else>
            尚未匹配到本任务建立后、同店铺同MSKU的发货审批，不代表一定没有提交。
          </p>
          <p v-if="data.taskProgress.transit != null">
            建议数据记录的FBA在途：{{ data.taskProgress.transit }}
            件。审批数量与当前在途库存是不同口径，不作相加。
          </p>
          <p v-if="data.taskProgress.suspectedSerials.length">
            另有缺少MSKU、尚未计入进度的审批：{{
              data.taskProgress.suspectedSerials.join("、")
            }}。
          </p>
          <h4>门户发货计划</h4>
        </section>
        <p v-if="!data.bindingReady">
          当前可以查看计划，保存审批关联还需管理员完成系统升级。
        </p>
        <p v-if="!data.items.length && !error">
          {{
            taskId
              ? "当前没有包含该商品的门户发货计划。已有发货情况请看上方“已有发货记录”。"
              : "当前范围还没有发货计划。点击“新建发货计划”选择已确认的发货任务。"
          }}
        </p>
        <details v-for="ticket in data.items" :key="ticket.id" class="ticket">
          <summary>
            <strong
              >{{ ticket.store }} · {{ shippingChannel(ticket.channel) }} ·
              创建日期 {{ ticket.adviceDate }}</strong
            >
            <span
              >{{ ticket.quantity }}件 · 合并发货参考重量
              {{ ticket.weightKg }}kg</span
            >
            <span
              >计划状态：{{ planStatus(ticket.ledgerStatus) }}　审批进度：<b>{{
                approvalProgress(ticket.progress)
              }}</b></span
            >
          </summary>
          <p>计划编号：{{ ticket.code }}</p>
          <el-popconfirm
            v-if="
              ticket.canLink &&
              ticket.ledgerStatus === '已导出' &&
              !ticket.sourceLinked
            "
            title="取消这份未提交审批的计划？取消后可重新安排这些数量。"
            @confirm="cancelTicket(ticket)"
          >
            <template #reference
              ><el-button class="studio-ghost"
                >取消未提交审批的计划</el-button
              ></template
            >
          </el-popconfirm>
          <div class="lines">
            <table>
              <thead>
                <tr>
                  <th>商品 / ASIN</th>
                  <th>MSKU / 本地SKU</th>
                  <th>数量</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(line, i) in ticket.lines" :key="i">
                  <td>{{ line.name }}<br />{{ line.asin }}</td>
                  <td>{{ line.msku }}<br />{{ line.sku }}</td>
                  <td>{{ line.quantity }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-if="ticket.approval">
            已关联审批：{{ ticket.approval.serial }} ·
            {{ approvalLabel(ticket.approval.status) }}<br />当前处理：{{
              ticket.approval.handler || "未提供"
            }}
            / {{ ticket.approval.node || "未提供" }}<br />FBA货件号：{{
              ticket.approval.fbaCodes.join("、") || "尚未匹配"
            }}
          </p>
          <p v-else>
            {{
              ticket.sourceLinked || ticket.manualLinked
                ? "本计划已有审批关联记录，但尚未核对一致，请查看上方审批进度。"
                : "本计划尚未关联审批。"
            }}
            <template v-if="ticket.canLink && !ticket.sourceLinked">
              如果已在其他入口提交，请先点“关联已有审批”核对，避免重复提交。
            </template>
            <template v-else>
              如果已提交审批，请联系计划负责人核对关联情况，避免重复提交。
            </template>
          </p>
          <el-button
            v-if="ticket.canDownload"
            class="studio-ghost"
            @click="download(ticket)"
            >下载发货计划 Excel</el-button
          >
          <p v-else>
            附件不可用，请联系管理员核对门户留档。文件名：{{
              ticket.fileName || "未记录"
            }}
          </p>
          <el-button
            v-if="ticket.canLink && !ticket.sourceLinked"
            class="studio-ghost"
            @click="edit(ticket)"
            >关联已有审批</el-button
          >
          <el-button
            v-if="ticket.canLink"
            class="studio-ghost"
            @click="dispatching = ticket"
            >提交审批或查结果</el-button
          >
          <div v-if="editing?.id === ticket.id" class="link-form">
            <p>
              候选审批的店铺、渠道、整份计划的MSKU及数量均相同，但仍需确认是这份计划；不一致的审批不能关联。
            </p>
            <el-form label-position="top">
              <el-form-item label="选择已有审批（不创建新审批）">
                <el-select
                  v-model="instance"
                  placeholder="选择核对过的审批"
                  @change="checked = false"
                >
                  <el-option
                    :label="
                      ticket.manualLinked
                        ? '解除门户中保存的审批关联'
                        : '暂不关联审批'
                    "
                    value=""
                  />
                  <el-option
                    v-for="a in ticket.candidates"
                    :key="a.instanceCode"
                    :label="`${a.serial} · ${a.startedAt} · ${approvalLabel(a.status)}`"
                    :value="a.instanceCode"
                  />
                </el-select>
              </el-form-item>
              <p>
                这里只保存或解除门户中的关联记录，不会创建、撤销飞书审批，也不会取消发货计划。
              </p>
              <p v-if="!ticket.candidates.length">
                没有商品和数量一致的候选审批。请先核对实际审批内容和同步情况。
              </p>
              <el-form-item label="核对说明（必填）"
                ><el-input
                  v-model="reason"
                  type="textarea"
                  maxlength="500"
                  show-word-limit
              /></el-form-item>
              <el-checkbox v-model="checked"
                >我已核对整份计划的商品、数量及实际审批，确认此关联结果</el-checkbox
              >
            </el-form>
            <el-button
              class="studio-primary"
              :disabled="!checked || !reason.trim()"
              @click="save"
              >保存审批关联</el-button
            >
            <el-button class="studio-ghost" @click="editing = null"
              >取消</el-button
            >
          </div>
          <details v-if="ticket.events.length">
            <summary>关联修改记录</summary>
            <p v-for="(event, i) in ticket.events" :key="i">
              {{ event.at }} · {{ event.actor }}<br />{{
                event.before || "未关联"
              }}
              → {{ event.after || "未关联" }}<br />{{ event.reason }}
            </p>
          </details>
        </details>
      </div>
    </div>
    <DispatchDialog
      v-if="dispatching"
      :ticket-id="dispatching.id"
      :code="dispatching.code"
      :plan-date="dispatching.planDate"
      @close="dispatching = null"
      @updated="refresh"
    />
  </el-drawer>
  <ComposeDialog
    v-if="composing"
    @close="composing = false"
    @created="refresh"
  />
</template>

<style scoped>
.shipping-panel {
  font-size: var(--text-reading);
  line-height: 1.65;
  color: var(--ink-body);
  overflow-wrap: anywhere;
}

.shipping-panel p {
  margin: 12px 0;
}

.shipping-panel summary {
  padding: 12px 0;
  cursor: pointer;
}

.ticket {
  margin-top: 16px;
  border-top: 1px solid var(--line);
}

.ticket summary span {
  display: block;
}

.ticket strong,
.ticket b {
  color: var(--ink-strong);
}

.lines {
  overflow-x: auto;
}

.progress-table {
  min-width: 640px;
}

table {
  width: 100%;
  border-collapse: collapse;
}

td,
th {
  padding: 12px 8px;
  text-align: left;
  border-bottom: 1px solid var(--line);
}

td:last-child,
th:last-child {
  text-align: right;
}

.link-form {
  padding: 16px;
  margin: 16px 0;
  background: var(--surface-sunken);
}

.link-form :deep(.el-checkbox) {
  height: auto;
  margin-bottom: 16px;
  white-space: normal;
}

.link-form :deep(.el-checkbox__label) {
  white-space: normal;
}

.filters {
  margin-top: 16px;
}

.filters :deep(.el-date-editor) {
  max-width: 100%;
}
</style>
