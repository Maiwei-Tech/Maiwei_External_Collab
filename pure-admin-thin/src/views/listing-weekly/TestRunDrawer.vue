<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  createWeeklyTestRun,
  getWeeklyTestOptions,
  getWeeklyTestRun,
  retryWeeklyTestRun,
  sendWeeklyTestRun,
  type WeeklyTestRun,
  type PreviewCard
} from "@/api/listing-weekly";
import { messageOf } from "./format";
const visible = defineModel<boolean>({ required: true });
const props = defineProps<{ initialShop?: string }>();
const shops = ref<string[]>([]);
const recipients = ref<{ name: string; user_id: string }[]>([]);
const history = ref<WeeklyTestRun[]>([]);
const shop = ref("");
const recipient = ref("");
const recipientSearch = ref("");
const run = ref<WeeklyTestRun>();
const busy = ref(false);
const loading = ref(true);
const error = ref("");
const historyId = ref<number>();
let active = true;
let sequence = 0;
let timer: ReturnType<typeof setTimeout>;
const groupedShops = computed(() =>
  Object.entries(
    shops.value.reduce(
      (groups, name) => {
        const market = name.split("-").at(-1) || "未标站点";
        (groups[market] ||= []).push(name);
        return groups;
      },
      {} as Record<string, string[]>
    )
  )
);
const matches = computed(() =>
  recipients.value
    .filter(r =>
      `${r.name} ${r.user_id}`
        .toLowerCase()
        .includes(recipientSearch.value.toLowerCase())
    )
    .slice(0, 20)
);
const running = computed(
  () => !!run.value && ["collect", "traffic", "send"].includes(run.value.stage)
);
const previewRows = (card: PreviewCard) =>
  card.body?.elements.find(e => e.tag === "table")?.rows || [];
const previewText = (card: PreviewCard) =>
  (card.body?.elements || card.elements || [])
    .filter(e => e.content)
    .map(e => e.content)
    .join("\n\n");
// 以纯文本呈现完整预览，不把卡片Markdown或外部URL作为HTML执行。
const plain = (text: string) =>
  text.replace(/\[([^\]]+)\]\(([^)]+)\)/g, "$1（$2）").replace(/\*\*/g, "");
async function loadOptions() {
  loading.value = true;
  try {
    const data = await getWeeklyTestOptions();
    if (!active) return;
    shops.value = data.shops;
    recipients.value = data.recipients;
    history.value = data.runs;
    if (data.shops.includes(props.initialShop || ""))
      shop.value = props.initialShop!;
    error.value = "";
  } catch (e) {
    if (active) error.value = messageOf(e);
  } finally {
    if (active) loading.value = false;
  }
}
async function loadRun(id: number, foreground = false) {
  const seq = ++sequence;
  if (foreground) {
    run.value = undefined;
    loading.value = true;
  }
  try {
    const data = await getWeeklyTestRun(id);
    if (active && seq === sequence) {
      run.value = data;
      error.value = "";
    }
  } catch (e) {
    if (active && seq === sequence) error.value = messageOf(e);
  } finally {
    if (seq === sequence) loading.value = false;
  }
}
async function refresh() {
  await loadOptions();
  if (historyId.value) await loadRun(historyId.value, true);
}
async function create() {
  if (!shop.value || !recipient.value) {
    ElMessage.warning("请选择店铺和测试收件人");
    return;
  }
  busy.value = true;
  ++sequence;
  try {
    const data = await createWeeklyTestRun({
      shop: shop.value,
      recipient_user_id: recipient.value
    });
    if (!active) return;
    run.value = data;
    historyId.value = data.run_id;
    error.value = "";
    if (!history.value.some(r => r.run_id === data.run_id))
      history.value.unshift(data);
    ElMessage.success("已提交生产任务，取数完成后将在此显示预览");
  } catch (e) {
    error.value = `${messageOf(e)}；如请求结果未知，请先刷新试跑记录核对。`;
  } finally {
    busy.value = false;
  }
}
async function send() {
  if (!run.value || run.value.stage !== "ready") return;
  const target = run.value;
  try {
    await ElMessageBox.confirm(
      `将由雅典娜向「${target.recipient.name}」发送 ${target.shop} 的试跑卡片。请先核对下方完整预览及日期。`,
      "确认发送试跑",
      {
        confirmButtonText: "确认发送",
        cancelButtonText: "取消",
        type: "warning"
      }
    );
  } catch {
    return;
  }
  busy.value = true;
  ++sequence;
  try {
    run.value = await sendWeeklyTestRun(target.run_id);
    error.value = "";
  } catch (e) {
    error.value = `${messageOf(e)}；请刷新记录核对发送状态，不要重复提交。`;
  } finally {
    busy.value = false;
  }
}
async function retry() {
  if (!run.value) return;
  busy.value = true;
  ++sequence;
  try {
    run.value = await retryWeeklyTestRun(run.value.run_id);
    error.value = "";
  } catch (e) {
    error.value = messageOf(e);
  } finally {
    busy.value = false;
  }
}
function poll() {
  timer = setTimeout(async () => {
    if (!active) return;
    if (!document.hidden && !busy.value && run.value && running.value)
      await loadRun(run.value.run_id);
    poll();
  }, 5000);
}
onMounted(() => {
  loadOptions();
  poll();
});
onBeforeUnmount(() => {
  active = false;
  ++sequence;
  clearTimeout(timer);
});
</script>
<template>
  <el-drawer
    v-model="visible"
    title="单店试跑"
    class="studio-drawer weekly-test-drawer"
    size="min(1000px, calc(100vw - 24px))"
    append-to-body
    :close-on-click-modal="!busy"
    :close-on-press-escape="!busy"
    :show-close="!busy"
  >
    <NoticeBar
      tone="info"
      title="先生成预览，再确认发送"
      description="使用生产任务读取上一完整自然周；测试收件人只对本次试跑生效，不修改店铺正式运营。"
    />
    <NoticeBar v-if="error" tone="danger" :title="error" />
    <el-form label-position="top" class="test-form" :disabled="busy || loading">
      <el-form-item label="测试店铺">
        <el-select
          v-model="shop"
          filterable
          placeholder="选择启用店铺"
          aria-label="测试店铺"
        >
          <el-option-group
            v-for="[market, names] in groupedShops"
            :key="market"
            :label="`${market}（${names.length}）`"
          >
            <el-option
              v-for="name in names"
              :key="name"
              :value="name"
              :label="name"
            />
          </el-option-group>
        </el-select>
      </el-form-item>
      <el-form-item label="测试收件人">
        <el-select
          v-model="recipient"
          filterable
          remote
          :remote-method="value => (recipientSearch = value)"
          placeholder="输入姓名搜索飞书账号"
          aria-label="测试收件人"
        >
          <el-option
            v-for="person in matches"
            :key="person.user_id"
            :value="person.user_id"
            :label="`${person.name} · ${person.user_id}`"
          />
          <template #footer
            ><span class="help-text"
              >每次最多显示20个匹配账号，请输入姓名筛选。</span
            ></template
          >
        </el-select>
      </el-form-item>
      <el-button
        class="studio-primary"
        :loading="busy"
        :disabled="loading || !shop || !recipient"
        @click="create"
        >生成试跑预览</el-button
      >
    </el-form>
    <div class="history-toolbar">
      <el-select
        v-model="historyId"
        placeholder="查看最近20次试跑"
        aria-label="试跑历史"
        :disabled="busy || loading"
        @change="id => loadRun(id, true)"
      >
        <el-option
          v-for="item in history"
          :key="item.run_id"
          :value="item.run_id"
          :label="`#${item.run_id} · ${item.shop} · ${item.week_start} · ${item.recipient.name}`"
        />
      </el-select>
      <el-button
        class="studio-ghost"
        :disabled="busy"
        :loading="loading"
        @click="refresh"
        >刷新记录</el-button
      >
    </div>
    <div
      v-loading="loading"
      class="test-result"
      :inert="loading || busy || !!error"
    >
      <template v-if="run">
        <h3>{{ run.shop }} · 试跑 #{{ run.run_id }}</h3>
        <p>
          监测周从 {{ run.week_start }} 开始 · 测试收件人：{{
            run.recipient.name
          }}
        </p>
        <NoticeBar
          :tone="run.status === 'failed' ? 'danger' : 'info'"
          :title="run.message"
        />
        <div
          v-for="(card, index) in run.cards || []"
          :key="index"
          class="card-preview"
        >
          <h3>{{ card.header.title.content }}</h3>
          <p class="preview-copy">{{ plain(previewText(card)) }}</p>
          <el-table
            v-if="previewRows(card).length"
            :data="previewRows(card)"
            class="studio-table"
          >
            <el-table-column label="店铺 / ASIN" min-width="170"
              ><template #default="{ row }"
                ><div class="preview-copy">
                  {{ plain(row.product) }}
                </div></template
              ></el-table-column
            >
            <el-table-column prop="metrics" label="异常及指标" min-width="220"
              ><template #default="{ row }"
                ><div class="preview-copy">{{ row.metrics }}</div></template
              ></el-table-column
            >
            <el-table-column prop="action" label="核查建议" min-width="320"
              ><template #default="{ row }"
                ><div class="preview-copy">{{ row.action }}</div></template
              ></el-table-column
            >
          </el-table>
        </div>
        <p
          v-for="(record, index) in run.deliveries || []"
          :key="index"
          class="preview-copy"
        >
          消息编号：{{ record.message_id || "尚未取得" }} · {{ record.status }}
        </p>
      </template>
      <EmptyState
        v-else
        size="compact"
        title="选择店铺生成试跑预览"
        description="也可以从上方选择已有记录，查看取数进展和发送结果。"
      />
    </div>
    <template #footer>
      <el-button class="studio-ghost" :disabled="busy" @click="visible = false"
        >关闭</el-button
      >
      <el-button
        v-if="run?.stage === 'failed' && !run.deliveries?.length"
        class="studio-ghost"
        :disabled="busy || loading || !!error"
        @click="retry"
        >重新取数</el-button
      >
      <el-button
        v-if="run?.stage === 'ready'"
        class="studio-primary"
        :loading="busy"
        :disabled="loading || !!error"
        @click="send"
        >确认发送给 {{ run.recipient.name }}</el-button
      >
    </template>
  </el-drawer>
</template>
<style scoped lang="scss">
.test-form {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
  margin: 24px 0;
  align-items: end;
}
.test-form :deep(.el-form-item) {
  margin-bottom: 0;
}
.test-form > .el-button {
  grid-column: 1 / -1;
  justify-self: start;
}
.history-toolbar {
  display: flex;
  gap: 12px;
  padding: 16px 0;
  border-top: 1px solid var(--line);
}
.history-toolbar .el-select {
  flex: 1;
  min-width: 0;
}
.help-text,
.preview-copy,
.test-result p {
  font-size: var(--text-reading);
  line-height: 1.7;
}
.preview-copy {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.card-preview {
  padding-top: 20px;
  border-top: 1px solid var(--line);
}
h3 {
  color: var(--ink-strong);
  font-size: var(--text-base);
  margin: 16px 0 12px;
}
.test-result {
  min-height: 160px;
}
@media (max-width: 640px) {
  .test-form {
    grid-template-columns: 1fr;
  }
}
</style>
