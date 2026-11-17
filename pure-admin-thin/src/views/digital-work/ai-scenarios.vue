<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { onBeforeRouteLeave, useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  listScenarios,
  initializeScenario,
  saveScenarioStep,
  confirmScenarioStep,
  scenarioHistory,
  downloadScenarioDocument,
  type AiScenario,
  type ScenarioList,
  type ReviewRecord,
  type ReviewRole,
  type Outcome
} from "@/api/ai-scenarios";
import { errorText } from "./constants";

defineOptions({ name: "AiScenarioReviews" });
const router = useRouter();
const route = useRoute();
const data = ref<ScenarioList | null>(null);
const code = ref(
  typeof route.query.scene === "string" ? route.query.scene : "S02"
);
const stepIndex = ref(0);
const loading = ref(false),
  busy = ref(false),
  error = ref("");
const answers = ref<Record<string, string>>({});
const role = ref<ReviewRole>("business");
const outcome = ref<Outcome>("approved");
const note = ref(""),
  attested = ref(false);
const historyOpen = ref(false),
  historyLoading = ref(false);
const historyError = ref("");
const history = ref<ReviewRecord[]>([]);
const scene = computed(() =>
  data.value?.items.find(x => x.code === code.value)
);
const step = computed(() => scene.value?.steps[stepIndex.value]);
const dirty = computed(
  () =>
    !!step.value &&
    JSON.stringify(answers.value) !== JSON.stringify(step.value.answers)
);
const mySigners = computed(
  () => step.value?.required.filter(x => x.id === data.value?.user_id) || []
);
const roleLabels = {
  business: "业务Owner",
  finance: "财务规则",
  technical: "技术Owner"
};
const outcomeLabels: Record<string, string> = {
  approved: "通过",
  conditional: "有条件 · 待补充",
  returned: "退回修改",
  pending: "待确认",
  revised: "修订文档",
  created: "建立草案"
};
const canConfirm = computed(
  () =>
    step.value?.unlocked &&
    mySigners.value.length &&
    !dirty.value &&
    !busy.value &&
    !loading.value
);
function resetForm() {
  answers.value = { ...(step.value?.answers || {}) };
  role.value = mySigners.value[0]?.role || "business";
  note.value = "";
  attested.value = false;
  outcome.value = "approved";
}
async function leaveDraft() {
  if (!dirty.value && !note.value.trim()) return true;
  try {
    await ElMessageBox.confirm(
      "有尚未保存的资料或确认意见，离开后将丢弃。",
      "离开当前步骤",
      {
        confirmButtonText: "丢弃并离开",
        cancelButtonText: "继续填写",
        type: "warning"
      }
    );
    return true;
  } catch {
    return false;
  }
}
async function load(force = false) {
  if (!force && !(await leaveDraft())) return;
  loading.value = true;
  error.value = "";
  try {
    data.value = await listScenarios();
    if (!scene.value) code.value = data.value.items[0]?.code || "";
    resetForm();
  } catch (e) {
    error.value = errorText(e);
  } finally {
    loading.value = false;
  }
}
async function chooseScene(value: string) {
  if (busy.value || loading.value || !(await leaveDraft())) return;
  code.value = value;
  stepIndex.value = Math.max(0, Math.min(scene.value?.completed_steps || 0, 4));
  resetForm();
  void router.replace({ query: { ...route.query, scene: value } });
}
async function chooseStep(value: number) {
  if (busy.value || loading.value || !(await leaveDraft())) return;
  stepIndex.value = value;
  resetForm();
}
function replaceScene(value: AiScenario) {
  if (data.value)
    data.value.items = data.value.items.map(x =>
      x.code === value.code ? value : x
    );
  resetForm();
}
async function initialize() {
  if (!scene.value || busy.value) return;
  busy.value = true;
  try {
    replaceScene(await initializeScenario(code.value));
    ElMessage.success("草案已建立，请由各Owner本人逐步确认");
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    busy.value = false;
  }
}
async function save() {
  if (!scene.value?.version || !step.value || busy.value || !dirty.value)
    return;
  const reviewed =
    step.value.required.some(x => x.outcome !== "pending") ||
    scene.value.completed_steps >= step.value.id;
  if (reviewed) {
    try {
      await ElMessageBox.confirm(
        "保存会使本步骤及后续步骤的旧确认失效，历史记录继续保留。",
        "修订文档",
        { confirmButtonText: "修订并重新确认", cancelButtonText: "取消" }
      );
    } catch {
      return;
    }
  }
  busy.value = true;
  try {
    replaceScene(
      await saveScenarioStep(code.value, step.value.id, {
        version: scene.value.version,
        answers: answers.value
      })
    );
    ElMessage.success("资料已保存；相关步骤需按新版本确认");
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    busy.value = false;
  }
}
async function confirm() {
  if (!scene.value?.version || !step.value || !canConfirm.value) return;
  if (!attested.value || note.value.trim().length < 5) {
    ElMessage.warning("请填写至少5字的依据或意见，并勾选本人确认");
    return;
  }
  busy.value = true;
  try {
    replaceScene(
      await confirmScenarioStep(code.value, step.value.id, {
        version: scene.value.version,
        role: role.value,
        outcome: outcome.value,
        note: note.value.trim(),
        attested: true
      })
    );
    ElMessage.success("本人确认已记录；可在下方查看其他角色的确认状态");
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    busy.value = false;
  }
}
async function showHistory() {
  historyOpen.value = true;
  historyLoading.value = true;
  historyError.value = "";
  history.value = [];
  try {
    history.value = await scenarioHistory(code.value);
  } catch (e) {
    historyError.value = errorText(e);
  } finally {
    historyLoading.value = false;
  }
}
async function download() {
  if (!step.value || busy.value || dirty.value) return;
  busy.value = true;
  try {
    const content = await downloadScenarioDocument(code.value, step.value.id);
    const url = URL.createObjectURL(
      new Blob([content], { type: "text/markdown;charset=utf-8" })
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = `${code.value}-第${step.value.id}步-v${step.value.revision}.md`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    busy.value = false;
  }
}
function formatDate(value: string | null) {
  return value
    ? new Date(value).toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false
      })
    : "尚未确认";
}
onBeforeRouteLeave(() => (busy.value ? false : leaveDraft()));
onMounted(() => load(true));
</script>

<template>
  <div class="ai-review-page">
    <PageHeader
      title="AI场景五步确认"
      subtitle="逐步补齐依据，由对应Owner本人确认，保留每次修订与判断"
    >
      <el-button
        class="studio-ghost"
        :disabled="busy || loading"
        @click="router.push('/digital-work/index')"
        >返回工作台</el-button
      >
      <el-button
        class="studio-ghost"
        :disabled="busy || loading"
        @click="load()"
        >刷新</el-button
      >
    </PageHeader>
    <NoticeBar
      tone="info"
      title="当前用于场景确认，AI自动评论尚未开启"
      description="完成五步仅形成确认记录，正式审批、试点准入及发布仍按原流程执行。请勿填写密码、API密钥或完整卡号。"
    />
    <EmptyState v-if="error" title="场景加载失败" :description="error"
      ><el-button @click="load()">重新加载</el-button></EmptyState
    >
    <div v-else-if="loading && !data" aria-live="polite" class="loading-text">
      正在读取确认工作台…
    </div>
    <EmptyState
      v-else-if="data && !data.items.length"
      title="尚无分配给你的场景"
      description="请联系管理员建立场景并核对Owner账号及数字化工作台权限。"
    />
    <div
      v-else-if="data && scene"
      class="workspace"
      :inert="loading || undefined"
    >
      <SectionCard title="待确认场景" subtitle="按场景独立推进" flush>
        <nav aria-label="选择AI场景" class="scene-nav">
          <button
            v-for="item in data.items"
            :key="item.code"
            type="button"
            :class="{ active: item.code === code }"
            :aria-current="item.code === code ? 'page' : undefined"
            :disabled="busy"
            @click="chooseScene(item.code)"
          >
            <strong>{{ item.title }}</strong>
            <span
              >历史 {{ item.count }} 条 ·
              {{
                item.version
                  ? `${item.completed_steps}/5步通过`
                  : "尚未建立草案"
              }}</span
            >
          </button>
        </nav>
        <div class="scene-facts">
          <span>历史依据</span>
          <p>{{ scene.evidence.join("、") }}</p>
          <span>重点风险</span>
          <p>{{ scene.risk }}</p>
        </div>
      </SectionCard>
      <div class="main-flow">
        <SectionCard
          :title="scene.title"
          :subtitle="`${scene.completed_steps}/5 步全部通过 · 各角色分别确认`"
        >
          <template #extra
            ><StatusBadge tone="warning">{{
              scene.completed_steps === 5
                ? "已完成确认 · 未启用"
                : "待Owner确认"
            }}</StatusBadge></template
          >
          <div v-if="!scene.version" class="setup">
            <p>{{ scene.problem }}</p>
            <p>
              建立后将绑定业务Owner演示人员049、演示人员018，财务规则演示人员033，技术Owner演示人员049。演示人员001的替补范围另行确认，不授予代签。
            </p>
            <el-button
              v-if="data.can_initialize"
              type="primary"
              class="studio-primary"
              :loading="busy"
              @click="initialize"
              >建立本场景确认草案</el-button
            >
          </div>
          <template v-else>
            <nav class="step-nav" aria-label="五步确认进度">
              <button
                v-for="(item, index) in scene.steps"
                :key="item.id"
                type="button"
                :class="{ active: index === stepIndex }"
                :aria-current="index === stepIndex ? 'step' : undefined"
                :disabled="busy"
                @click="chooseStep(index)"
              >
                <span class="step-number">{{ item.id }}</span
                ><strong>{{ item.title }}</strong
                ><span>{{
                  item.complete
                    ? "已通过"
                    : item.unlocked
                      ? "待确认"
                      : "等待前置确认"
                }}</span>
              </button>
            </nav>
            <div v-if="step" class="step-content">
              <div class="step-title">
                <h2>第{{ step.id }}步 · {{ step.title }}</h2>
                <span>文档 v{{ step.revision }}</span>
              </div>
              <p v-if="!step.unlocked" class="muted">
                可以先补资料；须前置步骤全部通过后，才能记录本步确认。
              </p>
              <el-form
                label-position="top"
                :disabled="busy || !scene.can_edit"
                class="review-form"
              >
                <el-form-item
                  v-for="[key, label] in step.fields"
                  :key="key"
                  :label="label"
                  :for="`answer-${key}`"
                >
                  <el-input
                    :id="`answer-${key}`"
                    v-model="answers[key]"
                    type="textarea"
                    :autosize="{ minRows: 2, maxRows: 9 }"
                    :maxlength="6000"
                    :aria-label="label"
                    placeholder="请写明已核对的事实、依据和仍待解决的问题"
                  />
                </el-form-item>
              </el-form>
              <div class="document-actions">
                <span class="muted">{{
                  dirty
                    ? "有未保存修改；保存后重新确认相关步骤"
                    : "当前显示已保存版本"
                }}</span
                ><el-button :disabled="busy || dirty" @click="download"
                  >下载本步文档</el-button
                ><el-button
                  v-if="scene.can_edit"
                  class="studio-ghost"
                  :loading="busy"
                  :disabled="!dirty"
                  @click="save"
                  >保存资料</el-button
                >
              </div>
              <div class="signers">
                <h3>本版本需要谁确认</h3>
                <div
                  v-for="signer in step.required"
                  :key="`${signer.role}-${signer.id}`"
                  class="signer-row"
                >
                  <div>
                    <strong>{{ signer.name }} · {{ signer.role_label }}</strong>
                    <p v-if="signer.note">{{ signer.note }}</p>
                    <span>{{ formatDate(signer.confirmed_at) }}</span>
                  </div>
                  <StatusBadge
                    :tone="
                      signer.outcome === 'approved'
                        ? 'success'
                        : signer.outcome === 'returned'
                          ? 'danger'
                          : 'warning'
                    "
                    >{{ outcomeLabels[signer.outcome] }}</StatusBadge
                  >
                </div>
              </div>
              <div class="decision">
                <h3>我的确认</h3>
                <p v-if="!mySigners.length" class="muted">
                  当前步骤没有分配给你的确认角色；管理员也不能代签。
                </p>
                <p v-else-if="!step.unlocked" class="muted">
                  等待前置步骤全部通过。
                </p>
                <el-form
                  v-else
                  label-position="top"
                  :disabled="!canConfirm"
                  @submit.prevent="confirm"
                >
                  <p v-if="mySigners.length > 1" class="muted">
                    你在本步承担多个角色，请切换角色分别记录确认。
                  </p>
                  <div class="decision-options">
                    <el-form-item label="以哪个角色确认"
                      ><el-select v-model="role" aria-label="确认角色"
                        ><el-option
                          v-for="item in mySigners"
                          :key="item.role"
                          :label="roleLabels[item.role]"
                          :value="item.role" /></el-select></el-form-item
                    ><el-form-item label="本次结论"
                      ><el-select v-model="outcome" aria-label="确认结论"
                        ><el-option label="通过" value="approved" /><el-option
                          label="有条件 · 待补充（不推进下一步）"
                          value="conditional" /><el-option
                          label="退回修改"
                          value="returned" /></el-select
                    ></el-form-item>
                  </div>
                  <el-form-item label="依据、修改要求或保留意见"
                    ><el-input
                      v-model="note"
                      type="textarea"
                      :rows="3"
                      maxlength="3000"
                      aria-label="确认依据与意见"
                      placeholder="至少5字；写明核对依据，有条件或退回请写清要补什么"
                  /></el-form-item>
                  <el-checkbox v-model="attested"
                    >我是{{
                      data.user_name
                    }}，已核对本版本资料，以本人角色记录上述结论。</el-checkbox
                  >
                  <div class="decision-submit">
                    <span class="muted">有条件通过不视为已具备推进条件。</span
                    ><el-button
                      type="primary"
                      class="studio-primary"
                      native-type="submit"
                      :loading="busy"
                      :disabled="
                        !canConfirm || !attested || note.trim().length < 5
                      "
                      >记录本人确认</el-button
                    >
                  </div>
                </el-form>
              </div>
            </div>
          </template>
        </SectionCard>
        <div v-if="scene.version" class="history-action">
          <span>旧版本与确认始终保留，不因修订删除。</span
          ><el-button :disabled="busy" @click="showHistory"
            >查看修订与确认记录</el-button
          >
        </div>
      </div>
    </div>
    <el-drawer
      v-model="historyOpen"
      title="修订与确认记录 · 最近100条"
      class="studio-drawer"
      size="min(640px, 96vw)"
      append-to-body
    >
      <p v-if="historyLoading" aria-live="polite">正在读取记录…</p>
      <EmptyState
        v-else-if="historyError"
        title="记录读取失败"
        :description="historyError"
        ><el-button @click="showHistory">重试</el-button></EmptyState
      >
      <div v-for="item in history" :key="item.id" class="history-item">
        <strong
          >{{ item.actor_name }} ·
          {{ outcomeLabels[item.outcome] || item.outcome }}</strong
        >
        <p>
          {{ item.step ? `第${item.step}步 · v${item.revision}` : "建立场景"
          }}{{ item.role ? ` · ${roleLabels[item.role] || item.role}` : "" }} ·
          {{ formatDate(item.created_at) }}
        </p>
        <p>{{ item.note }}</p>
        <details>
          <summary>查看当时资料快照</summary>
          <pre>{{ JSON.stringify(item.snapshot, null, 2) }}</pre>
        </details>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
.ai-review-page {
  display: grid;
  gap: 16px;
  color: var(--ink-body);
  font-size: var(--text-base);
  font-family: var(--font-sans);
}
.workspace {
  display: grid;
  grid-template-columns: minmax(230px, 285px) minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}
.main-flow {
  min-width: 0;
  display: grid;
  gap: 14px;
}
.scene-nav,
.step-nav {
  display: grid;
}
.scene-nav button,
.step-nav button {
  border: 0;
  background: transparent;
  text-align: left;
  color: var(--ink-body);
  cursor: pointer;
  font: inherit;
  padding: 16px;
  display: grid;
  gap: 8px;
  border-bottom: 1px solid var(--line);
}
.scene-nav button:disabled,
.step-nav button:disabled {
  cursor: wait;
}
.scene-nav button:hover,
.step-nav button:hover {
  background: var(--surface-sunken);
}
.scene-nav button.active,
.step-nav button.active {
  background: var(--surface-sunken);
  box-shadow: inset 3px 0 var(--brand-600);
  color: var(--brand-ink);
}
.scene-nav span,
.step-nav button > span:last-child,
.scene-facts > span,
.muted,
.history-action,
.signer-row span,
.step-title > span,
.history-item > p {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.scene-facts {
  padding: 16px;
  overflow-wrap: anywhere;
}
.scene-facts p {
  line-height: 1.7;
  margin: 6px 0 16px;
}
.step-nav {
  grid-template-columns: repeat(5, minmax(0, 1fr));
  border-bottom: 1px solid var(--line);
}
.step-nav button {
  padding: 12px;
  border: 0;
}
.step-number {
  font-variant-numeric: tabular-nums;
  font-weight: 600;
}
.step-content {
  padding-top: 20px;
}
.step-title,
.document-actions,
.decision-submit,
.history-action,
.signer-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.step-title h2 {
  font-size: var(--text-md);
  color: var(--ink-strong);
  margin: 0;
}
.review-form {
  margin-top: 20px;
}
.review-form :deep(.el-form-item__label),
.decision :deep(.el-form-item__label) {
  color: var(--ink-body);
  font-size: var(--text-base);
}
.review-form :deep(.el-textarea__inner),
.decision :deep(.el-textarea__inner) {
  font-size: var(--text-base);
  line-height: 1.7;
}
.document-actions > span {
  margin-right: auto;
}
.signers,
.decision {
  margin-top: 24px;
  padding-top: 20px;
  border-top: 1px solid var(--line);
}
h3 {
  font-size: var(--text-md);
  color: var(--ink-strong);
  margin: 0 0 14px;
}
.signer-row {
  padding: 14px 0;
  border-bottom: 1px solid var(--line);
}
.signer-row > div {
  min-width: 0;
  flex: 1;
  display: grid;
  gap: 6px;
}
.signer-row p {
  margin: 6px 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.decision-options {
  display: grid;
  grid-template-columns: 1fr 1.4fr;
  gap: 16px;
}
.decision :deep(.el-checkbox) {
  white-space: normal;
  height: auto;
  align-items: flex-start;
}
.decision :deep(.el-checkbox__label) {
  white-space: normal;
  font-size: var(--text-reading);
  line-height: 1.7;
}
.decision-submit {
  margin-top: 16px;
}
.setup p {
  line-height: 1.8;
}
.history-item {
  border-bottom: 1px solid var(--line);
  padding: 16px 0;
  font-size: var(--text-base);
  overflow-wrap: anywhere;
}
.history-item pre {
  white-space: pre-wrap;
  font-family: var(--font-sans);
  font-size: var(--text-reading);
}
.history-item summary {
  cursor: pointer;
}
.loading-text {
  padding: 24px;
}
@media (max-width: 1000px) {
  .workspace {
    grid-template-columns: 1fr;
  }
  .scene-nav {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@media (max-width: 640px) {
  .scene-nav,
  .decision-options {
    grid-template-columns: 1fr;
  }
  .step-nav {
    grid-template-columns: 1fr;
  }
  .step-nav button {
    grid-template-columns: 20px 1fr auto;
    align-items: center;
    min-height: 44px;
  }
  .document-actions {
    align-items: stretch;
  }
  .decision-submit .el-button {
    width: 100%;
  }
}
</style>
