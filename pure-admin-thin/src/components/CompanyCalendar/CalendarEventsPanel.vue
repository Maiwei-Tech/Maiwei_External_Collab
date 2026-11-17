<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import SectionCard from "@/components/portal/SectionCard.vue";
import CalendarEventList from "./CalendarEventList.vue";
import {
  createCalendarEvent,
  updateCalendarEvent,
  deleteCalendarEvent,
  type CalendarEvent,
  type CalendarEventInput,
  type CalendarEventKind,
  type EventCountry
} from "@/api/company-calendar";
import { dateKeyOf } from "@/utils/companyCalendar";
import {
  EVENT_COUNTRIES,
  EVENT_KINDS,
  EVENT_DATE_STATUSES
} from "./calendarEvents";
import {
  CALENDAR_EVENTS_CHANGED,
  useCalendarEvents
} from "./useCalendarEvents";

const props = withDefaults(
  defineProps<{
    start: string;
    end: string;
    activeDate?: string;
    manage?: boolean;
    initialCountries?: string;
  }>(),
  { activeDate: "", manage: false, initialCountries: "" }
);
const emit = defineEmits<{ filtered: [events: CalendarEvent[]] }>();
const range = computed(() => ({ start: props.start, end: props.end }));
const { events, loading, error, reload, canManage } = useCalendarEvents(range);
const selectedCountries = ref<EventCountry[]>([]);
watch(
  () => props.initialCountries,
  value => {
    selectedCountries.value = value
      .split(",")
      .filter(code => code in EVENT_COUNTRIES) as EventCountry[];
  },
  { immediate: true }
);
const selectedKind = ref<CalendarEventKind | "">("");
const page = ref(1);
const filtered = computed(() =>
  events.value.filter(
    event =>
      (!selectedCountries.value.length ||
        selectedCountries.value.includes(event.country)) &&
      (!selectedKind.value || event.kind === selectedKind.value)
  )
);
const pageRows = computed(() =>
  filtered.value.slice((page.value - 1) * 20, page.value * 20)
);
watch(
  filtered,
  rows => {
    page.value = 1;
    emit("filtered", rows);
  },
  { immediate: true }
);
const editable = computed(() => props.manage && canManage.value);
const drawer = ref(false);
const saving = ref(false);
const deleting = ref<number | null>(null);
const editing = ref<CalendarEvent | null>(null);
const formError = ref("");
const form = reactive<CalendarEventInput>(emptyForm());

function emptyForm(): CalendarEventInput {
  return {
    country: "AU",
    year: Number(props.start.slice(0, 4)),
    title: "",
    kind: "holiday",
    date_status: "confirmed",
    start_date: props.activeDate || props.start,
    end_date: props.activeDate || props.start,
    timing_note: "",
    description: "",
    product_tags: "",
    source_url: null,
    reviewed_on: dateKeyOf(new Date())
  };
}
function openEditor(event?: CalendarEvent) {
  editing.value = event ?? null;
  Object.assign(
    form,
    event
      ? {
          country: event.country,
          year: event.year,
          title: event.title,
          kind: event.kind,
          date_status: event.date_status,
          start_date: event.start_date,
          end_date: event.end_date,
          timing_note: event.timing_note,
          description: event.description,
          product_tags: event.product_tags,
          source_url: event.source_url,
          reviewed_on: event.reviewed_on
        }
      : emptyForm()
  );
  formError.value = "";
  drawer.value = true;
}
watch(
  () => form.date_status,
  status => {
    if (status === "pending") {
      form.start_date = null;
      form.end_date = null;
    }
  }
);
function message(error: any, fallback: string): string {
  const detail = error?.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map(item => item.msg).join("；");
  return fallback;
}
function changed() {
  window.dispatchEvent(new Event(CALENDAR_EVENTS_CHANGED));
}
async function save() {
  if (saving.value) return;
  if (!form.title.trim()) {
    formError.value = "请填写事件名称";
    return;
  }
  if (form.date_status !== "pending" && !form.start_date) {
    formError.value = "请填写开始日期";
    return;
  }
  saving.value = true;
  formError.value = "";
  try {
    const data = {
      ...form,
      title: form.title.trim(),
      source_url: form.source_url || null,
      end_date: form.end_date || form.start_date
    };
    if (editing.value)
      await updateCalendarEvent(editing.value.id, {
        ...data,
        version: editing.value.version
      });
    else await createCalendarEvent(data);
    drawer.value = false;
    ElMessage.success("运营事件已保存");
    changed();
  } catch (error) {
    formError.value = message(error, "保存失败，请重试。输入内容已保留。");
  } finally {
    saving.value = false;
  }
}
async function remove(event: CalendarEvent) {
  if (deleting.value !== null) return;
  try {
    await ElMessageBox.confirm(
      `删除「${EVENT_COUNTRIES[event.country]} · ${event.title}」？`,
      "删除运营事件",
      {
        confirmButtonText: "确认删除",
        cancelButtonText: "取消",
        type: "warning"
      }
    );
  } catch {
    return;
  }
  deleting.value = event.id;
  try {
    await deleteCalendarEvent(event.id, event.version);
    ElMessage.success("运营事件已删除");
    changed();
  } catch (error) {
    ElMessage.error(message(error, "删除失败，请重试"));
  } finally {
    deleting.value = null;
  }
}
function closeDrawer(done: () => void) {
  if (!saving.value) done();
}
</script>

<template>
  <SectionCard class="calendar-events" title="亚马逊运营日历">
    <template #extra>
      <el-button v-if="editable" class="studio-primary" @click="openEditor()"
        >新增事件</el-button
      >
      <el-button
        v-else-if="canManage && !manage"
        link
        @click="$router.push('/portal/admin/company-calendar')"
        >日历设置</el-button
      >
    </template>
    <div class="event-filters">
      <el-select
        v-model="selectedCountries"
        multiple
        clearable
        collapse-tags
        :max-collapse-tags="2"
        placeholder="全部国家"
        aria-label="筛选国家"
        class="event-country-filter"
      >
        <el-option
          v-for="(label, code) in EVENT_COUNTRIES"
          :key="code"
          :label="label"
          :value="code"
        />
      </el-select>
      <el-select
        v-model="selectedKind"
        clearable
        placeholder="全部类型"
        aria-label="筛选事件类型"
        class="event-kind-filter"
      >
        <el-option
          v-for="(label, code) in EVENT_KINDS"
          :key="code"
          :label="label"
          :value="code"
        />
      </el-select>
      <span class="event-count">{{ filtered.length }} 条事件</span>
      <el-button link :loading="loading" @click="reload">刷新</el-button>
    </div>
    <p class="event-explanation">
      日期按当地日历。参考时段和待公布活动只列在清单中。
    </p>
    <div v-if="error" class="event-error" role="alert">
      {{ error }} <el-button link @click="reload">重试</el-button>
    </div>
    <p v-else-if="loading" class="event-empty" role="status">
      正在读取运营事件…
    </p>
    <p v-else-if="!filtered.length" class="event-empty">
      当前日期和筛选条件下没有运营事件
    </p>
    <CalendarEventList
      v-else
      :events="pageRows"
      :active-date="activeDate"
      :manage="editable"
      :deleting="deleting"
      @edit="openEditor"
      @remove="remove"
    />
    <el-pagination
      v-if="filtered.length > 20"
      v-model:current-page="page"
      :page-size="20"
      :total="filtered.length"
      layout="prev, pager, next"
      class="event-pages"
    />
    <el-drawer
      v-model="drawer"
      append-to-body
      class="studio-drawer calendar-event-editor"
      :title="editing ? '编辑运营事件' : '新增运营事件'"
      size="min(640px, calc(100vw - 24px))"
      :before-close="closeDrawer"
      :close-on-click-modal="!saving"
      :close-on-press-escape="!saving"
    >
      <el-form label-position="top" :disabled="saving" @submit.prevent="save">
        <el-form-item label="事件名称" required
          ><el-input v-model="form.title" maxlength="120"
        /></el-form-item>
        <div class="event-form-pair">
          <el-form-item label="国家" required
            ><el-select v-model="form.country"
              ><el-option
                v-for="(label, code) in EVENT_COUNTRIES"
                :key="code"
                :label="label"
                :value="code" /></el-select
          ></el-form-item>
          <el-form-item label="所属年份" required
            ><el-input-number
              v-model="form.year"
              :min="1"
              :max="9999"
              :precision="0"
          /></el-form-item>
          <el-form-item label="事件类型" required
            ><el-select v-model="form.kind"
              ><el-option
                v-for="(label, code) in EVENT_KINDS"
                :key="code"
                :label="label"
                :value="code" /></el-select
          ></el-form-item>
          <el-form-item label="日期状态" required
            ><el-select v-model="form.date_status"
              ><el-option
                v-for="(label, code) in EVENT_DATE_STATUSES"
                :key="code"
                :label="label"
                :value="code" /></el-select
          ></el-form-item>
          <el-form-item
            v-if="form.date_status !== 'pending'"
            label="开始日期"
            required
            ><el-date-picker
              v-model="form.start_date"
              type="date"
              value-format="YYYY-MM-DD"
          /></el-form-item>
          <el-form-item v-if="form.date_status !== 'pending'" label="结束日期"
            ><el-date-picker
              v-model="form.end_date"
              type="date"
              value-format="YYYY-MM-DD"
              placeholder="不填则与开始日期相同"
          /></el-form-item>
        </div>
        <el-form-item label="时段说明"
          ><el-input
            v-model="form.timing_note"
            maxlength="240"
            placeholder="如：档期待公布、仅部分地区适用"
        /></el-form-item>
        <el-form-item label="商品方向"
          ><el-input
            v-model="form.product_tags"
            maxlength="400"
            placeholder="如：礼物、包装、园艺"
        /></el-form-item>
        <el-form-item label="补充说明"
          ><el-input
            v-model="form.description"
            type="textarea"
            :rows="3"
            maxlength="2000"
        /></el-form-item>
        <el-form-item label="来源链接"
          ><el-input v-model="form.source_url" placeholder="https://"
        /></el-form-item>
        <el-form-item label="资料核对日期"
          ><el-date-picker
            v-model="form.reviewed_on"
            type="date"
            value-format="YYYY-MM-DD"
        /></el-form-item>
        <p v-if="formError" class="event-error" role="alert">{{ formError }}</p>
      </el-form>
      <template #footer
        ><el-button :disabled="saving" @click="drawer = false">取消</el-button
        ><el-button class="studio-primary" :loading="saving" @click="save"
          >保存事件</el-button
        ></template
      >
    </el-drawer>
  </SectionCard>
</template>

<style scoped>
.calendar-events {
  min-width: 0;
}
.event-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}
.event-country-filter {
  width: 260px;
  max-width: 100%;
}
.event-kind-filter {
  width: 160px;
}
.event-count,
.event-explanation,
.event-empty {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
}
.event-explanation {
  margin: 12px 0;
}
.event-empty {
  padding: 20px 0;
}
.event-error {
  color: var(--danger-ink);
  font-size: var(--text-reading);
}
.event-pages {
  margin-top: 16px;
}
.event-form-pair {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 16px;
}
.event-form-pair :deep(.el-select),
.event-form-pair :deep(.el-date-editor),
.event-form-pair :deep(.el-input-number) {
  width: 100%;
}
@media (max-width: 600px) {
  .event-filters {
    gap: 8px;
  }
  .event-country-filter {
    width: 100%;
  }
  .event-kind-filter {
    flex: 1;
    min-width: 120px;
  }
  .event-form-pair {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
