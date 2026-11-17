<script setup lang="ts">
import {
  ref,
  computed,
  onMounted,
  onBeforeUnmount,
  watch,
  nextTick
} from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  examApi,
  loadSession,
  clearSession,
  type QuestionView
} from "@/api/exam";

defineOptions({ name: "ExamTake" });

const route = useRoute();
const router = useRouter();

const attemptId = Number(route.params.id);
const sess = loadSession();

const loading = ref(true);
const submitting = ref(false);
const candidateName = ref("");
const totalScore = ref(100);
const questions = ref<QuestionView[]>([]);
type AnswerState = {
  answer_key: string | null;
  answer_text: string | null;
  answer_keys?: string[] | null;
  answer_blanks?: string[] | null;
};
const answers = ref<Record<number, AnswerState>>({});
const currentIndex = ref(0);
const deadline = ref<Date>(new Date());
const remainSeconds = ref(0);
const timerId = ref<any>(null);
const saveDebounce = ref<Record<number, any>>({});

// —— 反作弊状态 ——
const cheatingCount = ref(0);
const cheatingThreshold = ref(3);
const isCheating = ref(false);
const cheatingLockReason = ref<"" | "caught" | "already">(""); // already=续答时已被判
const lastLeaveAt = ref(0); // 防抖,避免极短抖动重复计数

// section 中文标签 — 从 /api/exam/start 或 resume 响应里取(后端 ExamSection 表权威)
// 兜底 hardcode:5 个 legacy section,防止 server 没返时仍能显示中文(老 attempt 兼容)
const SECTION_LABEL_FALLBACK: Record<string, string> = {
  verbal: "言语理解与表达",
  logic: "判断推理",
  quant: "数量关系",
  definition: "定义判断",
  data_analysis: "资料分析"
};
const sectionLabels = ref<Record<string, string>>({
  ...SECTION_LABEL_FALLBACK
});
function SECTION_LABEL(key: string): string {
  return sectionLabels.value[key] || SECTION_LABEL_FALLBACK[key] || key;
}

const currentQ = computed(() => questions.value[currentIndex.value]);
const totalCount = computed(() => questions.value.length);

// 统一判断某题是否已作答(单选/主观/多选/填空)
function isAnswered(a?: AnswerState): boolean {
  if (!a) return false;
  if (a.answer_key) return true;
  if (a.answer_text && a.answer_text.trim()) return true;
  if (a.answer_keys && a.answer_keys.length > 0) return true;
  if (a.answer_blanks && a.answer_blanks.some(x => x && x.trim())) return true;
  return false;
}

const answeredCount = computed(() => {
  let n = 0;
  for (const q of questions.value) {
    if (isAnswered(answers.value[q.id])) n++;
  }
  return n;
});

// 倒计时格式化
const remainDisplay = computed(() => {
  const total = Math.max(0, remainSeconds.value);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
});
const isUrgent = computed(
  () => remainSeconds.value > 0 && remainSeconds.value < 300
);

// ---------- init ----------
onMounted(async () => {
  if (!sess || sess.attempt_id !== attemptId) {
    ElMessage.error("找不到考试会话,请从入口重新开始");
    setTimeout(() => router.push("/exam/start"), 800);
    return;
  }
  try {
    const res = await examApi.resume(attemptId, sess.token);
    questions.value = res.questions;
    totalScore.value = res.total_score;
    deadline.value = new Date(res.deadline_at);
    answers.value = { ...res.saved_answers };
    // 合并 server 返的 section labels — 老 attempt 可能没这字段, 用 fallback 兜底
    if (res.section_labels) {
      sectionLabels.value = {
        ...SECTION_LABEL_FALLBACK,
        ...res.section_labels
      };
    }
    candidateName.value = ""; // resume 没返回姓名 — start 时自己存
    // —— 反作弊状态恢复 ——
    cheatingCount.value = res.cheating_count ?? 0;
    cheatingThreshold.value = res.cheating_threshold ?? 3;
    isCheating.value = !!res.is_cheating;
    if (isCheating.value) {
      cheatingLockReason.value = "already";
      // 后端已结算,直接显示蒙层 + 跳结果
      setTimeout(() => router.push(`/exam/result/${attemptId}`), 2400);
      return;
    }
    if ((res.status || "in_progress") !== "in_progress") {
      // 已交卷
      router.push(`/exam/result/${attemptId}`);
      return;
    }
    startTimer();
    bindAntiCheat();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "加载考试失败");
    setTimeout(() => router.push("/exam/start"), 1200);
    return;
  } finally {
    loading.value = false;
  }
});

onBeforeUnmount(() => {
  if (timerId.value) clearInterval(timerId.value);
  // 离开页面前刷一次未保存
  for (const t of Object.values(saveDebounce.value)) clearTimeout(t);
  unbindAntiCheat();
});

// ---------- 反作弊 ----------
function preventEvent(e: Event) {
  // 仅在考试未结束时阻止
  if (cheatingLockReason.value || submitting.value) return;
  e.preventDefault();
  e.stopPropagation();
}

async function reportLeave() {
  if (!sess) return;
  if (cheatingLockReason.value || submitting.value) return;
  if (document.visibilityState !== "hidden" && !document.hidden) return;

  const now = Date.now();
  if (now - lastLeaveAt.value < 800) return; // 防抖
  lastLeaveAt.value = now;

  try {
    const r = await examApi.reportCheating(attemptId, sess.token);
    cheatingCount.value = r.cheating_count;
    cheatingThreshold.value = r.cheating_threshold;
    isCheating.value = r.is_cheating;
    if (r.is_cheating) {
      cheatingLockReason.value = "caught";
      ElMessage.error(
        `已离开 ${r.cheating_count} 次,判定作弊,本次答题已强制结束`
      );
      // 取消计时 + 跳结果
      if (timerId.value) clearInterval(timerId.value);
      setTimeout(() => router.push(`/exam/result/${attemptId}`), 3000);
    } else {
      const left = Math.max(0, r.cheating_threshold - r.cheating_count);
      ElMessage.warning(
        `检测到你切换了页面(${r.cheating_count}/${r.cheating_threshold})。再切 ${left} 次将判定作弊`
      );
    }
  } catch (e) {
    console.warn("[exam] report cheating failed", e);
  }
}

function onVisibilityChange() {
  if (document.visibilityState === "hidden") reportLeave();
}
function onWindowBlur() {
  // 切到别的窗口/应用 visibilitychange 不一定触发,这里兜底
  // 但 blur 在弹出 alert / iframe 聚焦时也会误触发,故只在 hidden 后才记
  // —— 用 setTimeout 延后判断,避免 blur 在 alt-tab 后立刻 visibilitychange 重复算
  setTimeout(() => {
    if (document.hidden) reportLeave();
  }, 200);
}

function bindAntiCheat() {
  // 阻止复制 / 剪切 / 粘贴 / 右键 / 拖拽(selectstart 不全局阻止 — 会破 textarea 编辑)
  document.addEventListener("copy", preventEvent, true);
  document.addEventListener("cut", preventEvent, true);
  document.addEventListener("paste", preventEvent, true);
  document.addEventListener("contextmenu", preventEvent, true);
  document.addEventListener("dragstart", preventEvent, true);
  // 离开页面检测
  document.addEventListener("visibilitychange", onVisibilityChange);
  window.addEventListener("blur", onWindowBlur);
}

function unbindAntiCheat() {
  document.removeEventListener("copy", preventEvent, true);
  document.removeEventListener("cut", preventEvent, true);
  document.removeEventListener("paste", preventEvent, true);
  document.removeEventListener("contextmenu", preventEvent, true);
  document.removeEventListener("dragstart", preventEvent, true);
  document.removeEventListener("visibilitychange", onVisibilityChange);
  window.removeEventListener("blur", onWindowBlur);
}

function startTimer() {
  const tick = () => {
    const sec = Math.floor((deadline.value.getTime() - Date.now()) / 1000);
    remainSeconds.value = sec;
    if (sec <= 0) {
      clearInterval(timerId.value);
      autoSubmit();
    }
  };
  tick();
  timerId.value = setInterval(tick, 1000);
}

// ---------- 答题 ----------
function selectChoice(qid: number, key: string) {
  if (!answers.value[qid])
    answers.value[qid] = { answer_key: null, answer_text: null };
  answers.value[qid].answer_key = key;
  scheduleSave(qid);
}

function updateText(qid: number, text: string) {
  if (!answers.value[qid])
    answers.value[qid] = { answer_key: null, answer_text: null };
  answers.value[qid].answer_text = text;
  scheduleSave(qid);
}

function toggleMultiChoice(qid: number, key: string) {
  if (!answers.value[qid]) {
    answers.value[qid] = {
      answer_key: null,
      answer_text: null,
      answer_keys: []
    };
  }
  const a = answers.value[qid];
  const keys = a.answer_keys ? [...a.answer_keys] : [];
  const idx = keys.indexOf(key);
  if (idx >= 0) keys.splice(idx, 1);
  else keys.push(key);
  a.answer_keys = keys;
  scheduleSave(qid);
}

function updateBlank(qid: number, index: number, value: string) {
  if (!answers.value[qid]) {
    answers.value[qid] = {
      answer_key: null,
      answer_text: null,
      answer_blanks: []
    };
  }
  const a = answers.value[qid];
  const blanks = a.answer_blanks ? [...a.answer_blanks] : [];
  while (blanks.length <= index) blanks.push("");
  blanks[index] = value;
  a.answer_blanks = blanks;
  scheduleSave(qid);
}

function scheduleSave(qid: number) {
  if (saveDebounce.value[qid]) clearTimeout(saveDebounce.value[qid]);
  saveDebounce.value[qid] = setTimeout(() => doSave(qid), 600);
}

async function doSave(qid: number) {
  if (!sess) return;
  const a = answers.value[qid];
  if (!a) return;
  try {
    await examApi.saveAnswer(attemptId, sess.token, {
      question_id: qid,
      answer_key: a.answer_key ?? undefined,
      answer_text: a.answer_text ?? undefined,
      answer_keys: a.answer_keys ?? undefined,
      answer_blanks: a.answer_blanks ?? undefined
    });
  } catch (e) {
    // 静默 — 下次切题时 finally 还会重试
    console.warn("[exam] save failed", e);
  }
}

async function flushAllPending() {
  // 清掉所有 debounce + 立刻保存
  const pending = Object.keys(saveDebounce.value).map(k => Number(k));
  for (const qid of pending) {
    if (saveDebounce.value[qid]) {
      clearTimeout(saveDebounce.value[qid]);
      delete saveDebounce.value[qid];
      await doSave(qid);
    }
  }
}

// ---------- 导航 ----------
function gotoIndex(i: number) {
  if (i < 0 || i >= totalCount.value) return;
  currentIndex.value = i;
}

function prev() {
  gotoIndex(currentIndex.value - 1);
}
function next() {
  gotoIndex(currentIndex.value + 1);
}

// ---------- 提交 ----------
async function handleSubmit() {
  if (submitting.value) return;
  const unanswered = totalCount.value - answeredCount.value;
  let confirmText = "确定提交答卷吗?提交后无法修改。";
  if (unanswered > 0) confirmText = `还有 ${unanswered} 题未作答,确定提交?`;
  try {
    await ElMessageBox.confirm(confirmText, "交卷确认", {
      confirmButtonText: "提交",
      cancelButtonText: "继续答题",
      type: unanswered > 0 ? "warning" : "info"
    });
  } catch {
    return;
  }
  await actuallySubmit();
}

async function autoSubmit() {
  ElMessage.warning("时间到,自动交卷");
  await actuallySubmit(true);
}

async function actuallySubmit(silent = false) {
  if (!sess) return;
  submitting.value = true;
  try {
    await flushAllPending();
    await examApi.submit(attemptId, sess.token);
    router.push(`/exam/result/${attemptId}`);
  } catch (e: any) {
    if (!silent) ElMessage.error(e?.response?.data?.detail || "提交失败");
    submitting.value = false;
  }
}

// 阻止 F5 / 关闭误操作
function beforeUnload(e: BeforeUnloadEvent) {
  if (answeredCount.value > 0 && !submitting.value) {
    e.preventDefault();
    e.returnValue = "考试进行中,确定离开?";
    return e.returnValue;
  }
}
window.addEventListener("beforeunload", beforeUnload);
onBeforeUnmount(() => {
  window.removeEventListener("beforeunload", beforeUnload);
});

// 答题状态
function questionStatus(qid: number): "unanswered" | "answered" | "current" {
  const i = questions.value.findIndex(q => q.id === qid);
  if (i === currentIndex.value) return "current";
  if (isAnswered(answers.value[qid])) return "answered";
  return "unanswered";
}

// 当前题在 section 内的题号(显示用)
const currentDisplayNo = computed(() => currentIndex.value + 1);
</script>

<template>
  <div v-loading="loading" class="ex-take">
    <!-- 顶栏 sticky -->
    <header class="et-bar">
      <div class="bar-left">
        <div class="bar-eyebrow mono">EXAM · 跨境运营测试</div>
        <div class="bar-progress">
          <span class="prog-num mono">{{ answeredCount }}</span>
          <span class="prog-sep">/</span>
          <span class="prog-total mono">{{ totalCount }}</span>
          <span class="prog-lab">已答</span>
        </div>
      </div>

      <div class="bar-center">
        <div class="timer" :class="{ urgent: isUrgent }">
          <span class="timer-icon mono">⏱</span>
          <span class="timer-value mono">{{ remainDisplay }}</span>
        </div>
      </div>

      <div class="bar-right">
        <div
          v-if="cheatingCount > 0 && !isCheating"
          class="cheat-chip mono"
          :title="`已离开 ${cheatingCount} 次,达 ${cheatingThreshold} 次判定作弊`"
        >
          <span class="cc-dot" />
          切屏 {{ cheatingCount }}/{{ cheatingThreshold }}
        </div>
        <button class="btn-submit" :disabled="submitting" @click="handleSubmit">
          <span class="mono" style="margin-right: 6px">▶</span> 交卷
        </button>
      </div>
    </header>

    <!-- 反作弊蒙层(判定作弊后) -->
    <div v-if="cheatingLockReason" class="cheat-lock">
      <div class="cl-card">
        <div class="cl-eyebrow mono">EXAM · TERMINATED</div>
        <div class="cl-title">本次答题已强制结束</div>
        <p class="cl-body">
          <template v-if="cheatingLockReason === 'caught'">
            系统检测到你累计离开考试页面
            <strong>{{ cheatingCount }}</strong> 次(阈值
            {{ cheatingThreshold }} 次),依据答题规则已判定为作弊。
          </template>
          <template v-else> 该考试已被判定作弊并结算,无法继续作答。 </template>
        </p>
        <div class="cl-foot mono">即将跳转结果页…</div>
      </div>
    </div>

    <!-- 进度网格(题号导航) -->
    <section class="et-nav">
      <div class="nav-list">
        <button
          v-for="(q, i) in questions"
          :key="q.id"
          class="nav-cell mono"
          :class="{
            current: i === currentIndex,
            answered: questionStatus(q.id) === 'answered'
          }"
          :title="`${SECTION_LABEL(q.section)} · ${i + 1}`"
          @click="gotoIndex(i)"
        >
          {{ i + 1 }}
        </button>
      </div>
    </section>

    <!-- 题目主体 -->
    <main v-if="currentQ" class="et-main">
      <div class="q-card">
        <div class="q-meta mono">
          <span class="qm-section">{{ SECTION_LABEL(currentQ.section) }}</span>
          <span class="qm-sep">·</span>
          <span class="qm-no"
            >第 {{ currentDisplayNo }} / {{ totalCount }} 题</span
          >
          <span class="qm-sep">·</span>
          <span class="qm-score">{{ currentQ.score }} 分</span>
          <span v-if="currentQ.type === 'subjective'" class="qm-subjective"
            >主观题</span
          >
          <span
            v-else-if="currentQ.type === 'multi_choice'"
            class="qm-subjective"
            >多选题 · 可多选</span
          >
        </div>

        <div class="q-title">{{ currentQ.title }}</div>

        <img
          v-if="currentQ.title_image_url"
          :src="currentQ.title_image_url"
          class="q-image"
          alt="题图"
        />

        <!-- 客观题:radio -->
        <div
          v-if="currentQ.type === 'single_choice' && currentQ.options"
          class="q-options"
        >
          <button
            v-for="opt in currentQ.options"
            :key="opt.key"
            class="opt-btn"
            :class="{ selected: answers[currentQ.id]?.answer_key === opt.key }"
            type="button"
            @click="selectChoice(currentQ.id, opt.key)"
          >
            <span class="opt-key mono">{{ opt.key }}</span>
            <span class="opt-text">{{ opt.text || "(看上方题图)" }}</span>
          </button>
        </div>

        <!-- 客观题:多选 -->
        <div
          v-else-if="currentQ.type === 'multi_choice' && currentQ.options"
          class="q-options"
        >
          <button
            v-for="opt in currentQ.options"
            :key="opt.key"
            class="opt-btn"
            :class="{
              selected: answers[currentQ.id]?.answer_keys?.includes(opt.key)
            }"
            type="button"
            @click="toggleMultiChoice(currentQ.id, opt.key)"
          >
            <span class="opt-key mono">{{ opt.key }}</span>
            <span class="opt-text">{{ opt.text || "(看上方题图)" }}</span>
          </button>
        </div>

        <!-- 客观题:填空 -->
        <div v-else-if="currentQ.type === 'fill_blank'" class="q-blanks">
          <div
            v-for="i in currentQ.blanks_count || 1"
            :key="i"
            class="blank-row"
          >
            <span class="blank-no mono">{{ i }}</span>
            <input
              class="blank-input"
              type="text"
              :value="answers[currentQ.id]?.answer_blanks?.[i - 1] || ''"
              placeholder="请输入答案"
              @input="
                (e: any) => updateBlank(currentQ.id, i - 1, e.target.value)
              "
            />
          </div>
        </div>

        <!-- 主观题:textarea -->
        <div v-else-if="currentQ.type === 'subjective'" class="q-textarea">
          <textarea
            :value="answers[currentQ.id]?.answer_text || ''"
            placeholder="请在此作答(支持换行)"
            rows="10"
            @input="(e: any) => updateText(currentQ.id, e.target.value)"
          />
          <div class="ta-hint mono">
            字数 {{ (answers[currentQ.id]?.answer_text || "").length }}
            · 主观题由面试官人工评阅
          </div>
        </div>
      </div>

      <!-- 上一题 / 下一题 -->
      <div class="q-actions">
        <button
          class="btn-secondary"
          :disabled="currentIndex === 0"
          @click="prev"
        >
          <span class="mono" style="margin-right: 6px">←</span> 上一题
        </button>
        <button
          v-if="currentIndex < totalCount - 1"
          class="btn-primary"
          @click="next"
        >
          下一题 <span class="mono" style="margin-left: 6px">→</span>
        </button>
        <button
          v-else
          class="btn-primary"
          :disabled="submitting"
          @click="handleSubmit"
        >
          完成 · 交卷
        </button>
      </div>
    </main>
  </div>
</template>

<style scoped lang="scss">
.ex-take {
  min-height: 100vh;
  background: #fafaf5;
  font-family: var(--font-sans, "Inter", "PingFang SC", sans-serif);
  display: flex;
  flex-direction: column;
}
.mono {
  font-family: var(--font-mono, "JetBrains Mono", "Menlo", monospace);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

/* 顶栏 */
.et-bar {
  position: sticky;
  top: 0;
  z-index: 10;
  display: grid;
  grid-template-columns: 1fr auto 1fr;
  align-items: center;
  gap: 24px;
  padding: 14px 32px;
  background: #fff;
  border-bottom: 1px solid #e5e7eb;
  box-shadow: 0 1px 3px rgb(0 0 0 / 0.04);
}
.bar-left {
  display: flex;
  align-items: center;
  gap: 24px;
}
.bar-eyebrow {
  font-size: 11px;
  letter-spacing: 0.22em;
  font-weight: 500;
  color: #024eba;
}
.bar-progress {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  padding: 6px 12px;
  border: 1px solid #e5e7eb;
  border-radius: 4px;
}
.prog-num {
  font-size: 17px;
  font-weight: 600;
  color: #024eba;
}
.prog-sep {
  color: #d4d4d8;
}
.prog-total {
  font-size: 13px;
  color: #71717a;
}
.prog-lab {
  font-size: 11px;
  color: #71717a;
  margin-left: 6px;
  letter-spacing: 0.04em;
}

.bar-center {
  display: flex;
  justify-content: center;
}
.timer {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 8px 16px;
  background: #18181b;
  color: #fff;
  border-radius: 4px;
  font-size: 18px;
  font-weight: 600;
  letter-spacing: 0.06em;
  transition: background 0.2s;
  &.urgent {
    background: #dc2626;
    animation: timer-pulse 1s ease-in-out infinite;
  }
}
@keyframes timer-pulse {
  0%,
  100% {
    box-shadow: 0 0 0 0 rgb(220 38 38 / 0.5);
  }
  50% {
    box-shadow: 0 0 0 6px rgb(220 38 38 / 0);
  }
}
.timer-icon {
  font-size: 14px;
}

.bar-right {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: 10px;
}

/* 切屏次数小 chip */
.cheat-chip {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 6px 11px;
  background: #fff7ed;
  border: 1px solid #fdba74;
  border-radius: 4px;
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: 0.06em;
  color: #b45309;
}
.cc-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #f59e0b;
  box-shadow: 0 0 0 0 rgb(245 158 11 / 0.6);
  animation: cc-pulse 1.6s ease-in-out infinite;
}
@keyframes cc-pulse {
  0%,
  100% {
    box-shadow: 0 0 0 0 rgb(245 158 11 / 0.5);
  }
  50% {
    box-shadow: 0 0 0 6px rgb(245 158 11 / 0);
  }
}

.btn-submit {
  background: #024eba;
  border: 1px solid #013a8c;
  border-radius: 4px;
  color: #fff;
  padding: 8px 18px;
  font-size: 13px;
  font-weight: 500;
  letter-spacing: 0.08em;
  cursor: pointer;
  transition:
    background 0.15s,
    transform 0.1s;
  font-family: inherit;
  &:hover:not(:disabled) {
    background: #013a8c;
  }
  &:active {
    transform: scale(0.98);
  }
  &:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }
}

/* 题号导航 */
.et-nav {
  background: #fff;
  border-bottom: 1px solid #e5e7eb;
  padding: 12px 32px;
}
.nav-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.nav-cell {
  width: 32px;
  height: 32px;
  border: 1px solid #e5e7eb;
  background: #fff;
  border-radius: 4px;
  font-size: 12px;
  font-weight: 500;
  color: #71717a;
  cursor: pointer;
  transition: all 0.15s;
  font-family: var(--font-mono);

  &:hover {
    border-color: #024eba;
    color: #024eba;
  }
  &.answered {
    background: #f0f9ff;
    border-color: #93c5fd;
    color: #024eba;
  }
  &.current {
    background: #024eba;
    border-color: #024eba;
    color: #fff;
    box-shadow: 0 2px 8px rgb(2 78 186 / 0.32);
  }
}

/* 题目主体 */
.et-main {
  flex: 1;
  max-width: 880px;
  width: 100%;
  margin: 32px auto;
  padding: 0 24px;
}
.q-card {
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  padding: 32px 36px;
  box-shadow: 0 1px 3px rgb(0 0 0 / 0.03);

  /* —— 反作弊:题目区禁止选中(textarea 在嵌套规则里强制启用) —— */
  user-select: none;
  -webkit-user-select: none;
  -moz-user-select: none;
  -ms-user-select: none;
  -webkit-touch-callout: none;
}
/* 主观题输入框必须允许编辑 / 选中 */
.q-card textarea,
.q-card input {
  user-select: text;
  -webkit-user-select: text;
}

.q-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  letter-spacing: 0.14em;
  color: #71717a;
  margin-bottom: 20px;
  padding-bottom: 16px;
  border-bottom: 1px solid #f4f4f5;
}
.qm-section {
  color: #024eba;
  font-weight: 600;
}
.qm-sep {
  color: #d4d4d8;
}
.qm-score {
  background: #f4f4f5;
  padding: 2px 8px;
  border-radius: 3px;
}
.qm-subjective {
  background: rgb(245 158 11 / 0.12);
  color: #b45309;
  padding: 2px 8px;
  border-radius: 3px;
  font-weight: 600;
  margin-left: auto;
}

.q-title {
  font-size: 16px;
  line-height: 1.85;
  color: #18181b;
  white-space: pre-wrap;
  margin-bottom: 24px;
  font-weight: 500;
}

.q-image {
  display: block;
  max-width: 100%;
  margin: 0 auto 28px;
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  background: #fafafa;
}

/* ---------- 手机端 ---------- */
@media (max-width: 640px) {
  .et-bar {
    grid-template-columns: auto 1fr auto;
    gap: 10px;
    padding: 10px 14px;
  }
  .bar-left {
    gap: 10px;
    min-width: 0;
  }
  .bar-eyebrow {
    display: none;
  } /* 节省横向空间 */

  .bar-progress {
    padding: 5px 9px;
    gap: 3px;
    flex-shrink: 0;
  }
  .prog-num {
    font-size: 15px;
  }
  .prog-total {
    font-size: 12px;
  }
  .prog-lab {
    display: none;
  } /* 仅留 0/20 */

  .bar-center {
    justify-content: center;
    min-width: 0;
  }
  .timer {
    padding: 6px 12px;
    font-size: 16px;
    gap: 6px;
    white-space: nowrap;
  }
  .timer-icon {
    font-size: 13px;
  }

  .btn-submit {
    padding: 7px 12px;
    font-size: 13px;
    letter-spacing: 0.04em;
    white-space: nowrap;
  }

  /* 题号导航 */
  .et-nav {
    padding: 10px 14px;
  }
  .nav-list {
    gap: 5px;
  }
  .nav-cell {
    width: 30px;
    height: 30px;
    font-size: 11.5px;
  }

  /* 题目主体 */
  .et-main {
    margin: 18px auto;
    padding: 0 12px;
  }
  .q-card {
    padding: 20px 18px;
    border-radius: 6px;
  }

  .q-meta {
    flex-wrap: wrap;
    row-gap: 6px;
    font-size: 10.5px;
    letter-spacing: 0.08em;
    margin-bottom: 14px;
    padding-bottom: 12px;
  }
  .qm-subjective {
    margin-left: 0;
  }

  .q-title {
    font-size: 15.5px;
    line-height: 1.75;
    margin-bottom: 18px;
  }

  .q-image {
    margin-bottom: 18px;
  }

  .opt-btn {
    padding: 12px 14px;
    gap: 10px;
    font-size: 14.5px;
    line-height: 1.55;
  }
  .blank-row {
    gap: 8px;
  }
  .blank-no {
    width: 26px;
    height: 26px;
    font-size: 12px;
  }
  .blank-input {
    padding: 10px 12px;
    font-size: 14.5px;
  }
  .q-actions {
    padding: 0 12px;
  }
}
@media (max-width: 360px) {
  .nav-cell {
    width: 28px;
    height: 28px;
    font-size: 11px;
  }
  .et-bar {
    padding: 9px 10px;
    gap: 8px;
  }
  .timer {
    padding: 5px 10px;
    font-size: 15px;
  }
  .btn-submit {
    padding: 6px 10px;
    font-size: 12.5px;
  }
}

/* 选项 */
.q-options {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.opt-btn {
  display: flex;
  align-items: flex-start;
  gap: 14px;
  padding: 14px 18px;
  background: #fff;
  border: 1.5px solid #e5e7eb;
  border-radius: 6px;
  cursor: pointer;
  text-align: left;
  font-family: inherit;
  font-size: 14px;
  color: #3f3f46;
  line-height: 1.6;
  transition: all 0.15s ease-out;

  &:hover {
    border-color: #93c5fd;
    background: #f8fafc;
  }
  &.selected {
    border-color: #024eba;
    background: rgb(2 78 186 / 0.04);
    color: #18181b;
    .opt-key {
      background: #024eba;
      color: #fff;
      border-color: #024eba;
    }
  }
}
.opt-key {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  flex-shrink: 0;
  border: 1.5px solid #e5e7eb;
  border-radius: 4px;
  background: #fff;
  font-size: 13px;
  font-weight: 600;
  color: #71717a;
  transition: all 0.15s;
}
.opt-text {
  flex: 1;
}

/* 主观题 textarea */
.q-textarea textarea {
  width: 100%;
  border: 1.5px solid #e5e7eb;
  border-radius: 6px;
  padding: 14px 16px;
  font-family: inherit;
  font-size: 14px;
  line-height: 1.7;
  color: #18181b;
  background: #fff;
  outline: none;
  resize: vertical;
  min-height: 200px;
  transition:
    border-color 0.15s,
    box-shadow 0.15s;

  &:focus {
    border-color: #024eba;
    box-shadow: 0 0 0 3px rgb(2 78 186 / 0.1);
  }
}
.ta-hint {
  margin-top: 10px;
  font-size: 11px;
  color: #71717a;
  letter-spacing: 0.04em;
}

/* 填空题 */
.q-blanks {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.blank-row {
  display: flex;
  align-items: center;
  gap: 12px;
}
.blank-no {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  flex-shrink: 0;
  border: 1.5px solid #e5e7eb;
  border-radius: 4px;
  background: #fff;
  font-size: 13px;
  font-weight: 600;
  color: #71717a;
}
.blank-input {
  flex: 1;
  border: 1.5px solid #e5e7eb;
  border-radius: 6px;
  padding: 10px 14px;
  font-family: inherit;
  font-size: 14px;
  color: #18181b;
  background: #fff;
  outline: none;
  transition:
    border-color 0.15s,
    box-shadow 0.15s;

  &:focus {
    border-color: #024eba;
    box-shadow: 0 0 0 3px rgb(2 78 186 / 0.1);
  }
}

/* 上下题按钮 */
.q-actions {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 24px;
}
.btn-secondary,
.btn-primary {
  padding: 12px 24px;
  border-radius: 6px;
  font-size: 14px;
  font-weight: 500;
  letter-spacing: 0.08em;
  cursor: pointer;
  font-family: inherit;
  transition: all 0.15s;
}
.btn-secondary {
  background: #fff;
  border: 1px solid #d4d4d8;
  color: #18181b;
  &:hover:not(:disabled) {
    border-color: #024eba;
    color: #024eba;
  }
  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}
.btn-primary {
  background: #024eba;
  border: 1px solid #013a8c;
  color: #fff;
  &:hover:not(:disabled) {
    background: #013a8c;
  }
  &:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }
}

/* —— 反作弊蒙层 —— */
.cheat-lock {
  position: fixed;
  inset: 0;
  z-index: 999;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(15, 23, 42, 0.78);
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
  animation: cl-fade 0.18s ease-out;
}
@keyframes cl-fade {
  from {
    opacity: 0;
  }
  to {
    opacity: 1;
  }
}
.cl-card {
  width: 100%;
  max-width: 480px;
  background: #fff;
  border: 1px solid #fecaca;
  border-radius: 10px;
  padding: 36px 36px 30px;
  position: relative;
  box-shadow: 0 24px 64px rgb(220 38 38 / 0.32);
  text-align: left;

  &::before {
    content: "";
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    height: 4px;
    background: linear-gradient(90deg, #dc2626, #f97316);
    border-radius: 10px 10px 0 0;
  }
}
.cl-eyebrow {
  font-size: 11.5px;
  letter-spacing: 0.24em;
  color: #dc2626;
  font-weight: 600;
  margin-bottom: 14px;
}
.cl-title {
  font-size: 24px;
  font-weight: 600;
  color: #18181b;
  letter-spacing: -0.01em;
  margin-bottom: 14px;
  position: relative;
  padding-left: 14px;
  &::before {
    content: "";
    position: absolute;
    left: 0;
    top: 6px;
    bottom: 6px;
    width: 3px;
    background: #dc2626;
  }
}
.cl-body {
  margin: 0 0 22px;
  font-size: 14.5px;
  line-height: 1.85;
  color: #3f3f46;
  strong {
    color: #dc2626;
    font-weight: 700;
    padding: 0 2px;
  }
}
.cl-foot {
  font-size: 11px;
  letter-spacing: 0.16em;
  color: #a1a1aa;
  border-top: 1px solid #f4f4f5;
  padding-top: 14px;
}

@media (max-width: 640px) {
  .cl-card {
    padding: 28px 22px 22px;
  }
  .cl-title {
    font-size: 20px;
  }
  .cl-body {
    font-size: 14px;
  }
  .cheat-chip {
    padding: 5px 8px;
    font-size: 10.5px;
  }
  .cc-dot {
    width: 6px;
    height: 6px;
  }
}
</style>
