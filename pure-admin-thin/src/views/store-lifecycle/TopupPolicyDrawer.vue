<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import {
  getTopupPolicy,
  getTopupDepartments,
  saveTopupPolicy,
  type FeishuDeptOption,
  type TopupPolicy
} from "@/api/store-lifecycle";
import { errorText } from "./shared";

const emit = defineEmits<{ close: []; saved: [] }>();
const policy = ref<TopupPolicy>();
const director = ref<number>();
let nextKey = 0;
const rows = ref<{ key: number; portalId?: number; nativeId: string }[]>([]);
const loading = ref(false);
const saving = ref(false);
const error = ref("");
const directory = ref<FeishuDeptOption[]>([]);
const directoryLoaded = ref(false);
const directoryBusy = ref(false);
const directoryError = ref("");
const busy = computed(() => loading.value || saving.value);

async function load() {
  loading.value = true;
  error.value = "";
  try {
    const data = await getTopupPolicy();
    policy.value = data;
    director.value = data.director_user_id ?? undefined;
    rows.value = data.departments.map(r => ({
      key: ++nextKey,
      portalId: r.portal_id,
      nativeId: r.native_id
    }));
    if (!directoryLoaded.value)
      directory.value = data.departments.map(r => ({
        native_id: r.native_id,
        name: r.name,
        parent_id: null
      }));
  } catch (e) {
    error.value = errorText(e);
  } finally {
    loading.value = false;
  }
}

async function loadDirectory() {
  if (directoryLoaded.value || directoryBusy.value) return;
  directoryBusy.value = true;
  directoryError.value = "";
  try {
    const items: FeishuDeptOption[] = [];
    const tokens = new Set<string>();
    let token: string | undefined;
    do {
      const result = await getTopupDepartments(token);
      items.push(...result.items);
      token = result.next || undefined;
      if (token && tokens.has(token))
        throw new Error("飞书部门分页未完成，请重试");
      if (token) tokens.add(token);
    } while (token);
    directory.value = items;
    directoryLoaded.value = true;
  } catch (e) {
    directoryError.value = errorText(e);
  } finally {
    directoryBusy.value = false;
  }
}

function labels<T extends string | number>(
  items: { id: T; parent_id: T | null; name: string }[]
) {
  const byId = new Map(items.map(x => [x.id, x]));
  return items.map(item => {
    const parts = [item.name];
    const seen = new Set([item.id]);
    let parent = item.parent_id;
    while (parent != null && byId.has(parent) && !seen.has(parent)) {
      const row = byId.get(parent)!;
      parts.unshift(row.name);
      seen.add(parent);
      parent = row.parent_id;
    }
    return { id: item.id, label: parts.join(" / ") };
  });
}
const teams = computed(() => labels(policy.value?.teams || []));
const nativeTeams = computed(() =>
  labels(directory.value.map(d => ({ ...d, id: d.native_id })))
);
function heads(id?: number) {
  return (
    policy.value?.teams.find(t => t.id === id)?.heads.join("、") ||
    "尚未指定，请到部门管理维护组长"
  );
}
async function save() {
  if (!policy.value || busy.value) return;
  error.value = "";
  if (
    rows.value.some(r => !r.portalId || !r.nativeId) ||
    (rows.value.length && !director.value)
  ) {
    error.value = "请选好总经理审批人，并补全每一行的门户部门与飞书发起部门。";
    return;
  }
  if (!rows.value.length || !policy.value.version) {
    const message = rows.value.length
      ? "保存后所选部门立即使用门户规则，未开通部门只可保留充值草稿。"
      : "当前没有选中部门。保存后，所有员工暂停发起新的充值审批。";
    try {
      await ElMessageBox.confirm(message, "确认审批范围", {
        confirmButtonText: "确认保存",
        cancelButtonText: "继续编辑"
      });
    } catch {
      return;
    }
  }
  saving.value = true;
  try {
    await saveTopupPolicy({
      version: policy.value.version,
      director_user_id: director.value ?? null,
      departments: rows.value.map(r => ({
        portal_id: r.portalId!,
        native_id: r.nativeId
      }))
    });
    ElMessage.success("充值审批设置已生效");
    emit("saved");
    emit("close");
  } catch (e) {
    error.value = errorText(e);
  } finally {
    saving.value = false;
  }
}
onMounted(load);
</script>

<template>
  <el-drawer
    :model-value="true"
    title="充值审批设置"
    class="studio-drawer"
    size="min(680px, calc(100vw - 24px))"
    :close-on-click-modal="false"
    :close-on-press-escape="!saving"
    :show-close="!saving"
    @close="emit('close')"
  >
    <div v-loading="loading" class="store-lifecycle sl-stack">
      <p>
        为需要充值的部门设置一次。组员选择本部门组长审批，组长提交时由总经理审批。
      </p>
      <NoticeBar
        v-if="error"
        tone="danger"
        title="设置未保存"
        :description="error"
      />
      <template v-if="policy">
        <el-form label-position="top" :disabled="busy" @submit.prevent>
          <el-form-item label="总经理审批人">
            <el-select
              v-model="director"
              filterable
              clearable
              placeholder="搜索并选择在职员工"
              aria-label="总经理审批人"
            >
              <el-option
                v-for="p in policy.people"
                :key="p.id"
                :value="p.id"
                :label="`${p.name} · #${p.id}`"
              />
            </el-select>
          </el-form-item>
          <h3>开通部门</h3>
          <p v-if="!rows.length">
            尚未选择部门。添加后，该部门已有成员和新成员都可以使用同一规则。
          </p>
          <div v-for="(row, i) in rows" :key="row.key" class="policy-row">
            <div class="policy-row-title">
              <strong>部门 {{ i + 1 }}</strong>
              <el-button
                class="studio-ghost"
                :aria-label="`移除部门 ${i + 1}`"
                @click="rows.splice(i, 1)"
                >移除</el-button
              >
            </div>
            <div class="sl-form-grid">
              <el-form-item label="门户部门">
                <el-select
                  v-model="row.portalId"
                  filterable
                  placeholder="选择门户部门"
                  :aria-label="`门户部门 ${i + 1}`"
                >
                  <el-option
                    v-for="t in teams"
                    :key="t.id"
                    :value="t.id"
                    :label="t.label"
                    :disabled="rows.some(r => r !== row && r.portalId === t.id)"
                  />
                </el-select>
              </el-form-item>
              <el-form-item label="飞书发起部门">
                <el-select
                  v-model="row.nativeId"
                  filterable
                  placeholder="选择飞书部门"
                  :aria-label="`飞书发起部门 ${i + 1}`"
                  :loading="directoryBusy"
                  @visible-change="shown => shown && loadDirectory()"
                >
                  <el-option
                    v-for="d in nativeTeams"
                    :key="d.id"
                    :label="d.label"
                    :value="d.id"
                  />
                </el-select>
              </el-form-item>
            </div>
            <p v-if="row.portalId">本部门组长　{{ heads(row.portalId) }}</p>
          </div>
          <el-button
            class="studio-ghost"
            @click="rows.push({ key: ++nextKey, nativeId: '' })"
            >添加部门</el-button
          >
        </el-form>
        <NoticeBar
          v-if="directoryError"
          tone="warning"
          title="飞书部门暂时无法读取"
          :description="directoryError"
        />
        <el-button
          v-if="directoryError"
          class="studio-ghost"
          :loading="directoryBusy"
          @click="loadDirectory"
          >重试读取飞书部门</el-button
        >
      </template>
    </div>
    <template #footer
      ><div class="sl-actions">
        <el-button
          v-if="error"
          class="studio-ghost"
          :disabled="busy"
          @click="load"
          >重新读取设置</el-button
        >
        <el-button
          class="studio-ghost"
          :disabled="saving"
          @click="emit('close')"
          >取消</el-button
        >
        <el-button
          class="studio-primary"
          :loading="saving"
          :disabled="!policy || busy"
          @click="save"
          >保存设置</el-button
        >
      </div></template
    >
  </el-drawer>
</template>

<style scoped>
.policy-row {
  padding: 12px 0;
  border-top: 1px solid var(--portal-divider);
}
.policy-row-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.policy-row p {
  margin: 0;
  color: var(--ink-muted);
}
</style>
