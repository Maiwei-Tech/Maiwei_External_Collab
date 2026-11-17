<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { getToken } from "@/utils/auth";
import { saveFocusReview, type FocusListing } from "@/api/weekly-focus";
import { submitWeeklyReviews, type ReviewDraft } from "../weeklyBatch";

const props = defineProps<{
  rows: FocusListing[];
  context: string;
  disabled: boolean;
}>();
const emit = defineEmits<{ saved: []; busy: [value: boolean] }>();
const selected = ref<string[]>([]);
const drafts = ref<Record<string, string>>({});
const template = ref("");
const notice = ref("");
const preview = ref<ReviewDraft[]>([]);
const dialog = ref(false);
const saving = ref(false);
let alive = true;
const session = getToken()?.accessToken || "";
const keyOf = (row: FocusListing) =>
  `${row.cycle?.weekStart}:${row.sid}:${row.listingAsin}`;
const eligible = computed(() =>
  props.rows.filter(row => row.canReview && row.cycle)
);
const chosen = computed(() =>
  eligible.value.filter(row => selected.value.includes(keyOf(row)))
);
const allSelected = computed(
  () =>
    eligible.value.length > 0 && chosen.value.length === eligible.value.length
);
watch(
  () => props.context,
  () => {
    selected.value = [];
    dialog.value = false;
  }
);
watch(
  () => props.rows,
  () => {
    selected.value = selected.value.filter(k =>
      eligible.value.some(r => keyOf(r) === k)
    );
  }
);
onBeforeUnmount(() => {
  alive = false;
});

function fill() {
  for (const row of chosen.value) {
    const key = keyOf(row);
    if (!drafts.value[key]?.trim()) drafts.value[key] = template.value.trim();
  }
  notice.value = "已填入空白草稿，未覆盖已有内容；尚未保存。";
}
function confirm() {
  if (!chosen.value.length) return;
  if (chosen.value.some(row => !drafts.value[keyOf(row)]?.trim())) {
    notice.value = "请先填写每个选中 Listing 的反馈。";
    return;
  }
  preview.value = chosen.value.map(row => ({
    key: keyOf(row),
    week: row.cycle!.weekStart,
    sid: row.sid,
    listing_asin: row.listingAsin,
    note: drafts.value[keyOf(row)].trim()
  }));
  dialog.value = true;
}
async function submit() {
  if (
    saving.value ||
    props.disabled ||
    session !== (getToken()?.accessToken || "")
  )
    return;
  const context = props.context;
  const current = () =>
    alive &&
    props.context === context &&
    session === (getToken()?.accessToken || "");
  saving.value = true;
  emit("busy", true);
  try {
    const result = await submitWeeklyReviews(
      preview.value,
      row =>
        saveFocusReview({
          week: row.week,
          sid: row.sid,
          listing_asin: row.listing_asin,
          note: row.note
        }),
      current,
      key => {
        delete drafts.value[key];
      }
    );
    if (current()) {
      notice.value =
        `已保存 ${result.succeeded} 条；未确认或未提交 ${result.remaining} 条。` +
        (result.remaining
          ? "草稿已保留，请刷新核对后再决定是否重试。"
          : "仅记录内部反馈，不代表外部动作已执行。");
      dialog.value = false;
      emit("saved");
    }
  } finally {
    saving.value = false;
    emit("busy", false);
  }
}
</script>

<template>
  <section class="batch-review" aria-label="批量内部反馈">
    <div class="batch-tools" :inert="saving || disabled || undefined">
      <el-checkbox
        :model-value="allSelected"
        :indeterminate="chosen.length > 0 && !allSelected"
        @change="selected = $event ? eligible.map(keyOf) : []"
        >全选当前页本人可反馈 Listing</el-checkbox
      >
      <el-input
        v-model="template"
        maxlength="2000"
        placeholder="统一反馈模板，不覆盖已有草稿"
        aria-label="统一反馈模板"
      />
      <el-button
        class="studio-ghost"
        :disabled="!chosen.length || !template.trim()"
        @click="fill"
        >填入选中项</el-button
      >
      <el-button
        class="studio-ghost"
        :disabled="!chosen.length"
        @click="confirm"
        >预览批量保存</el-button
      >
    </div>
    <p v-if="notice || saving" role="status">
      {{ saving ? "正在逐条保存，请勿重复提交…" : notice }}
    </p>
    <div
      v-for="row in eligible"
      :key="keyOf(row)"
      class="batch-row"
      :inert="saving || disabled || undefined"
    >
      <el-checkbox
        :model-value="selected.includes(keyOf(row))"
        @change="
          selected = $event
            ? [...selected, keyOf(row)]
            : selected.filter(k => k !== keyOf(row))
        "
        >{{ row.children[0]?.shop }} · {{ row.listingAsin }}</el-checkbox
      >
      <el-input
        v-if="selected.includes(keyOf(row))"
        v-model="drafts[keyOf(row)]"
        type="textarea"
        :rows="2"
        maxlength="2000"
        show-word-limit
        :aria-label="`${row.listingAsin} 内部反馈`"
      />
    </div>
    <el-dialog
      v-model="dialog"
      title="核对批量内部反馈"
      width="min(720px, 94vw)"
      :close-on-click-modal="!saving"
      :close-on-press-escape="!saving"
      :show-close="!saving"
    >
      <p>
        逐条保存以下 {{ preview.length }} 个
        Listing，并进入跟踪；不执行采购、发货或广告操作。不是整批原子提交，遇到失败立即停止。
      </p>
      <article v-for="row in preview" :key="row.key" class="preview-row">
        <strong>SID {{ row.sid }} · {{ row.listing_asin }}</strong>
        <p>{{ row.note }}</p>
      </article>
      <template #footer>
        <el-button
          class="studio-ghost"
          :disabled="saving"
          @click="dialog = false"
          >返回修改</el-button
        >
        <el-button class="studio-primary" :loading="saving" @click="submit"
          >确认逐条保存</el-button
        >
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.batch-review {
  padding: 16px 0;
  color: var(--ink-strong);
  font-size: var(--el-font-size-medium);
}
.batch-tools {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}
.batch-tools .el-input {
  flex: 1;
  min-width: 220px;
}
.batch-row,
.preview-row {
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
}
.preview-row p {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
