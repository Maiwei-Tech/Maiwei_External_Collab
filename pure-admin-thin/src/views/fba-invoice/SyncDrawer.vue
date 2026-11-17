<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  getSyncSettings,
  saveSyncSettings,
  previewMaterialSync,
  listSyncRuns,
  getSyncRun,
  applyMaterialSync,
  scheduleInitialMaterialSync,
  downloadSyncBackup,
  type SyncSettings,
  type SyncRun,
  type SyncItem,
  type SyncCategory
} from "@/api/fba-material-sync";

const open = ref(false);
const loading = ref(false);
const error = ref("");
const settings = ref<SyncSettings>();
const savedData = ref("");
const department = ref("");
const fillBlanks = ref(false);
const runs = ref<SyncRun[]>([]);
const selected = ref<SyncRun>();
const items = ref<SyncItem[]>([]);
const category = ref<SyncCategory>("changes");
const page = ref(1);
const total = ref(0);
const detailsAnchor = ref<HTMLElement>();
const dirty = computed(
  () =>
    settings.value && JSON.stringify(settings.value.data) !== savedData.value
);
const groups = computed(
  () => settings.value?.data.groups.filter(g => g.enabled) || []
);
const clock = computed({
  get: () =>
    settings.value
      ? `${String(settings.value.data.hour).padStart(2, "0")}:${String(settings.value.data.minute).padStart(2, "0")}`
      : "23:30",
  set: (value: string) => {
    if (!settings.value || !value) return;
    const [hour, minute] = value.split(":").map(Number);
    Object.assign(settings.value.data, { hour, minute });
  }
});
const labels: Record<string, string> = {
  QUEUED: "预览排队中",
  RUNNING: "正在读取或同步",
  PREVIEW: "预览待审阅",
  APPLY_QUEUED: "同步排队中",
  DONE: "同步完成",
  DONE_WITH_HOLDS: "已同步，仍有待处理项",
  FAILED: "执行失败",
  UNKNOWN: "写入结果待核实",
  INTERRUPTED: "执行已中断",
  SCHEDULED: "已安排夜间首次同步"
};
const runLabel = (run: SyncRun) =>
  run.kind === "bootstrap" && run.status === "QUEUED"
    ? "首次同步待夜间执行"
    : labels[run.status] || run.status;
const reasons: Record<string, string> = {
  new_country: "新增空白国家页，冻结首行",
  new_sku: "新增 SKU",
  local_changed: "本地有新修改",
  online_changed: "在线有新修改",
  initial_fill: "首轮补空白",
  initial_online_priority: "首轮以在线为准",
  conflict_online_priority: "双方冲突，以在线为准",
  source_error: "来源异常",
  duplicate_sku: "重复 SKU，保留首条",
  row_deleted: "发现删行，暂不同步",
  field_deleted: "发现清空，暂不同步",
  sheet_deleted: "资料页被删除，暂不重建",
  initial_blank: "首轮空白差异待核对",
  unknown_write: "上次写入结果未确认，请先核实目标值",
  missing_column: "目标缺少对应表头"
};
const sideLabel = (side?: string) =>
  ({ local: "本地", online: "在线", both: "两侧" })[side || ""] || "—";
function message(e: any) {
  return e?.response?.data?.detail || "资料同步操作失败，请刷新后重试";
}
function text(value: unknown, field?: string): string {
  if (value === undefined || value === null) return "空白";
  if (field === "image") return `原图 · ${String(value).slice(0, 10)}`;
  if (typeof value === "object")
    return (
      Object.entries(value)
        .filter(([, v]) => v !== null)
        .map(
          ([key, v]) => `${settings.value?.fields[key] || key}：${text(v, key)}`
        )
        .join("；") || "仅新增 SKU"
    );
  return String(value);
}
let detailRequest = 0;
async function detail(run: SyncRun) {
  selected.value = run;
  const request = ++detailRequest;
  const result = await getSyncRun(run.id, category.value, page.value);
  if (request !== detailRequest) return;
  selected.value = result.run;
  items.value = result.items;
  total.value = result.total;
}
async function select(run: SyncRun) {
  page.value = 1;
  await detail(run);
  await nextTick();
  detailsAnchor.value?.scrollIntoView({ block: "start" });
}
async function refresh() {
  runs.value = (await listSyncRuns()).items;
  const current = runs.value.find(r => r.id === selected.value?.id);
  if (current) await detail(current);
}
async function show() {
  detailRequest++;
  open.value = true;
  loading.value = true;
  error.value = "";
  try {
    const [config, history] = await Promise.all([
      getSyncSettings(),
      listSyncRuns()
    ]);
    settings.value = config;
    savedData.value = JSON.stringify(config.data);
    for (const [name, countries] of Object.entries(config.available)) {
      if (
        countries.length &&
        !config.data.groups.some(g => g.department === name)
      )
        config.data.groups.push({
          department: name,
          countries: [...countries],
          enabled: false
        });
    }
    department.value = groups.value[0]?.department || "";
    runs.value = history.items;
    selected.value = undefined;
    items.value = [];
  } catch (e) {
    error.value = message(e);
  } finally {
    loading.value = false;
  }
}
async function action(work: () => Promise<void>) {
  loading.value = true;
  error.value = "";
  try {
    await work();
  } catch (e) {
    error.value = message(e);
  } finally {
    loading.value = false;
  }
}
async function save() {
  if (!settings.value) return;
  await action(async () => {
    const result = await saveSyncSettings(
      settings.value!.data,
      settings.value!.version
    );
    Object.assign(settings.value!, result);
    savedData.value = JSON.stringify(result.data);
    department.value =
      groups.value.find(g => g.department === department.value)?.department ||
      groups.value[0]?.department ||
      "";
    ElMessage.success("同步配置已保存");
  });
}
async function preview() {
  await action(async () => {
    const { id } = await previewMaterialSync(
      department.value,
      fillBlanks.value
    );
    await refresh();
    const current = runs.value.find(r => r.id === id);
    if (current) await select(current);
    ElMessage.success("已排队读取，生产调度服务会生成差异预览");
  });
}
async function apply() {
  if (!selected.value?.summary.digest) return;
  await action(async () => {
    await applyMaterialSync(
      selected.value!.id,
      selected.value!.summary.digest!
    );
    await refresh();
    ElMessage.success("本次预览已排队同步，写入前会重新核对两侧版本");
  });
}
async function scheduleInitial() {
  if (!selected.value?.summary.digest) return;
  await action(async () => {
    const { id } = await scheduleInitialMaterialSync(
      selected.value!.id,
      selected.value!.summary.digest!
    );
    await refresh();
    const run = runs.value.find(r => r.id === id);
    if (run) await select(run);
    ElMessage.success("首次同步已安排到下个夜间窗口，执行前会重新读取最新资料");
  });
}
async function backup() {
  if (!selected.value) return;
  await action(async () => {
    const blob = await downloadSyncBackup(selected.value!.id);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${selected.value!.department}-同步前原表.xlsx`;
    link.click();
    URL.revokeObjectURL(url);
  });
}
watch([category, page], () => {
  if (selected.value && open.value) void action(() => detail(selected.value!));
});
let poll: ReturnType<typeof setInterval> | undefined;
watch(open, value => {
  if (poll) clearInterval(poll);
  if (value)
    poll = setInterval(() => {
      if (
        !loading.value &&
        runs.value.some(
          r =>
            ["QUEUED", "RUNNING", "APPLY_QUEUED"].includes(r.status) &&
            (!r.summary.not_before ||
              new Date(r.summary.not_before).getTime() <= Date.now())
        )
      )
        void refresh().catch(e => {
          error.value = message(e);
        });
    }, 5000);
});
onUnmounted(() => {
  if (poll) clearInterval(poll);
});
defineExpose({ show });
</script>

<template>
  <el-drawer
    v-model="open"
    class="studio-drawer"
    append-to-body
    title="发票资料双向同步"
    size="min(1100px, calc(100vw - 24px))"
    :close-on-click-modal="!loading"
  >
    <div v-loading="loading" class="sync-form" :inert="loading">
      <NoticeBar
        v-if="error"
        tone="danger"
        title="操作未完成"
        :description="error"
      />
      <template v-if="settings">
        <NoticeBar
          :tone="settings.writable ? 'warning' : 'info'"
          :title="
            settings.writable ? '同步写入已开放' : '当前仅预览，写入尚未开放'
          "
          description="首轮审阅后可立即执行或排到夜间。之后按上次成功结果判断哪边有新修改，同一字段双方冲突时以在线为准。删行、清空和删图留待处理，不自动传播。"
        />
        <div class="sync-controls">
          <el-switch
            v-model="settings.data.enabled"
            active-text="夜间自动同步"
            aria-label="夜间自动同步"
          />
          <label class="sync-time"
            >北京时间
            <el-time-select
              v-model="clock"
              aria-label="夜间同步时间"
              start="00:00"
              end="23:45"
              step="00:15"
              :clearable="false"
            />
          </label>
          <el-button class="studio-ghost" :disabled="!dirty" @click="save"
            >保存配置</el-button
          >
        </div>
        <p v-if="dirty">
          配置有未保存的修改，请先保存后生成预览。保存不会立即执行同步。
        </p>
        <div class="sync-scroll" aria-label="同步小组与国家配置">
          <el-table
            :data="settings.data.groups"
            class="studio-table"
            row-key="department"
          >
            <el-table-column label="小组" prop="department" width="130" />
            <el-table-column label="参与同步" width="110"
              ><template #default="{ row }">
                <el-switch
                  v-model="row.enabled"
                  :aria-label="`${row.department}参与同步`"
                /> </template
            ></el-table-column>
            <el-table-column label="已绑定国家" min-width="320"
              ><template #default="{ row }">
                <el-select
                  v-model="row.countries"
                  multiple
                  :aria-label="`${row.department}同步国家`"
                >
                  <el-option
                    v-for="country in settings.available[row.department] || []"
                    :key="country"
                    :label="country"
                    :value="country"
                  />
                </el-select> </template
            ></el-table-column>
          </el-table>
        </div>
        <p>
          只同步这里选中的小组、国家。表格绑定沿用「资料来源配置」；VAT
          和仓库地址不参与同步。
        </p>
        <div class="sync-controls sync-divider">
          <el-select
            v-model="department"
            aria-label="预览小组"
            placeholder="选择已启用小组"
          >
            <el-option
              v-for="group in groups"
              :key="group.department"
              :label="group.department"
              :value="group.department"
            />
          </el-select>
          <el-checkbox v-model="fillBlanks">本次允许补齐首轮空白</el-checkbox>
          <el-button
            class="studio-primary"
            :disabled="!department || !!dirty"
            @click="preview"
            >生成差异预览</el-button
          >
          <el-button class="studio-ghost" @click="action(refresh)"
            >刷新记录</el-button
          >
        </div>
        <p>
          默认保留首轮空白差异供核对。每次先读取两侧，不改原表；任务由生产调度服务处理，开发后端不消费队列。
        </p>
        <EmptyState
          v-if="!runs.length"
          title="还没有同步预览"
          description="保存小组与国家配置后，选择小组生成第一份预览。"
        />
        <div v-else class="sync-scroll">
          <el-table
            :data="runs"
            class="studio-table"
            row-key="id"
            highlight-current-row
            @row-click="row => action(() => select(row))"
          >
            <el-table-column label="小组" prop="department" width="110" />
            <el-table-column label="状态" min-width="170"
              ><template #default="{ row }">{{
                runLabel(row)
              }}</template></el-table-column
            >
            <el-table-column label="差异 / 待处理 / 冲突" width="190"
              ><template #default="{ row }"
                >{{ row.summary.changes ?? "—" }} /
                {{ row.summary.holds ?? "—" }} /
                {{ row.summary.conflicts ?? "—" }}</template
              ></el-table-column
            >
            <el-table-column label="发起时间" min-width="180"
              ><template #default="{ row }">{{
                new Date(row.created_at).toLocaleString("zh-CN", {
                  hour12: false
                })
              }}</template></el-table-column
            >
            <el-table-column label="操作" width="90"
              ><template #default="{ row }"
                ><el-button link @click.stop="action(() => select(row))"
                  >查看</el-button
                ></template
              ></el-table-column
            >
          </el-table>
        </div>
        <template v-if="selected">
          <h3 ref="detailsAnchor">
            {{ selected.department }} ·
            {{ runLabel(selected) }}
          </h3>
          <NoticeBar
            v-if="selected.error"
            tone="warning"
            title="需要重新核对"
            :description="selected.error"
          />
          <p v-if="selected.summary.initial">
            这是首次同步。审阅新增、覆盖和待处理项后，选择执行时间以建立比较基线。
          </p>
          <p v-if="selected.summary.not_before">
            计划执行：{{
              new Date(selected.summary.not_before).toLocaleString("zh-CN", {
                hour12: false
              })
            }}。同步期间请暂停编辑本组本地表与在线表。
          </p>
          <NoticeBar
            v-if="
              ['QUEUED', 'RUNNING', 'APPLY_QUEUED'].includes(selected.status)
            "
            tone="info"
            :title="runLabel(selected)"
            :description="
              selected.kind === 'bootstrap'
                ? '到计划时间后重新读取两侧最新资料，再按首轮规则同步。'
                : '任务由生产调度服务处理，记录会自动刷新。待结果生成后再审阅差异。'
            "
          />
          <template v-if="selected.summary.digest">
            <div class="sync-controls">
              <el-radio-group
                v-model="category"
                aria-label="差异分类"
                @change="page = 1"
              >
                <el-radio-button value="changes"
                  >拟同步 {{ selected.summary.changes ?? 0 }}</el-radio-button
                >
                <el-radio-button value="holds"
                  >待处理 {{ selected.summary.holds ?? 0 }}</el-radio-button
                >
                <el-radio-button value="conflicts"
                  >冲突 {{ selected.summary.conflicts ?? 0 }}</el-radio-button
                >
              </el-radio-group>
              <el-button
                v-if="selected.status === 'PREVIEW'"
                class="studio-primary"
                :disabled="!settings.writable || !!dirty"
                @click="apply"
                >执行本次同步</el-button
              >
              <el-button
                v-if="selected.status === 'PREVIEW' && selected.summary.initial"
                class="studio-ghost"
                :disabled="
                  !settings.writable || !!dirty || !settings.data.enabled
                "
                @click="scheduleInitial"
                >首次同步排到夜间</el-button
              >
              <el-button
                v-if="
                  ![
                    'QUEUED',
                    'PREVIEW',
                    'RUNNING',
                    'APPLY_QUEUED',
                    'SCHEDULED'
                  ].includes(selected.status)
                "
                class="studio-ghost"
                @click="backup"
                >下载同步前原表</el-button
              >
            </div>
            <div class="sync-scroll">
              <el-table :data="items" class="studio-table">
                <el-table-column label="国家 / SKU" width="160"
                  ><template #default="{ row }"
                    >{{ row.country }}<br />{{ row.sku || "整页" }}</template
                  ></el-table-column
                >
                <el-table-column label="字段 / 原因" min-width="190"
                  ><template #default="{ row }">
                    {{
                      settings.fields[row.field] ||
                      (row.field === "__row__"
                        ? "整条商品"
                        : row.field === "__sheet__"
                          ? "国家资料页"
                          : "")
                    }}
                    <div>
                      {{
                        reasons[row.kind || row.reason] || row.message || "差异"
                      }}
                    </div>
                    <div v-if="row.message">{{ row.message }}</div>
                    <div v-if="row.kind === 'unknown_write'">
                      上次拟写入：{{ text(row.after, row.field) }}
                    </div>
                    <div v-if="row.kind === 'duplicate_sku'">
                      首条第 {{ row.first_row }} 行，重复第 {{ row.row }} 行
                    </div>
                    <div v-if="row.fields">
                      {{
                        row.fields
                          .map((f: string) => settings!.fields[f] || f)
                          .join("、")
                      }}
                    </div>
                  </template></el-table-column
                >
                <el-table-column
                  v-if="category === 'changes'"
                  label="写入方向"
                  width="110"
                  ><template #default="{ row }"
                    >写入{{ sideLabel(row.side) }}</template
                  ></el-table-column
                >
                <el-table-column
                  :label="category === 'changes' ? '写入前' : '本地 / 涉及一侧'"
                  min-width="180"
                  ><template #default="{ row }"
                    ><div class="sync-value">
                      {{
                        category === "changes"
                          ? text(row.before, row.field)
                          : row.local !== undefined
                            ? text(row.local, row.field)
                            : sideLabel(row.side)
                      }}
                    </div></template
                  ></el-table-column
                >
                <el-table-column
                  :label="category === 'changes' ? '拟写入值' : '在线'"
                  min-width="210"
                  ><template #default="{ row }"
                    ><div class="sync-value">
                      {{
                        text(
                          category === "changes" ? row.after : row.online,
                          row.field
                        )
                      }}
                    </div></template
                  ></el-table-column
                >
              </el-table>
            </div>
            <el-pagination
              v-if="total > 30"
              v-model:current-page="page"
              :page-size="30"
              :total="total"
              layout="prev, pager, next, total"
            />
            <p>
              待处理项不会自动覆盖。未知结果请先核实目标表；核实后重新生成预览，已确认的写入会被识别并保留。备份只供下载，不会整表覆盖最新资料。
            </p>
          </template>
        </template>
      </template>
    </div>
    <template #footer
      ><el-button class="studio-ghost" :disabled="loading" @click="open = false"
        >关闭</el-button
      ></template
    >
  </el-drawer>
</template>

<style scoped>
.sync-form {
  display: grid;
  gap: 16px;
  min-width: 0;
  font-size: var(--text-base);
}
.sync-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}
.sync-controls > .el-select {
  width: 180px;
}
.sync-time {
  display: flex;
  align-items: center;
  gap: 8px;
}
.sync-time .el-select {
  width: 130px;
}
.sync-divider {
  border-top: 1px solid var(--line);
  padding-top: 20px;
}
.sync-scroll {
  min-width: 0;
  overflow-x: auto;
}
.sync-scroll > .el-table {
  min-width: 600px;
}
.sync-scroll .el-select {
  width: 100%;
}
.sync-value {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  max-height: 180px;
  overflow-y: auto;
}
p {
  margin: 0;
  color: var(--ink-muted);
  line-height: 1.6;
}
h3 {
  margin: 0;
  color: var(--ink-strong);
  font-size: var(--text-md);
}
</style>
