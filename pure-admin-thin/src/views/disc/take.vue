<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  discApi,
  loadSession,
  type DiscGroup,
  type DiscPick
} from "@/api/disc";

defineOptions({ name: "DiscTake" });

const route = useRoute();
const router = useRouter();

const attemptId = Number(route.params.id);
const sess = loadSession();

const loading = ref(true);
const submitting = ref(false);
const groups = ref<DiscGroup[]>([]);
const answers = ref<Record<number, DiscPick>>({}); // group_no -> {most, least}
const currentIndex = ref(0);
const dir = ref<"next" | "prev">("next");
const saveDebounce = ref<Record<number, any>>({});

const EMPTY = (): DiscPick => ({ most: null, least: null });

const currentGroup = computed(() => groups.value[currentIndex.value]);
const totalCount = computed(() => groups.value.length);

function isComplete(gno: number): boolean {
  const a = answers.value[gno];
  return !!a && a.most !== null && a.least !== null;
}
const answeredCount = computed(
  () => groups.value.filter(g => isComplete(g.no)).length
);
const progressPct = computed(() =>
  totalCount.value
    ? Math.round((answeredCount.value / totalCount.value) * 100)
    : 0
);

// ---------- init ----------
onMounted(async () => {
  if (!sess || sess.attempt_id !== attemptId) {
    ElMessage.error("找不到测评会话，请从入口重新开始");
    setTimeout(() => router.push("/disc/start"), 800);
    return;
  }
  try {
    const res = await discApi.resume(attemptId, sess.token);
    if (res.status !== "in_progress") {
      router.push(`/disc/result/${attemptId}`);
      return;
    }
    groups.value = res.groups;
    const saved = res.saved_answers || {};
    const map: Record<number, DiscPick> = {};
    for (const g of res.groups) {
      const v = saved[g.no];
      map[g.no] = v
        ? { most: v.most ?? null, least: v.least ?? null }
        : EMPTY();
    }
    answers.value = map;
    // 续答时定位到第一组未完成处
    const firstUnanswered = res.groups.findIndex(g => !isComplete(g.no));
    currentIndex.value = firstUnanswered === -1 ? 0 : firstUnanswered;
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "加载测评失败");
    setTimeout(() => router.push("/disc/start"), 1200);
    return;
  } finally {
    loading.value = false;
  }
});

onBeforeUnmount(() => {
  for (const t of Object.values(saveDebounce.value)) clearTimeout(t);
  window.removeEventListener("beforeunload", beforeUnload);
});

// ---------- 作答:每组一个 Most + 一个 Least(互斥)----------
function pick(gno: number, role: "most" | "least", idx: number) {
  const a: DiscPick = { ...(answers.value[gno] || EMPTY()) };
  const other: "most" | "least" = role === "most" ? "least" : "most";
  if (a[role] === idx) {
    a[role] = null; // 再点同一个 → 取消
  } else {
    a[role] = idx;
    if (a[other] === idx) a[other] = null; // 一个词不能既最像又最不像
  }
  answers.value = { ...answers.value, [gno]: a };
  scheduleSave(gno);
}

function scheduleSave(gno: number) {
  if (saveDebounce.value[gno]) clearTimeout(saveDebounce.value[gno]);
  saveDebounce.value[gno] = setTimeout(() => doSave(gno), 400);
}

async function doSave(gno: number) {
  if (!sess) return;
  const a = answers.value[gno] || EMPTY();
  try {
    await discApi.saveAnswer(attemptId, sess.token, {
      group_no: gno,
      most: a.most,
      least: a.least
    });
  } catch (e) {
    console.warn("[disc] save failed", e);
  }
}

async function flushAllPending() {
  const pending = Object.keys(saveDebounce.value).map(k => Number(k));
  for (const gno of pending) {
    if (saveDebounce.value[gno]) {
      clearTimeout(saveDebounce.value[gno]);
      delete saveDebounce.value[gno];
      await doSave(gno);
    }
  }
}

// ---------- 导航 ----------
function gotoIndex(i: number) {
  if (i < 0 || i >= totalCount.value) return;
  dir.value = i > currentIndex.value ? "next" : "prev";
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
  let confirmText = "确定提交并查看你的 DISC 画像吗？";
  if (unanswered > 0)
    confirmText = `还有 ${unanswered} 组未完成（每组需各选一个最像 + 一个最不像）。仍要提交吗？`;
  try {
    await ElMessageBox.confirm(confirmText, "提交测评", {
      confirmButtonText: "提交",
      cancelButtonText: "继续作答",
      type: unanswered > 0 ? "warning" : "info"
    });
  } catch {
    return;
  }
  submitting.value = true;
  try {
    await flushAllPending();
    await discApi.submit(attemptId, sess!.token);
    router.push(`/disc/result/${attemptId}`);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "提交失败");
    submitting.value = false;
  }
}

function beforeUnload(e: BeforeUnloadEvent) {
  if (answeredCount.value > 0 && !submitting.value) {
    e.preventDefault();
    e.returnValue = "测评进行中，确定离开？（进度已保存，可凭手机号续答）";
    return e.returnValue;
  }
}
window.addEventListener("beforeunload", beforeUnload);
</script>

<template>
  <div v-loading="loading" class="disc-take">
    <!-- 顶栏 -->
    <header class="dt-bar">
      <div class="bar-left">
        <div class="bar-eyebrow mono">DISC · 行为风格测评</div>
        <div class="bar-progress">
          <span class="prog-num mono">{{ answeredCount }}</span>
          <span class="prog-sep">/</span>
          <span class="prog-total mono">{{ totalCount }}</span>
          <span class="prog-lab">已答</span>
        </div>
      </div>
      <div class="bar-center">
        <div class="prog-track">
          <i class="prog-fill" :style="{ width: progressPct + '%' }" />
        </div>
      </div>
      <div class="bar-right">
        <button class="btn-submit" :disabled="submitting" @click="handleSubmit">
          <span class="mono" style="margin-right: 6px">▶</span> 交卷
        </button>
      </div>
    </header>

    <!-- 题号导航 -->
    <section class="dt-nav">
      <div class="nav-list">
        <button
          v-for="(g, i) in groups"
          :key="g.no"
          class="nav-cell mono"
          :class="{ current: i === currentIndex, answered: isComplete(g.no) }"
          :title="`第 ${i + 1} 组`"
          @click="gotoIndex(i)"
        >
          {{ i + 1 }}
        </button>
      </div>
    </section>

    <!-- 题目主体 -->
    <main class="dt-main">
      <div
        v-if="currentGroup"
        :key="currentIndex"
        class="q-card"
        :class="dir === 'next' ? 'card-in-next' : 'card-in-prev'"
      >
        <div class="q-meta mono">
          <span class="qm-no"
            >第 {{ currentIndex + 1 }} / {{ totalCount }} 组</span
          >
          <span class="qm-sep">·</span>
          <span class="qm-hint">各选一个「最像」+ 一个「最不像」</span>
        </div>

        <div class="q-prompt">
          下面 4 个词，哪个<em>最像</em>工作中的你？哪个<em>最不像</em>？
        </div>

        <div class="pick-head">
          <span class="ph-word" />
          <span class="ph-col most">最像</span>
          <span class="ph-col least">最不像</span>
        </div>

        <div class="picks">
          <div
            v-for="(item, i) in currentGroup.items"
            :key="i"
            class="pick-row"
            :class="{
              'is-most':
                answers[currentGroup.no] && answers[currentGroup.no].most === i,
              'is-least':
                answers[currentGroup.no] && answers[currentGroup.no].least === i
            }"
          >
            <div class="pk-word">
              {{ item.zh }}<span class="pk-en">{{ item.en }}</span>
            </div>
            <button
              type="button"
              class="pk-btn most"
              :class="{
                on:
                  answers[currentGroup.no] &&
                  answers[currentGroup.no].most === i
              }"
              :aria-pressed="
                !!(
                  answers[currentGroup.no] &&
                  answers[currentGroup.no].most === i
                )
              "
              title="最像我"
              @click="pick(currentGroup.no, 'most', i)"
            >
              <span class="pk-dot" />
            </button>
            <button
              type="button"
              class="pk-btn least"
              :class="{
                on:
                  answers[currentGroup.no] &&
                  answers[currentGroup.no].least === i
              }"
              :aria-pressed="
                !!(
                  answers[currentGroup.no] &&
                  answers[currentGroup.no].least === i
                )
              "
              title="最不像我"
              @click="pick(currentGroup.no, 'least', i)"
            >
              <span class="pk-dot" />
            </button>
          </div>
        </div>
      </div>

      <!-- 上一组 / 下一组 -->
      <div class="q-actions">
        <button
          class="btn-secondary"
          :disabled="currentIndex === 0"
          @click="prev"
        >
          <span class="mono" style="margin-right: 6px">←</span> 上一组
        </button>
        <button
          v-if="currentIndex < totalCount - 1"
          class="btn-primary"
          @click="next"
        >
          下一组 <span class="mono" style="margin-left: 6px">→</span>
        </button>
        <button
          v-else
          class="btn-primary"
          :disabled="submitting"
          @click="handleSubmit"
        >
          完成 · 查看画像
        </button>
      </div>
    </main>
  </div>
</template>

<style scoped lang="scss">
.disc-take {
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
.dt-bar {
  position: sticky;
  top: 0;
  z-index: 10;
  display: grid;
  grid-template-columns: 1fr 1.4fr 1fr;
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
  gap: 20px;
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
.prog-track {
  width: 100%;
  max-width: 360px;
  height: 8px;
  border-radius: 999px;
  background: #eceef2;
  overflow: hidden;
}
.prog-fill {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #024eba, #4a8df0);
  transition: width 0.4s cubic-bezier(0.2, 0.7, 0.2, 1);
}
.bar-right {
  display: flex;
  justify-content: flex-end;
  align-items: center;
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
.dt-nav {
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
.dt-main {
  flex: 1;
  max-width: 760px;
  width: 100%;
  margin: 32px auto;
  padding: 0 24px;
}
.q-card {
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  padding: 30px 34px;
  box-shadow: 0 1px 3px rgb(0 0 0 / 0.03);
}
.q-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  letter-spacing: 0.12em;
  color: #71717a;
  margin-bottom: 18px;
  padding-bottom: 14px;
  border-bottom: 1px solid #f4f4f5;
}
.qm-no {
  color: #024eba;
  font-weight: 600;
}
.qm-sep {
  color: #d4d4d8;
}
.q-prompt {
  font-size: 16px;
  font-weight: 500;
  color: #18181b;
  margin-bottom: 20px;
  em {
    font-style: normal;
    font-weight: 700;
    color: #024eba;
  }
}

/* Most/Least 选择表 */
.pick-head {
  display: grid;
  grid-template-columns: 1fr 76px 76px;
  align-items: center;
  gap: 10px;
  padding: 0 14px 8px;
  margin-bottom: 4px;
  border-bottom: 1px solid #f4f4f5;
}
.ph-col {
  text-align: center;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.08em;
  &.most {
    color: #024eba;
  }
  &.least {
    color: #a1a1aa;
  }
}
.picks {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.pick-row {
  display: grid;
  grid-template-columns: 1fr 76px 76px;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  border: 1px solid #eef0f3;
  border-radius: 10px;
  background: #fcfcfb;
  transition:
    border-color 0.18s,
    background 0.18s,
    box-shadow 0.18s;
  &.is-most {
    border-color: #bcd5f6;
    background: rgb(2 78 186 / 0.045);
    box-shadow: inset 3px 0 0 #024eba;
  }
  &.is-least {
    background: #f5f5f3;
    box-shadow: inset 3px 0 0 #d4d4d8;
    .pk-word {
      color: #a1a1aa;
    }
  }
}
.pk-word {
  font-size: 15.5px;
  font-weight: 600;
  color: #18181b;
}
.pk-en {
  margin-left: 8px;
  font-size: 12px;
  font-weight: 400;
  color: #a1a1aa;
  font-family: var(--font-mono);
}
.pk-btn {
  height: 34px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1px solid #d4d4d8;
  border-radius: 8px;
  background: #fff;
  cursor: pointer;
  transition:
    border-color 0.14s,
    background 0.14s;
  .pk-dot {
    width: 16px;
    height: 16px;
    border-radius: 999px;
    border: 2px solid #cbd5e1;
    transition: all 0.14s;
  }
  &:hover {
    border-color: #94a3b8;
  }
  &.most.on {
    border-color: #024eba;
    background: rgb(2 78 186 / 0.08);
    .pk-dot {
      border-color: #024eba;
      background: #024eba;
      box-shadow: inset 0 0 0 3px #fff;
    }
  }
  &.least.on {
    border-color: #71717a;
    background: #f1f1ef;
    .pk-dot {
      border-color: #52525b;
      background: #52525b;
      box-shadow: inset 0 0 0 3px #fff;
    }
  }
}

/* 上/下组按钮 */
.q-actions {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 22px;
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

/* 切组动效:每次换组按 :key 重建卡片,播放一次方向感知的进入动画 */
.card-in-next {
  animation: cardInNext 0.26s cubic-bezier(0.2, 0.7, 0.2, 1);
}
.card-in-prev {
  animation: cardInPrev 0.26s cubic-bezier(0.2, 0.7, 0.2, 1);
}
@keyframes cardInNext {
  from {
    opacity: 0;
    transform: translateX(28px);
  }
  to {
    opacity: 1;
    transform: translateX(0);
  }
}
@keyframes cardInPrev {
  from {
    opacity: 0;
    transform: translateX(-28px);
  }
  to {
    opacity: 1;
    transform: translateX(0);
  }
}

@media (max-width: 640px) {
  .dt-bar {
    grid-template-columns: auto 1fr auto;
    gap: 10px;
    padding: 10px 14px;
  }
  .bar-eyebrow {
    display: none;
  }
  .prog-lab {
    display: none;
  }
  .bar-center {
    min-width: 0;
  }
  .dt-nav {
    padding: 10px 14px;
  }
  .nav-cell {
    width: 30px;
    height: 30px;
    font-size: 11.5px;
  }
  .dt-main {
    margin: 18px auto;
    padding: 0 12px;
  }
  .q-card {
    padding: 20px 18px;
  }
  .pick-head,
  .pick-row {
    grid-template-columns: 1fr 58px 58px;
    gap: 6px;
  }
  .pick-row {
    padding: 10px;
  }
  .pk-btn {
    height: 32px;
  }
  .pk-word {
    font-size: 14.5px;
  }
}
</style>
