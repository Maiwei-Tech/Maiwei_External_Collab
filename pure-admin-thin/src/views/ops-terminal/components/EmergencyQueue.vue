<script setup lang="ts">
import { ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { http } from "@/utils/http";
import { ElMessage } from "element-plus";
import type { OpsProductRow } from "@/api/ops-terminal";

const props = defineProps<{ selected?: OpsProductRow | null }>();
const route = useRoute(),
  router = useRouter();
const focusedId = ref<string | undefined>();
const queueElement = ref<HTMLDetailsElement | null>(null);
interface Incident {
  id: number;
  shop: string;
  operator: string;
  asin: string;
  seller_sku: string;
  priority: string;
  kind: string;
  fact: string;
  impact: string;
  evidence: string;
  status: string;
  due_at: string;
  response_due_at: string;
  acknowledged_at: string | null;
  overdue: boolean;
  response_overdue: boolean;
  events: { action: string; actor: number; at: string; note: string }[];
}
const kinds = {
  listing_blocked: "销售阻断",
  supply_gap: "补货衔接缺口",
  ad_spend: "广告异常支出",
  price_error: "异常价格",
  other: "其他已确认异常"
};
const states = {
  open: "待响应",
  in_progress: "处理中",
  escalated: "待协同",
  resolved: "已解决"
};
const actions = {
  acknowledge: "接手处理",
  progress: "记录进展",
  escalate: "升级协同",
  resolve: "解决闭环",
  created: "登记异常",
  notification: "通知记录"
};
const rows = ref<Incident[]>([]),
  total = ref<number | null>(null),
  page = ref(1),
  resolved = ref(false);
const busy = ref(false),
  saving = ref(false),
  error = ref("");
const createVisible = ref(false),
  actionVisible = ref(false),
  outcome = ref("");
const action = ref<keyof typeof actions>("progress"),
  current = ref<Incident | null>(null);
const form = ref({
  sid: "",
  asin: "",
  seller_sku: "",
  kind: "listing_blocked",
  priority: "P1",
  fact: "",
  impact: "",
  evidence: "",
  due_at: ""
});
let sequence = 0;
const unwrap = <T,>(value: any): T => value.data ?? value;
const failure = (e: any) => e?.response?.data?.detail || "操作失败，请稍后重试";
const stamp = (s: string) => s?.replace("T", " ") || "—";
async function load() {
  const seq = ++sequence;
  busy.value = true;
  error.value = "";
  try {
    const result = unwrap<{ items: Incident[]; total: number }>(
      await http.request("get", "/api/restock-board/incidents", {
        params: {
          page: page.value,
          resolved: resolved.value,
          incident_id: focusedId.value
        }
      })
    );
    if (seq === sequence) {
      rows.value = result.items;
      total.value = result.total;
    }
  } catch (e) {
    if (seq === sequence) error.value = failure(e);
  } finally {
    if (seq === sequence) busy.value = false;
  }
}
function report() {
  if (!props.selected) return;
  form.value = {
    sid: props.selected.sid,
    asin: props.selected.asin,
    seller_sku: props.selected.sku,
    kind: "listing_blocked",
    priority: "P1",
    fact: "",
    impact: "",
    evidence: "",
    due_at: ""
  };
  createVisible.value = true;
}
async function save() {
  saving.value = true;
  try {
    const result = unwrap<{
      created: boolean;
      notification?: {
        feishu_ok: boolean;
        error?: string;
        audit_error?: string;
      };
    }>(
      await http.request(
        "post",
        "/api/restock-board/incidents",
        { data: form.value },
        { timeout: 60000 }
      )
    );
    if (
      result.notification &&
      (!result.notification.feishu_ok || result.notification.audit_error)
    ) {
      ElMessage.warning(
        `已登记，站内通知已生成；${result.notification.error || result.notification.audit_error}`
      );
    } else
      ElMessage.success(
        result.created
          ? result.notification
            ? "已登记，站内和飞书通知已发送"
            : "已登记紧急事项，未返回通知结果"
          : "已有同类未解决事项，不重复通知，请在原记录补充进展"
      );
    createVisible.value = false;
    resolved.value = false;
    page.value = 1;
    await load();
  } catch (e) {
    ElMessage.error(
      typeof failure(e) === "string"
        ? failure(e)
        : "请检查必填内容及最晚行动时间"
    );
  } finally {
    saving.value = false;
  }
}
function openAction(row: Incident, kind: keyof typeof actions) {
  current.value = row;
  action.value = kind;
  outcome.value = "";
  actionVisible.value = true;
}
async function submitAction() {
  if (!current.value) return;
  saving.value = true;
  try {
    await http.request(
      "post",
      `/api/restock-board/incidents/${current.value.id}/actions`,
      { data: { action: action.value, note: outcome.value } }
    );
    actionVisible.value = false;
    await load();
    ElMessage.success("处理记录已保存");
  } catch (e) {
    ElMessage.error(
      typeof failure(e) === "string" ? failure(e) : "请填写至少10字的处理说明"
    );
  } finally {
    saving.value = false;
  }
}
watch(
  () => route.query.incident,
  value => {
    focusedId.value =
      typeof value === "string" && /^[1-9]\d*$/.test(value) ? value : undefined;
    page.value = 1;
    if (queueElement.value?.open) void load();
  },
  { immediate: true }
);
function showAll() {
  const { incident, ...query } = route.query;
  void router.replace({ query });
}
</script>

<template>
  <details
    ref="queueElement"
    class="emergency-queue"
    :open="!!focusedId"
    @toggle="
      event => {
        if ((event.target as HTMLDetailsElement).open) load();
      }
    "
  >
    <summary>
      <el-tag type="danger">紧急处理</el-tag> · 不占周名额
      <span v-if="total !== null"
        >{{ total }} 条{{ resolved ? "已解决" : "待处理" }}</span
      >
    </summary>
    <header>
      <p>当前权限范围 · 独立于周重点与列表筛选</p>
      <div>
        <el-button v-if="focusedId" class="studio-ghost" @click="showAll"
          >查看全部紧急事项</el-button
        >
        <el-switch
          v-model="resolved"
          active-text="已解决"
          inactive-text="待处理"
          @change="
            page = 1;
            load();
          "
        />
        <el-button class="studio-ghost" :loading="busy" @click="load"
          >刷新</el-button
        >
        <el-button
          class="studio-primary"
          :disabled="!selected?.sid || !selected?.sku"
          @click="report"
          >登记当前选中商品异常</el-button
        >
      </div>
    </header>
    <p v-if="!selected">先在下方经营列表选中商品，再登记异常。</p>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <div v-loading="busy" class="incident-table">
      <table v-if="rows.length">
        <thead>
          <tr>
            <th>风险 / 状态</th>
            <th>商品 / 责任运营</th>
            <th>异常与影响</th>
            <th>处理时限（北京时间）</th>
            <th>处理</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in rows" :key="item.id">
            <td>
              <el-tag :type="item.status === 'resolved' ? 'info' : 'danger'"
                >{{ item.priority }} ·
                {{ states[item.status as keyof typeof states] }}</el-tag
              >
              <p>{{ kinds[item.kind as keyof typeof kinds] }}</p>
              <el-tag v-if="item.response_overdue" type="danger"
                >响应超时</el-tag
              ><el-tag v-if="item.overdue" type="danger">处置超时</el-tag>
            </td>
            <td>
              {{ item.shop }} · {{ item.operator }}
              <p>{{ item.asin }}<br />{{ item.seller_sku }}</p>
            </td>
            <td>
              {{ item.fact }}
              <p>影响：{{ item.impact }}</p>
              <details>
                <summary>依据与进展</summary>
                <p>{{ item.evidence }}</p>
                <p v-for="(entry, i) in item.events" :key="i">
                  {{ stamp(entry.at) }} ·
                  {{
                    actions[entry.action as keyof typeof actions] ||
                    entry.action
                  }}
                  · 账号 #{{ entry.actor }}<br />{{ entry.note }}
                </p>
              </details>
            </td>
            <td>
              响应：{{ stamp(item.response_due_at) }}
              <p>最晚行动：{{ stamp(item.due_at) }}</p>
            </td>
            <td>
              <template v-if="item.status !== 'resolved'"
                ><el-button
                  v-if="!item.acknowledged_at"
                  link
                  type="primary"
                  @click="openAction(item, 'acknowledge')"
                  >接手处理</el-button
                ><el-button
                  link
                  type="primary"
                  @click="openAction(item, 'progress')"
                  >记录进展</el-button
                ><el-button
                  link
                  type="warning"
                  @click="openAction(item, 'escalate')"
                  >升级协同</el-button
                ><el-button
                  link
                  type="primary"
                  @click="openAction(item, 'resolve')"
                  >解决闭环</el-button
                ></template
              >
            </td>
          </tr>
        </tbody>
      </table>
      <p v-else-if="!busy && !error">
        当前范围暂无{{ resolved ? "已解决" : "待处理" }}紧急事项。
      </p>
    </div>
    <el-pagination
      v-if="(total || 0) > 20"
      v-model:current-page="page"
      :page-size="20"
      :total="total || 0"
      layout="total, prev, pager, next"
      @current-change="load"
    />
    <details class="incident-rules">
      <summary>重点产品与紧急事项说明</summary>
      <p>
        每周新增重点推广5个、重点整改5个，跟踪14天。紧急事项不设新增数量上限，不占周重点名额；每页20条只是展示分页。
      </p>
      <p>
        紧急必须说明异常事实、等待的影响、依据和最晚行动时间。P1：已发生销售阻断或持续损失，2小时内响应；P2：有明确时点的迫近风险，4小时内响应。最晚行动更早时优先按该时间响应。低销量、高ACOS或库存风险提示本身不等于确认紧急。
      </p>
      <p>
        升级协同需写明阻塞及需要谁协助，授权主管可在队列查看；不会自动发送消息。解决需填写结果和核验依据，不随14天到期自动关闭。
      </p>
    </details>
    <el-dialog
      v-model="createVisible"
      title="登记已确认的紧急事项"
      width="min(640px, 94vw)"
      append-to-body
      :close-on-click-modal="false"
    >
      <p>{{ form.asin }} · {{ form.seller_sku }}</p>
      <p>
        首次登记后通知责任运营：右上角铃铛消息及“演示人员049的智能助手”飞书提醒。同类未解决事项不重复通知。
      </p>
      <el-form label-position="top">
        <el-form-item label="异常类型"
          ><el-select v-model="form.kind"
            ><el-option
              v-for="(label, value) in kinds"
              :key="value"
              :value="value"
              :label="label" /></el-select
        ></el-form-item>
        <el-form-item label="风险级别"
          ><el-select v-model="form.priority"
            ><el-option
              value="P1"
              label="P1 已发生阻断或持续损失 · 2小时响应" /><el-option
              value="P2"
              label="P2 明确迫近风险 · 4小时响应" /></el-select
        ></el-form-item>
        <el-form-item label="已确认的异常事实（至少10字）" required
          ><el-input v-model="form.fact" type="textarea" :maxlength="1000"
        /></el-form-item>
        <el-form-item label="继续等待的影响（至少10字）" required
          ><el-input v-model="form.impact" type="textarea" :maxlength="1000"
        /></el-form-item>
        <el-form-item label="核验依据、时间或来源链接（至少10字）" required
          ><el-input v-model="form.evidence" type="textarea" :maxlength="2000"
        /></el-form-item>
        <el-form-item label="最晚行动时间（北京时间）" required
          ><el-date-picker
            v-model="form.due_at"
            type="datetime"
            value-format="YYYY-MM-DDTHH:mm:ss"
        /></el-form-item>
      </el-form>
      <template #footer
        ><el-button class="studio-ghost" @click="createVisible = false"
          >取消</el-button
        ><el-button class="studio-primary" :loading="saving" @click="save"
          >确认登记</el-button
        ></template
      >
    </el-dialog>
    <el-dialog
      v-model="actionVisible"
      :title="actions[action]"
      width="min(560px, 94vw)"
      append-to-body
    >
      <p>
        {{
          action === "resolve"
            ? "填写解决结果及核验依据，至少10字。"
            : action === "escalate"
              ? "填写阻塞、需要谁协助及具体请求，至少10字。"
              : "填写本次处理进展与下一步，至少10字。"
        }}
      </p>
      <el-input v-model="outcome" type="textarea" :rows="4" :maxlength="2000" />
      <template #footer
        ><el-button
          class="studio-primary"
          :loading="saving"
          @click="submitAction"
          >保存记录</el-button
        ></template
      >
    </el-dialog>
  </details>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.emergency-queue {
  padding: 12px 16px;
  margin-block: 10px;
  font-size: var(--text-base);
  color: var(--ink-body);
  @include studio.card;
}
summary {
  cursor: pointer;
  color: var(--ink-strong);
}
summary span {
  margin-left: 12px;
  color: var(--ink-muted);
}
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}
header > div {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
p {
  margin-block: 8px;
  line-height: 1.7;
}
.incident-table {
  overflow-x: auto;
}
table {
  width: 100%;
  min-width: 900px;
  border-collapse: collapse;
}
th,
td {
  padding: 12px;
  text-align: left;
  vertical-align: top;
  border-bottom: 1px solid var(--line);
  overflow-wrap: anywhere;
}
th {
  background: var(--surface-sunken);
}
td:nth-child(3) {
  max-width: 360px;
}
.incident-rules {
  margin-top: 16px;
}
</style>
