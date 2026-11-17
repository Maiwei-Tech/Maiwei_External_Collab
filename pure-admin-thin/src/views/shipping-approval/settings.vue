<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import SubmissionRecords from "./SubmissionRecords.vue";
import {
  getApprovalSettings,
  saveApprovalSettings,
  getApprovalDepartments,
  type ApprovalSource,
  type ApprovalSettings,
  type ApprovalOperator
} from "@/api/shipping-approval-settings";

defineOptions({ name: "AdminShippingApprovalSettings" });
const section = ref("settings");
const visitedRecords = ref(false);
watch(section, value => {
  if (value === "records") visitedRecords.value = true;
});
const saved = ref<ApprovalSettings>();
const draft = ref<ApprovalSettings>();
const entryOptions: { value: ApprovalSource; label: string }[] = [
  { value: "tracking", label: "备货跟踪" },
  { value: "merchandising", label: "店铺经营复盘" },
  { value: "restock", label: "产品经营 / 产品详情" },
  { value: "stock_check", label: "批量库存查询" }
];
function enabledSummary(value?: ApprovalSettings) {
  if (!value?.enabled) return "发货审批已关闭";
  return `已开启：${entryOptions
    .filter(e => value.enabled_sources.includes(e.value))
    .map(e => e.label)
    .join("、")}`;
}
const directEnabled = computed(
  () =>
    !!draft.value?.enabled &&
    draft.value.enabled_sources.some(s => s !== "tracking")
);
const loading = ref(false);
const saving = ref(false);
const loaded = ref(false);
const uncertain = ref(false);
const error = ref("");
const savedMessage = ref("");
const selectedUsers = ref<number[]>([]);
const selectedDepartments = ref<number[]>([]);
const adding = ref(false);
const addProgress = ref("");
let stopAdding = false;
const departments = ref<Record<number, { id: string; name: string }[]>>({});
const departmentErrors = ref<Record<number, string>>({});
const reading = ref<Record<number, boolean>>({});
const busy = computed(() => loading.value || saving.value);
const readingAny = computed(() => Object.values(reading.value).some(Boolean));
const dirty = computed(
  () => JSON.stringify(draft.value) !== JSON.stringify(saved.value)
);
const canSave = computed(
  () =>
    loaded.value &&
    dirty.value &&
    !busy.value &&
    !readingAny.value &&
    !adding.value &&
    !uncertain.value &&
    (!draft.value?.enabled || !!draft.value.enabled_sources.length) &&
    !!draft.value?.operators.every(row => row.department_id)
);
const userMap = computed(
  () => new Map((saved.value?.users || []).map(u => [u.id, u]))
);
const groups = computed(() => {
  const used = new Set(draft.value?.operators.map(o => o.user_id));
  const result = new Map<string, ApprovalSettings["users"]>();
  for (const user of saved.value?.users || []) {
    if (!user.active || used.has(user.id)) continue;
    const list = result.get(user.department) || [];
    list.push(user);
    result.set(user.department, list);
  }
  return [...result].map(([name, users]) => ({ name, users }));
});
const departmentGroups = computed(() => {
  const result = new Map<number, { id: number; name: string; count: number }>();
  for (const { users } of groups.value) {
    for (const user of users) {
      for (const dep of user.departments) {
        const group = result.get(dep.id) || { ...dep, count: 0 };
        group.count++;
        result.set(dep.id, group);
      }
    }
  }
  return [...result.values()];
});
const pendingUsers = computed(() =>
  groups.value
    .flatMap(g => g.users)
    .filter(
      user =>
        selectedUsers.value.includes(user.id) ||
        user.departments.some(dep => selectedDepartments.value.includes(dep.id))
    )
);
function detail(e: any) {
  const value = e?.response?.data?.detail;
  if (Array.isArray(value)) return value.map(item => item.msg).join("；");
  return typeof value === "string" ? value : "操作未完成，请核对设置后重试";
}
function accept(value: ApprovalSettings) {
  saved.value = value;
  draft.value = structuredClone(value);
  loaded.value = true;
  uncertain.value = false;
  departments.value = {};
  departmentErrors.value = {};
  selectedUsers.value = [];
  selectedDepartments.value = [];
  addProgress.value = "";
}
async function load() {
  if (busy.value || readingAny.value || adding.value) return;
  loading.value = true;
  error.value = "";
  savedMessage.value = "";
  loaded.value = false;
  try {
    accept(await getApprovalSettings());
  } catch (e) {
    error.value = detail(e);
  } finally {
    loading.value = false;
  }
}
async function save() {
  if (!canSave.value || !draft.value) return;
  saving.value = true;
  error.value = "";
  savedMessage.value = "";
  const d = draft.value;
  try {
    accept(
      await saveApprovalSettings({
        version: d.version,
        enabled: d.enabled,
        enabled_sources: [...d.enabled_sources],
        direct_exports_enabled: directEnabled.value,
        operators: d.operators.map(
          ({ user_id, department_id, direct_allowed }) => ({
            user_id,
            department_id,
            direct_allowed
          })
        )
      })
    );
    savedMessage.value = "设置已保存并生效";
  } catch (e: any) {
    const status = e?.response?.status;
    uncertain.value = !status || status === 409 || status >= 500;
    error.value =
      detail(e) + (uncertain.value ? "；请先重新加载，核实当前生效设置。" : "");
  } finally {
    saving.value = false;
  }
}
async function readDepartments(row: ApprovalOperator) {
  if (reading.value[row.user_id] || busy.value) return;
  reading.value[row.user_id] = true;
  departmentErrors.value[row.user_id] = "";
  try {
    const choices = await getApprovalDepartments(row.user_id);
    departments.value[row.user_id] = choices;
    if (!row.department_id && choices.length === 1) {
      row.department_id = choices[0].id;
      row.department_name = choices[0].name;
    }
  } catch (e) {
    departmentErrors.value[row.user_id] = detail(e);
  } finally {
    reading.value[row.user_id] = false;
  }
}
function choices(row: ApprovalOperator) {
  const loadedChoices = departments.value[row.user_id] || [];
  if (!row.department_id || loadedChoices.some(d => d.id === row.department_id))
    return loadedChoices;
  return [
    { id: row.department_id, name: row.department_name || "原配置部门" },
    ...loadedChoices
  ];
}
async function add() {
  if (
    !draft.value ||
    !pendingUsers.value.length ||
    busy.value ||
    readingAny.value ||
    adding.value
  )
    return;
  const ids = pendingUsers.value.map(u => u.id);
  draft.value.operators.push(
    ...ids.map(user_id => ({
      user_id,
      department_id: "",
      department_name: "",
      direct_allowed: true
    }))
  );
  selectedUsers.value = [];
  selectedDepartments.value = [];
  adding.value = true;
  stopAdding = false;
  try {
    for (let i = 0; i < ids.length && !stopAdding; i++) {
      const row = draft.value.operators.find(o => o.user_id === ids[i]);
      if (!row) continue;
      addProgress.value = `正在读取飞书部门 ${i + 1} / ${ids.length}`;
      await readDepartments(row);
    }
    addProgress.value = stopAdding
      ? "已停止批量读取；未完成的人员可在表格中读取部门。"
      : `已添加 ${ids.length} 人，请核对飞书部门后保存。`;
  } finally {
    adding.value = false;
  }
}
function stopReading() {
  stopAdding = true;
}
onMounted(load);
onBeforeUnmount(stopReading);
</script>

<template>
  <div class="approval-settings">
    <PageHeader
      icon="ph/gear"
      title="发货审批设置"
      :subtitle="
        section === 'settings'
          ? '修改后点击“保存设置”生效'
          : '查看发货审批提交记录'
      "
    >
      <SegmentedControl
        v-model="section"
        aria-label="发货审批管理视图"
        :options="[
          {
            value: 'settings',
            label: '审批设置',
            disabled: busy || readingAny || adding
          },
          {
            value: 'records',
            label: '提交记录',
            disabled: busy || readingAny || adding
          }
        ]"
      />
      <el-button
        v-if="section === 'settings'"
        class="studio-ghost"
        :disabled="busy || readingAny || adding"
        @click="load"
        >重新加载</el-button
      >
      <el-button
        v-if="section === 'settings'"
        class="studio-primary"
        :loading="saving"
        :disabled="!canSave"
        @click="save"
        >保存设置</el-button
      >
    </PageHeader>

    <NoticeBar
      v-if="error && section === 'settings'"
      tone="danger"
      :title="error"
    />
    <div
      v-if="saved"
      v-show="section === 'settings'"
      class="saved-state"
      aria-live="polite"
    >
      <StatusBadge
        :tone="uncertain ? 'warning' : saved.enabled ? 'success' : 'neutral'"
        >{{ uncertain ? "保存结果待核实" : enabledSummary(saved) }}</StatusBadge
      >
      <span>{{
        uncertain
          ? "请重新加载，核实当前生效设置后继续"
          : dirty
            ? "下方修改尚未保存，当前生效范围不变"
            : savedMessage || "当前显示已生效设置"
      }}</span>
      <span v-if="saved.updated_by" class="last-edit"
        >最近保存：{{ saved.updated_by }} ·
        {{ saved.updated_at?.replace("T", " ").slice(0, 19) }}</span
      >
    </div>

    <div
      v-if="draft"
      v-show="section === 'settings'"
      :inert="busy || !loaded || uncertain"
      class="settings-body"
      :aria-busy="busy"
    >
      <SectionCard
        title="发货审批总开关"
        subtitle="开关与页面勾选需保存才生效，下载始终保留"
        variant="strong"
      >
        <template #extra>
          <el-switch
            v-model="draft.enabled"
            aria-label="发货审批总开关"
            active-text="开启"
            inactive-text="关闭"
            inline-prompt
            :width="64"
          />
        </template>
        <div class="approval-scope">
          <strong id="approval-pages-label">允许提交审批的页面</strong>
          <el-checkbox-group
            v-model="draft.enabled_sources"
            aria-labelledby="approval-pages-label"
            class="entry-options"
          >
            <el-checkbox
              v-for="entry in entryOptions"
              :key="entry.value"
              :value="entry.value"
            >
              {{ entry.label }}
            </el-checkbox>
          </el-checkbox-group>
          <p aria-live="polite">
            {{
              !draft.enabled
                ? dirty
                  ? "保存后，所有页面停止提交审批；当前仍按上方已保存设置执行。"
                  : "总开关已关闭，勾选的页面也不能提交；开启并保存后才生效。"
                : draft.enabled_sources.length
                  ? "保存后，只有勾选的页面可以提交审批；未勾选的页面保留下载。"
                  : "请至少勾选一个页面，才能保存开启设置。"
            }}
          </p>
        </div>
        <div class="workflow">
          <span>审批流程</span
          ><strong>{{ draft.approval_name || "未配置" }}</strong
          ><span>飞书审批单上的发起人为点击提交的员工本人</span>
        </div>
      </SectionCard>

      <SectionCard
        title="提交人员"
        subtitle="三个直出页面使用下方名单；备货跟踪沿用原权限"
        flush
      >
        <div class="people-toolbar">
          <label class="people-field">
            <span>按部门批量添加</span>
            <el-select
              v-model="selectedDepartments"
              multiple
              filterable
              collapse-tags
              collapse-tags-tooltip
              placeholder="选择部门，可多选"
              aria-label="选择部门"
              :disabled="adding"
            >
              <el-option
                v-for="dep in departmentGroups"
                :key="dep.id"
                :label="`${dep.name}（${dep.count} 人可添加）`"
                :value="dep.id"
              />
            </el-select>
          </label>
          <label class="people-field">
            <span>按员工添加</span>
            <el-select
              v-model="selectedUsers"
              multiple
              filterable
              collapse-tags
              collapse-tags-tooltip
              placeholder="选择员工，可多选"
              aria-label="选择员工"
              :disabled="adding"
            >
              <el-option-group
                v-for="group in groups"
                :key="group.name"
                :label="`${group.name} (${group.users.length})`"
              >
                <el-option
                  v-for="user in group.users"
                  :key="user.id"
                  :label="user.name"
                  :value="user.id"
                />
              </el-option-group>
            </el-select>
          </label>
          <el-button
            class="studio-ghost"
            :loading="adding"
            :disabled="!pendingUsers.length || readingAny"
            @click="add"
            >{{
              pendingUsers.length
                ? `添加所选 ${pendingUsers.length} 人`
                : "添加所选人员"
            }}</el-button
          >
        </div>
        <div class="people-help help" aria-live="polite">
          <span>{{
            addProgress ||
            "按部门添加现有成员，重复和停用账号自动跳过；后续新成员需另行添加。"
          }}</span>
          <el-button v-if="adding" text @click="stopReading"
            >停止读取</el-button
          >
        </div>
        <el-table
          :data="draft.operators"
          row-key="user_id"
          class="studio-table"
          max-height="360"
        >
          <el-table-column label="员工" width="200">
            <template #default="{ row }">
              <strong>{{
                userMap.get(row.user_id)?.name || `原账号 #${row.user_id}`
              }}</strong>
              <p class="person-caption">
                {{ userMap.get(row.user_id)?.department || "账号已不存在"
                }}<span v-if="!userMap.get(row.user_id)?.active">
                  · 已停用</span
                >
              </p>
            </template>
          </el-table-column>
          <el-table-column label="飞书发起部门" width="360">
            <template #default="{ row }">
              <div class="department-field">
                <el-select
                  v-model="row.department_id"
                  :loading="reading[row.user_id]"
                  :aria-label="`${userMap.get(row.user_id)?.name || '员工'}的飞书部门`"
                  placeholder="先读取本人飞书部门"
                  @change="
                    row.department_name =
                      choices(row).find(d => d.id === row.department_id)
                        ?.name || ''
                  "
                >
                  <el-option
                    v-for="dep in choices(row)"
                    :key="dep.id"
                    :label="dep.name"
                    :value="dep.id"
                  />
                </el-select>
                <el-button
                  text
                  :loading="reading[row.user_id]"
                  :disabled="adding || !userMap.get(row.user_id)?.active"
                  @click="readDepartments(row)"
                  >读取部门</el-button
                >
              </div>
              <p
                v-if="departmentErrors[row.user_id]"
                class="field-error"
                role="alert"
              >
                {{ departmentErrors[row.user_id] }}
              </p>
            </template>
          </el-table-column>
          <el-table-column label="允许提交" min-width="200">
            <template #default="{ row }"
              ><el-checkbox
                v-model="row.direct_allowed"
                :disabled="
                  !row.department_id || !userMap.get(row.user_id)?.active
                "
                :aria-label="`允许${userMap.get(row.user_id)?.name || '员工'}直出提交`"
                >允许提交</el-checkbox
              ></template
            >
          </el-table-column>
          <el-table-column
            label="操作"
            width="85"
            align="left"
            header-align="left"
            class-name="actions-column"
          >
            <template #default="{ row }"
              ><el-button
                text
                :disabled="adding || reading[row.user_id]"
                @click="
                  draft.operators = draft.operators.filter(
                    o => o.user_id !== row.user_id
                  )
                "
                >移除</el-button
              ></template
            >
          </el-table-column>
          <template #empty
            ><EmptyState
              title="尚未配置提交人员"
              description="按部门或员工批量添加，核对飞书发起部门后保存。"
          /></template>
        </el-table>
        <template #footer
          ><span class="help"
            >部门设置也供备货跟踪使用；移除人员会同时移除其部门配置。菜单与店铺权限仍按原授权执行。</span
          ></template
        >
      </SectionCard>
      <NoticeBar
        tone="info"
        title="保存设置不会发起审批"
        description="开放后，员工仍需在具体发货计划中预览、核对并确认提交，才会上传附件和创建审批。"
      />
    </div>
    <SectionCard v-else v-show="section === 'settings'"
      ><EmptyState
        :title="loading ? '正在读取审批设置' : '审批设置未加载'"
        description="读取成功后才能编辑和保存。"
    /></SectionCard>
    <SubmissionRecords v-if="visitedRecords" v-show="section === 'records'" />
  </div>
</template>

<style scoped lang="scss">
.approval-settings,
.settings-body {
  display: grid;
  gap: 16px;
  min-width: 0;
}
.approval-settings {
  box-sizing: border-box;
  width: 100%;
  max-width: 1120px;
  margin-inline: auto;
  padding: 16px;
  font-size: var(--text-base);
  color: var(--ink-body);
}
.saved-state,
.workflow,
.people-toolbar,
.department-field {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}
.saved-state,
.help,
.person-caption,
.workflow,
.approval-scope p {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
.last-edit {
  margin-left: auto;
}
.approval-scope {
  display: grid;
  justify-items: start;
  gap: 8px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--line);
}
.approval-scope p {
  margin: 0;
  line-height: 1.6;
}
.person-caption,
.field-error {
  margin: 6px 0 0;
  line-height: 1.6;
}
.workflow {
  padding-top: 16px;
}
.workflow strong {
  color: var(--ink-body);
}
.people-toolbar {
  align-items: flex-end;
  padding: 16px 16px 8px;
}
.people-field {
  display: grid;
  gap: 8px;
  width: 280px;
  max-width: 100%;
  font-size: var(--text-reading);
}
.people-help {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 0 16px 12px;
}
.entry-options {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 28px;
}
.entry-options :deep(.el-checkbox) {
  margin-right: 0;
}
.entry-options :deep(.el-checkbox__label) {
  font-size: var(--text-reading);
}
.department-field {
  flex-wrap: nowrap;
  gap: 6px;
}
.department-field .el-select {
  width: 240px;
  max-width: 100%;
  flex: 0 0 auto;
}
.department-field .el-button {
  flex-shrink: 0;
  color: var(--ink-muted);
}
.field-error {
  color: var(--danger-ink);
  font-size: var(--text-reading);
}
:deep(.el-table__empty-text) {
  width: 100%;
  line-height: normal;
}
:deep(.el-table .el-button.is-text) {
  color: var(--ink-muted);
}
:deep(.actions-column .el-button.is-text) {
  padding-inline: 0;
  border: 0;
}
:deep(.el-input__inner),
:deep(.el-select__selected-item) {
  font-size: var(--text-base);
}
@media (max-width: 640px) {
  .approval-settings {
    padding: 12px;
  }
  .last-edit {
    width: 100%;
    margin-left: 0;
  }
}
</style>
