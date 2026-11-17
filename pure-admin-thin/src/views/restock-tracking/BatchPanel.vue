<script setup lang="ts">
import {
  computed,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  watch
} from "vue";
import { ElMessage } from "element-plus";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import ComposeDialog from "./ComposeDialog.vue";
import { todayInShanghai } from "./decision";
import {
  archiveTrackBatch,
  createTrackBatch,
  exportTrackBatch,
  fetchTrackBatches,
  previewTrackBatch,
  type TrackBatch,
  type TrackBatchRange,
  type TrackTask
} from "@/api/restock-tracking";

const props = defineProps<{
  selected: TrackBatch | null;
  stores: string[];
  owners: string[];
  initialStore?: string;
  initialOwner?: string;
  isAdmin?: boolean;
}>();
const emit = defineEmits<{ select: [batch: TrackBatch | null]; shipped: [] }>();
const composing = ref(false);
const ready = ref(true);
const manage = ref(false);
const creating = ref(false);
const busy = ref(false);
const error = ref("");
const batches = ref<TrackBatch[]>([]);
const total = ref(0);
const page = ref(1);
const archived = ref(false);
const preview = ref<TrackTask[] | null>(null);
const chosen = ref<TrackTask[]>([]);
const range = reactive<TrackBatchRange>({
  startDate: todayInShanghai(),
  endDate: todayInShanghai(),
  includeBacklog: false,
  store: "",
  owner: ""
});
const name = ref("");
let requestKey = crypto.randomUUID();
let alive = true;
let generation = 0;
const canCreate = computed(
  () =>
    !!name.value.trim() &&
    !!preview.value &&
    chosen.value.length > 0 &&
    !busy.value
);
const message = (e: any) =>
  typeof e?.response?.data?.detail === "string"
    ? e.response.data.detail
    : e?.message || "操作失败，请重试";
onBeforeUnmount(() => {
  alive = false;
  generation++;
});

async function load() {
  const id = ++generation;
  busy.value = true;
  error.value = "";
  try {
    const res = await fetchTrackBatches({
      archived: archived.value,
      page: page.value
    });
    if (!alive || id !== generation) return;
    ready.value = res.ready;
    batches.value = res.items;
    total.value = res.total;
  } catch (e) {
    if (alive && id === generation) error.value = message(e);
  } finally {
    if (alive && id === generation) busy.value = false;
  }
}
onMounted(load);
function start() {
  Object.assign(range, {
    startDate: todayInShanghai(),
    endDate: todayInShanghai(),
    includeBacklog: false,
    store: props.initialStore || "",
    owner: props.initialOwner || ""
  });
  name.value = `${todayInShanghai()} 备货安排`;
  preview.value = null;
  chosen.value = [];
  error.value = "";
  requestKey = crypto.randomUUID();
  creating.value = true;
}
watch(range, () => {
  preview.value = null;
  chosen.value = [];
  requestKey = crypto.randomUUID();
});
watch([name, chosen], () => {
  requestKey = crypto.randomUUID();
});
async function previewRange() {
  if (
    !range.startDate ||
    !range.endDate ||
    range.startDate > range.endDate ||
    range.endDate > todayInShanghai()
  ) {
    error.value =
      "请填写有效日期：结束日期不能早于开始日期，也不能晚于今天（北京时间）。";
    return;
  }
  busy.value = true;
  error.value = "";
  preview.value = null;
  chosen.value = [];
  try {
    const res = await previewTrackBatch({ ...range });
    if (alive) preview.value = res.items;
  } catch (e) {
    if (alive) error.value = message(e);
  } finally {
    if (alive) busy.value = false;
  }
}
async function save() {
  if (!canCreate.value) return;
  busy.value = true;
  error.value = "";
  try {
    const res = await createTrackBatch({
      ...range,
      name: name.value.trim(),
      requestKey,
      items: chosen.value.map(t => ({ taskId: t.id, version: t.version }))
    });
    if (!alive) return;
    emit("select", res.batch);
    creating.value = false;
    manage.value = false;
    ElMessage.success(`已保存批次，共 ${res.batch.total} 条任务`);
    await load();
  } catch (e: any) {
    if (alive) {
      error.value = message(e);
      if (e?.response?.status === 409) {
        preview.value = null;
        chosen.value = [];
      }
    }
  } finally {
    if (alive) busy.value = false;
  }
}
async function toggleArchive(batch: TrackBatch) {
  busy.value = true;
  error.value = "";
  try {
    const res = await archiveTrackBatch(batch.id, {
      version: batch.version,
      archived: !batch.archived
    });
    if (!alive) return;
    if (props.selected?.id === batch.id) emit("select", res.batch);
    await load();
  } catch (e) {
    if (alive) error.value = message(e);
  } finally {
    if (alive) busy.value = false;
  }
}
async function download() {
  if (!props.selected) return;
  const batch = props.selected;
  busy.value = true;
  error.value = "";
  try {
    const blob = await exportTrackBatch(batch.id);
    if (!alive) return;
    const url = URL.createObjectURL(blob),
      a = document.createElement("a");
    a.href = url;
    a.download = `备货批次-${batch.id}-核对清单.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (e) {
    if (alive) error.value = message(e);
  } finally {
    if (alive) busy.value = false;
  }
}
</script>

<template>
  <SectionCard
    title="按批次安排备货"
    :subtitle="
      selected
        ? `${selected.name}${selected.archived ? '（已归档）' : ''}`
        : '先选一段任务首次进入跟踪的日期，再安排这一批产品的先后顺序'
    "
  >
    <div class="batch-actions">
      <el-button
        class="studio-primary"
        :disabled="busy || !ready"
        @click="start"
        >新建备货批次</el-button
      >
      <el-button
        class="studio-ghost"
        :disabled="busy || !ready"
        @click="
          manage = true;
          load();
        "
        >查看已存批次</el-button
      >
      <template v-if="selected">
        <el-button
          class="studio-ghost"
          :disabled="busy || selected.archived"
          @click="composing = true"
          >为本批创建发货计划</el-button
        >
        <el-button
          class="studio-ghost"
          :disabled="busy"
          @click="emit('select', null)"
          >返回全部任务</el-button
        >
        <el-button class="studio-ghost" :disabled="busy" @click="download"
          >导出本批核对清单</el-button
        >
      </template>
    </div>
    <p v-if="selected" class="batch-help">
      首次进入跟踪日期 {{ selected.startDate }} 至 {{ selected.endDate
      }}{{
        selected.includeBacklog ? "，含更早未完成任务" : ""
      }}。下表仅显示本批次，按人工优先级、系统急缓排序。产品清单固定，处理进度继续更新。
    </p>
    <NoticeBar v-if="!ready" tone="warning"
      >批次功能尚未完成系统升级，暂时无法保存批次；已有任务仍可查看。</NoticeBar
    >
    <NoticeBar v-if="error && !creating && !manage" tone="warning"
      >{{ error }} <el-button text @click="load">重试</el-button></NoticeBar
    >
  </SectionCard>
  <ComposeDialog
    v-if="composing && selected"
    :batch-id="selected.id"
    :batch-name="selected.name"
    @close="composing = false"
    @created="emit('shipped')"
  />

  <el-drawer
    v-model="creating"
    class="studio-drawer batch-drawer"
    title="新建备货批次"
    size="min(960px, calc(100vw - 24px))"
    :close-on-click-modal="false"
    :close-on-press-escape="!busy"
    :show-close="!busy"
  >
    <div class="batch-content" :inert="busy || undefined">
      <p class="batch-help">
        日期筛选按任务首次进入跟踪的时间，不按建议更新日期。起止日期都包含，按北京时间计算。保存后产品清单固定，不会自动加入新产品。
      </p>
      <el-form label-position="top">
        <el-form-item label="批次名称"
          ><el-input v-model="name" maxlength="100" aria-label="批次名称"
        /></el-form-item>
        <div class="batch-fields">
          <el-form-item label="开始日期"
            ><el-date-picker
              v-model="range.startDate"
              value-format="YYYY-MM-DD"
              :clearable="false"
              aria-label="开始日期"
          /></el-form-item>
          <el-form-item label="结束日期"
            ><el-date-picker
              v-model="range.endDate"
              value-format="YYYY-MM-DD"
              :clearable="false"
              aria-label="结束日期"
          /></el-form-item>
          <el-form-item label="店铺"
            ><el-select
              v-model="range.store"
              clearable
              filterable
              placeholder="本人可安排的全部店铺"
              aria-label="批次店铺"
              ><el-option
                v-for="s in stores"
                :key="s"
                :value="s"
                :label="s" /></el-select
          ></el-form-item>
          <el-form-item label="负责人"
            ><el-select
              v-model="range.owner"
              clearable
              filterable
              :placeholder="isAdmin ? '全部授权负责人' : '本人可安排的负责人'"
              aria-label="批次负责人"
              ><el-option
                v-for="o in owners"
                :key="o"
                :value="o"
                :label="o" /></el-select
          ></el-form-item>
        </div>
        <el-checkbox v-model="range.includeBacklog"
          >带上开始日期之前仍未完成的任务</el-checkbox
        >
      </el-form>
      <el-button class="studio-ghost" @click="previewRange"
        >预览符合条件的产品</el-button
      >
      <template v-if="preview">
        <p class="batch-help">
          共 {{ preview.length }} 条，已勾选
          {{ chosen.length }}
          条。勾选要放入本批的产品；同一任务放入多个批次，处理决定和执行进度仍共用。
        </p>
        <el-table
          :data="preview"
          class="studio-table"
          row-key="id"
          max-height="360"
          @selection-change="chosen = $event"
        >
          <el-table-column type="selection" width="48" />
          <el-table-column prop="productName" label="产品" min-width="180" />
          <el-table-column prop="store" label="店铺" width="115" />
          <el-table-column prop="owner" label="负责人" width="100" />
          <el-table-column
            prop="sellerSku"
            label="Seller SKU"
            min-width="150"
          />
          <el-table-column prop="urgency" label="系统急缓" width="100" />
          <el-table-column prop="openedAt" label="首次进入跟踪" min-width="175">
            <template #default="{ row }">
              {{ row.openedAt?.replace("T", " ").slice(0, 16) || "未记录" }}
            </template>
          </el-table-column>
          <template #empty
            >没有符合条件的未关闭任务，可调整日期或勾选更早未完成任务。</template
          >
        </el-table>
      </template>
    </div>
    <NoticeBar v-if="error" tone="warning">{{ error }}</NoticeBar>
    <template #footer
      ><el-button
        class="studio-ghost"
        :disabled="busy"
        @click="creating = false"
        >取消</el-button
      ><el-button
        class="studio-primary"
        :loading="busy"
        :disabled="!canCreate"
        @click="save"
        >保存批次（{{ chosen.length }} 条）</el-button
      ></template
    >
  </el-drawer>

  <el-drawer
    v-model="manage"
    class="studio-drawer batch-drawer"
    title="已存备货批次"
    size="min(880px, calc(100vw - 24px))"
  >
    <p class="batch-help">
      这里展示自己创建的批次，管理员可查看全部。归档后，本批不能修改安排或创建发货计划；任务仍继续跟踪。恢复批次后可继续操作。
    </p>
    <el-checkbox
      v-model="archived"
      :disabled="busy"
      @change="
        page = 1;
        load();
      "
      >只看已归档批次</el-checkbox
    >
    <NoticeBar v-if="error" tone="warning"
      >{{ error }} <el-button text @click="load">重试</el-button></NoticeBar
    >
    <div v-loading="busy" :inert="busy || undefined">
      <el-table :data="batches" class="studio-table">
        <el-table-column prop="name" label="批次" min-width="180" />
        <el-table-column label="首次进入跟踪日期" min-width="180"
          ><template #default="{ row }"
            >{{ row.startDate }} 至 {{ row.endDate }}<br />{{
              row.includeBacklog ? "含更早未完成任务" : "仅所选日期内"
            }}</template
          ></el-table-column
        >
        <el-table-column label="可见任务" width="110"
          ><template #default="{ row }"
            >{{ row.total }} 条<br />已关闭 {{ row.closed }}</template
          ></el-table-column
        >
        <el-table-column prop="creator" label="创建人" width="90" />
        <el-table-column label="操作" width="150"
          ><template #default="{ row }"
            ><el-button
              text
              @click="
                emit('select', row);
                manage = false;
              "
              >打开批次</el-button
            ><el-button text @click="toggleArchive(row)">{{
              row.archived ? "恢复批次" : "归档批次"
            }}</el-button></template
          ></el-table-column
        >
        <template #empty>还没有{{ archived ? "归档" : "保存" }}的批次</template>
      </el-table>
      <el-pagination
        v-model:current-page="page"
        :page-size="20"
        :total="total"
        layout="prev, pager, next"
        @current-change="load"
      />
    </div>
  </el-drawer>
</template>

<style scoped>
.batch-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.batch-help {
  margin: 12px 0;
  font-size: var(--text-base);
  line-height: 1.7;
  color: var(--ink-body);
}

.batch-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 16px;
}

.batch-fields :deep(.el-date-editor) {
  width: 100%;
}

.batch-content {
  display: flex;
  flex-direction: column;
  gap: 12px;
  align-items: stretch;
}

.batch-content > .el-button {
  align-self: flex-start;
}

:deep(.el-table) {
  font-size: var(--text-base);
}

:deep(.el-form-item__label) {
  font-size: var(--text-base);
}

@media (width <= 600px) {
  .batch-fields {
    grid-template-columns: minmax(0, 1fr);
  }
}

:deep(.el-checkbox) {
  height: auto;
  min-height: 32px;
}

:deep(.el-checkbox__label) {
  font-size: var(--text-base);
  line-height: 1.6;
  overflow-wrap: anywhere;
  white-space: normal;
}
</style>
