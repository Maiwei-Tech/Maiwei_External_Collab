<script setup lang="ts">
import { onMounted, ref, watch } from "vue";
import { http } from "@/utils/http";
import { todayInShanghai } from "./decision";
import { shippingError } from "./copy";
const props = defineProps<{ batchId?: number; batchName?: string }>();
const emit = defineEmits<{ close: []; created: [] }>();
interface Candidate {
  taskId: number;
  version: number;
  store: string;
  sku: string;
  name: string;
  owner?: string;
  local: { air: number; kahang: number; sea: number };
  englishName: string;
  weightG: number | null;
  nameSource: string;
  weightSource: string;
  issue: string;
  materialsVersion: string;
  autoName?: string;
  autoWeight?: number | null;
  selected?: boolean;
  blockedReason?: string;
  availableQuantity?: number;
  arrangement?: { priority: string; note: string; version: number };
}
interface Result {
  fingerprint: string;
  tickets: {
    store: string;
    lane: string;
    quantity: number;
    weightKg: number;
    nameCount: number;
    lines: {
      sku: string;
      name: string;
      qty: number;
      sourceLane: string;
      arrangement?: { priority: string };
    }[];
  }[];
  waiting: {
    taskId: number;
    sku: string;
    channel: string;
    quantity: number;
    reason: string;
  }[];
}
const rows = ref<Candidate[]>([]);
const planDate = ref(todayInShanghai());
const checked = ref(false);
const busy = ref(false);
const error = ref("");
const result = ref<Result | null>(null);
const requestId = ref("");
const pendingCreate = ref<Record<string, any> | null>(null);
const base = "/api/puhuo-supply/shipments/compose";
const channelLabels: Record<string, string> = {
  air: "空派",
  kahang: "卡航",
  sea: "海派"
};
watch(
  [rows, planDate, checked],
  () => {
    result.value = null;
    requestId.value = "";
  },
  { deep: true }
);
async function run(action: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    await action();
  } catch (e: any) {
    error.value =
      typeof e?.response?.data?.detail === "string"
        ? shippingError(e.response.data.detail)
        : !e?.response && e instanceof Error
          ? e.message
          : "操作未完成，请刷新核对后重试";
  } finally {
    busy.value = false;
  }
}
function payload() {
  const selected = rows.value.filter(r => r.selected && !r.blockedReason);
  if (selected.length > 50)
    throw new Error("一次最多选择50个产品，请分次创建发货计划");
  const missing = selected.find(
    r => !r.englishName.trim() || !r.weightG || r.weightG <= 0
  );
  if (missing)
    throw new Error(`${missing.sku}的英文品名或单件重量缺失，请补齐后再预览`);
  return {
    batchId: props.batchId,
    items: selected.map(r => ({
      taskId: r.taskId,
      version: r.version,
      englishName: r.englishName,
      weightG: r.weightG,
      materialsVersion: r.materialsVersion
    })),
    planDate: planDate.value,
    materialsChecked: checked.value
  };
}
function preview() {
  void run(async () => {
    result.value = null;
    result.value = await http.request<Result>("post", `${base}/preview`, {
      data: payload()
    });
    requestId.value = crypto.randomUUID();
  });
}
function create() {
  if (!result.value) return;
  void run(async () => {
    const data = pendingCreate.value || {
      ...payload(),
      requestId: requestId.value,
      fingerprint: result.value!.fingerprint
    };
    try {
      await http.request("post", `${base}/create`, { data });
    } catch (e: any) {
      if (!e?.response || e.response.status >= 500) {
        pendingCreate.value = data;
        throw new Error(
          "尚未收到生成结果。请点“查询本次生成结果”，用同一次请求核对；不要重新选货或另建计划。"
        );
      }
      pendingCreate.value = null;
      throw e;
    }
    emit("created");
    emit("close");
  });
}
onMounted(async () => {
  let loaded: Candidate[] = [];
  await run(async () => {
    const data = await http.request<{ items: Candidate[] }>(
      "get",
      `${base}/candidates`,
      { params: { batch_id: props.batchId } }
    );
    loaded = data.items.map(r => ({
      ...r,
      autoName: r.englishName,
      autoWeight: r.weightG
    }));
  });
  rows.value = loaded;
});
</script>

<template>
  <el-dialog
    :model-value="true"
    :title="batchId ? `为本批创建发货计划 · ${batchName}` : '新建发货计划'"
    width="min(1100px, 94vw)"
    :close-on-click-modal="false"
    :close-on-press-escape="!busy"
    :show-close="!busy"
    @closed="emit('close')"
  >
    <p>
      已有的品名和重量会自动填入，可直接修改；空白项请补齐。系统按店铺、出货仓和渠道合并发货。本次未安排的数量可之后重新选择，不会自动生成下一份计划。
    </p>
    <p v-if="batchId">
      只列本批已确认本地发货量的产品，勾选可发货的产品（最多50个）。按“优先 →
      正常 →
      靠后”安排发货，同级再按系统急缓、库存天数及重量排序；仍须满足数量、重量和品名限制。
    </p>
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <el-form
      label-position="top"
      :disabled="busy || !!pendingCreate"
      :inert="busy || !!pendingCreate"
    >
      <el-form-item label="计划发货日期"
        ><el-date-picker
          v-model="planDate"
          value-format="YYYY-MM-DD"
          type="date"
      /></el-form-item>
      <el-table :data="rows" class="studio-table" max-height="360">
        <el-table-column label="选择" width="64"
          ><template #default="{ row }"
            ><el-checkbox
              v-model="row.selected"
              :disabled="busy || !!pendingCreate || !!row.blockedReason"
              :aria-label="`选择${row.sku}`" /></template
        ></el-table-column>
        <el-table-column label="店铺 / 商品" min-width="180"
          ><template #default="{ row }"
            >{{ row.store }} · {{ row.sku }}<br />{{ row.name }}
            <p v-if="row.owner" class="material-source">
              {{ row.owner }}
            </p>
            <p v-if="row.issue" class="material-warning">
              {{ row.issue }}
            </p></template
          ></el-table-column
        >
        <el-table-column
          :label="batchId ? '本批优先级与库存核对' : '可发库存核对'"
          min-width="180"
        >
          <template #default="{ row }">
            <strong v-if="row.arrangement">{{
              row.arrangement.priority
            }}</strong>
            <p v-if="row.arrangement?.note">{{ row.arrangement.note }}</p>
            <p
              :class="
                row.blockedReason ? 'material-warning' : 'material-source'
              "
            >
              {{
                row.blockedReason
                  ? shippingError(row.blockedReason)
                  : row.availableQuantity == null
                    ? "当前可安排数量尚未取得"
                    : `当前可发库存余额 ${row.availableQuantity} 件`
              }}
            </p>
          </template>
        </el-table-column>
        <el-table-column label="尚未生成计划的确认量（件）" min-width="140"
          ><template #default="{ row }"
            >空派 {{ row.local.air }} / 卡航 {{ row.local.kahang }} / 海派
            {{ row.local.sea }}</template
          ></el-table-column
        >
        <el-table-column label="英文报关品名（必填）" min-width="190"
          ><template #default="{ row }"
            ><el-input
              v-model="row.englishName"
              placeholder="缺少英文品名，请补填"
              :aria-label="`${row.sku}英文报关品名`"
            />
            <p class="material-source">
              {{
                row.englishName !== row.autoName
                  ? "已手动修改"
                  : row.nameSource || "未找到，请补填"
              }}
            </p>
            <el-button
              v-if="row.autoName && row.englishName !== row.autoName"
              text
              @click="row.englishName = row.autoName"
              >恢复自动值</el-button
            ></template
          ></el-table-column
        >
        <el-table-column label="合并发货用单件重量(g)（必填）" min-width="210"
          ><template #default="{ row }"
            ><el-input
              :model-value="row.weightG"
              type="number"
              inputmode="decimal"
              step="any"
              :disabled="busy || !!pendingCreate"
              :min="0.001"
              :max="1000000"
              :aria-label="`${row.sku}合并发货用单件重量`"
              @update:model-value="
                row.weightG = $event === '' ? null : Number($event)
              "
            />
            <p class="material-source">
              {{
                row.weightG !== row.autoWeight
                  ? "已手动修改"
                  : row.weightSource || "未找到，请补填"
              }}
            </p>
            <el-button
              v-if="row.autoWeight && row.weightG !== row.autoWeight"
              text
              @click="row.weightG = row.autoWeight"
              >恢复自动值</el-button
            ></template
          ></el-table-column
        >
      </el-table>
      <p v-if="!rows.length && !busy && !error">
        暂无可创建发货计划的产品。请先在{{
          batchId ? "本批" : "备货"
        }}任务中确认本地发货数量；暂缓、不补、已关闭或需要重新确认的任务不会列入。
      </p>
      <p>
        此重量用于判断能否合并发货，不代表最终称重或运费结算重量：优先取备货建议计费重，缺失时取海关实重，统一以克显示。请勿填写整份计划的重量。修改仅用于本次发货计划，不改原资料。
      </p>
      <el-checkbox v-model="checked" :disabled="busy || !!pendingCreate"
        >已核实所选商品的英文报关品名与合并发货用单件重量</el-checkbox
      >
    </el-form>
    <div v-if="result" class="compose-result">
      <h3>可生成 {{ result.tickets.length }} 份发货计划</h3>
      <details v-for="(ticket, index) in result.tickets" :key="index" open>
        <summary>
          {{ ticket.store }} ·
          {{
            { AIR: "空派", TRUCK: "卡航", SEA: "海派" }[ticket.lane] ||
            ticket.lane
          }}
          · {{ ticket.quantity }}件 · 合并发货参考重量 {{ ticket.weightKg }}kg ·
          {{ ticket.nameCount }}个英文品名
        </summary>
        <p v-for="(line, i) in ticket.lines" :key="i">
          <strong v-if="line.arrangement"
            >[{{ line.arrangement.priority }}]
          </strong>
          {{ line.sku }} · {{ line.name }}：{{ line.qty }}件（运营确认渠道：{{
            channelLabels[line.sourceLane] || line.sourceLane
          }}）
        </p>
      </details>
      <p v-if="result.tickets.length">
        上方各计划标题中的运输方式，是本次合并后的安排。商品行中的“运营确认渠道”是合并前保存的选择，两者可能不同，请核对后再生成。
      </p>
      <h3 v-if="result.waiting.length">本次预览暂未安排的数量</h3>
      <p v-for="(item, i) in result.waiting" :key="i">
        {{ item.sku }} · {{ channelLabels[item.channel] || item.channel }}
        {{ item.quantity }}件：{{ shippingError(item.reason) }}
      </p>
      <p>
        确认生成后，仅上方发货计划内的数量会被记为已安排，其他批次不能重复安排；系统同时保存
        Excel。生成计划不会提交审批；取消尚未提交审批的计划后，这些数量才能重新安排。
      </p>
    </div>
    <template #footer>
      <el-button class="studio-ghost" :disabled="busy" @click="emit('close')"
        >关闭</el-button
      >
      <el-button
        class="studio-ghost"
        :disabled="
          busy || !!pendingCreate || !checked || !rows.some(r => r.selected)
        "
        @click="preview"
        >预览发货计划</el-button
      >
      <el-button
        class="studio-primary"
        :disabled="busy || !result?.tickets.length"
        :loading="busy"
        @click="create"
        >{{
          pendingCreate ? "查询本次生成结果" : "确认生成发货计划和 Excel"
        }}</el-button
      >
    </template>
  </el-dialog>
</template>

<style scoped>
.material-source,
.material-warning {
  font-size: var(--text-reading);
  white-space: normal;
  color: var(--ink-muted);
}
.material-warning {
  color: var(--warning-ink);
}
.compose-result {
  margin-top: 16px;
  color: var(--ink-body);
  font-size: var(--text-reading);
}
.compose-result details {
  border-bottom: 1px solid var(--line);
  padding-block: 12px;
}
</style>
