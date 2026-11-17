<script setup lang="ts">
import { ref, computed, onMounted } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import {
  examApi,
  loadSession,
  clearSession,
  type ResultResp,
  type ResultDetail
} from "@/api/exam";

defineOptions({ name: "ExamResult" });

const route = useRoute();
const router = useRouter();
const attemptId = Number(route.params.id);
const sess = loadSession();

const loading = ref(true);
const data = ref<ResultResp | null>(null);

// section 中文名 + 顺序 — 优先取后端 ResultResp.section_labels/section_order(动态),
// 兜底走 hardcode(老 attempt 兼容,如果 server 没返这些字段)
const SECTION_LABEL_FALLBACK: Record<string, string> = {
  verbal: "言语理解与表达",
  logic: "判断推理",
  quant: "数量关系",
  definition: "定义判断",
  data_analysis: "资料分析"
};
const SECTION_ORDER_FALLBACK = [
  "verbal",
  "logic",
  "quant",
  "definition",
  "data_analysis"
];

onMounted(async () => {
  if (!sess || sess.attempt_id !== attemptId) {
    ElMessage.error("找不到考试会话");
    setTimeout(() => router.push("/exam/start"), 800);
    return;
  }
  try {
    data.value = await examApi.result(attemptId, sess.token);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "加载结果失败");
    return;
  } finally {
    loading.value = false;
  }
});

const objPct = computed(() => {
  const d = data.value;
  if (!d || !d.total_objective) return 0;
  return Math.round(((d.score_objective || 0) / d.total_objective) * 100);
});

// 按 section 分组 — order 来自后端 section_order(按 sort_order 升序),
// 兜底走 hardcode 顺序;新出现的 key(没在 order 里)追加到末尾
const groupedDetails = computed(() => {
  const d = data.value;
  if (!d) return [];
  const labels = d.section_labels || SECTION_LABEL_FALLBACK;
  const serverOrder = d.section_order || SECTION_ORDER_FALLBACK;

  const map: Record<string, ResultDetail[]> = {};
  for (const item of d.details) {
    if (!map[item.section]) map[item.section] = [];
    map[item.section].push(item);
  }
  // 先按 server 顺序排已知 key, 再追加 server 未列出的(老数据可能有 inactive 后被删除元数据的 key)
  const knownOrder = serverOrder.filter(s => map[s]);
  const extras = Object.keys(map).filter(s => !serverOrder.includes(s));
  return [...knownOrder, ...extras].map(s => ({
    section: s,
    label: labels[s] || SECTION_LABEL_FALLBACK[s] || s,
    items: map[s].sort((a, b) => a.section_no - b.section_no),
    correctCount: map[s].filter(i => i.is_correct === true).length,
    totalCount: map[s].length
  }));
});

function formatDuration(sec: number | null): string {
  if (!sec) return "—";
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m} 分 ${s} 秒`;
}

// fill_blank / subjective 走 AI 判分(ai_status);single_choice / multi_choice 走规则判分(is_correct)
function isAiType(type: string): boolean {
  return type === "fill_blank" || type === "subjective";
}
function formatKeys(keys: string[] | null | undefined): string {
  return keys && keys.length ? keys.join("、") : "—";
}
// 多选漏选部分分:得了分但非满分(0 < rule_score < 满分)
function isPartialMulti(it: ResultDetail): boolean {
  return (
    it.type === "multi_choice" &&
    it.rule_score != null &&
    it.rule_score > 0 &&
    it.rule_score < it.score
  );
}

function backHome() {
  clearSession();
  router.push("/login");
}
</script>

<template>
  <div v-loading="loading" class="ex-result">
    <main v-if="data" class="er-card">
      <header class="er-head">
        <div class="er-eyebrow mono">RESULT · 考试结果</div>
        <h1 class="er-title">
          {{ data.candidate_name }}<span class="er-name-tail">的答卷</span>
        </h1>
        <div class="er-meta mono">
          交卷时间
          {{
            data.submitted_at
              ? new Date(data.submitted_at).toLocaleString()
              : "—"
          }}
          <span class="m-sep">·</span>
          用时 {{ formatDuration(data.duration_seconds) }}
        </div>
      </header>

      <!-- 大成绩 -->
      <section class="er-score">
        <div class="score-main">
          <div class="score-num mono">
            {{ data.score_objective ?? "—" }}
            <span class="score-divider">/</span>
            <span class="score-total">{{ data.total_objective }}</span>
          </div>
          <div class="score-label">客观题得分</div>
          <div class="score-bar">
            <div class="score-bar-fill" :style="{ width: objPct + '%' }" />
          </div>
        </div>

        <div class="score-side">
          <div class="ss-cell">
            <div class="ss-num mono">
              {{ data.total_objective + data.total_subjective }}
            </div>
            <div class="ss-lab">满分</div>
          </div>
          <div class="ss-cell">
            <div class="ss-num mono">{{ data.score_total ?? "—" }}</div>
            <div class="ss-lab">总分</div>
          </div>
        </div>
      </section>

      <!-- 状态提示 -->
      <section
        v-if="data.total_subjective > 0"
        class="er-pending"
        :class="{ done: data.status === 'graded' }"
      >
        <div class="pd-icon mono">
          {{ data.status === "graded" ? "✓" : "⌛" }}
        </div>
        <div class="pd-text">
          <div v-if="data.status === 'graded'" class="pd-title">
            AI 判分已完成
          </div>
          <div v-else-if="data.status === 'submitted'" class="pd-title">
            AI 判分中
          </div>
          <div v-else class="pd-title">主观题待评阅</div>
          <div class="pd-sub">
            <template v-if="data.status === 'graded'">
              主观题得 <strong>{{ data.score_subjective ?? "—" }}</strong> /
              {{ data.total_subjective }} 分,总分
              <strong>{{ data.score_total }}</strong>
            </template>
            <template v-else-if="data.status === 'submitted'">
              填空 / 资料分析等主观题由 AI 自动判分,完成后总分会同步更新。
            </template>
            <template v-else> 主观题批阅完成后总分会同步更新。 </template>
          </div>
        </div>
      </section>

      <!-- 答题详情 -->
      <section class="er-details">
        <div class="d-eyebrow mono">DETAILS · 答题详情</div>

        <div v-for="g in groupedDetails" :key="g.section" class="d-section">
          <div class="ds-head">
            <span class="ds-name">{{ g.label }}</span>
            <span class="ds-stat mono">
              {{ g.correctCount }} / {{ g.totalCount }}
              <span
                v-if="g.items.some(i => i.type === 'subjective')"
                class="ds-tag"
                >含主观</span
              >
            </span>
          </div>
          <ol class="ds-list">
            <li
              v-for="(it, i) in g.items"
              :key="it.question_id"
              class="d-item"
              :class="{
                correct: it.is_correct === true,
                partial: isPartialMulti(it),
                wrong:
                  (it.is_correct === false && !isPartialMulti(it)) ||
                  (isAiType(it.type) &&
                    it.manual_score === null &&
                    it.ai_status === 'failed'),
                pending:
                  isAiType(it.type) &&
                  it.manual_score === null &&
                  (it.ai_status === 'pending' || !it.ai_status)
              }"
            >
              <span class="di-no mono">{{ i + 1 }}</span>
              <div class="di-body">
                <div class="di-title">{{ it.title }}</div>
                <div v-if="it.type === 'single_choice'" class="di-line">
                  <span
                    >你选了
                    <strong class="mono">{{
                      it.your_answer_key || "—"
                    }}</strong></span
                  >
                  <span class="di-sep">·</span>
                  <span
                    >正确答案
                    <strong class="mono">{{
                      it.correct_answer_key_displayed || "?"
                    }}</strong></span
                  >
                  <span v-if="it.is_correct === true" class="di-mark ok"
                    >✓ 正确</span
                  >
                  <span v-else-if="it.is_correct === false" class="di-mark err"
                    >✗ 错</span
                  >
                  <span v-else class="di-mark hold">— 未判</span>
                </div>
                <div v-else-if="it.type === 'multi_choice'" class="di-line">
                  <span
                    >你选了
                    <strong class="mono">{{
                      formatKeys(it.your_answer_keys)
                    }}</strong></span
                  >
                  <span class="di-sep">·</span>
                  <span
                    >正确答案
                    <strong class="mono">{{
                      formatKeys(it.correct_keys_displayed)
                    }}</strong></span
                  >
                  <span v-if="isPartialMulti(it)" class="di-mark partial"
                    >漏选 · 得 {{ it.rule_score }} 分</span
                  >
                  <span v-else-if="it.is_correct === true" class="di-mark ok"
                    >✓ 正确</span
                  >
                  <span v-else-if="it.is_correct === false" class="di-mark err"
                    >✗ 错</span
                  >
                  <span v-else class="di-mark hold">— 未判</span>
                </div>
                <div v-else class="di-line">
                  <span class="di-sub-tag">AI 判分</span>
                  <template v-if="it.manual_score !== null">
                    <span
                      >人工得分
                      <strong class="mono">{{ it.manual_score }}</strong> /
                      {{ it.score }}</span
                    >
                  </template>
                  <template v-else-if="it.ai_status === 'graded'">
                    <span
                      >AI 得分
                      <strong class="mono">{{ it.ai_score ?? "—" }}</strong> /
                      {{ it.score }}</span
                    >
                  </template>
                  <template v-else-if="it.ai_status === 'failed'">
                    <span class="di-mark err">AI 判分异常</span>
                  </template>
                  <template v-else>
                    <span class="di-mark hold">⌛ AI 判分中</span>
                  </template>
                </div>
              </div>
            </li>
          </ol>
        </div>
      </section>

      <footer class="er-foot">
        <button class="btn-back" @click="backHome">返回首页</button>
        <p class="er-disclaimer mono">
          感谢答题。结果已提交给迈为科技人力资源部。
        </p>
      </footer>
    </main>
  </div>
</template>

<style scoped lang="scss">
.ex-result {
  min-height: 100vh;
  background: #fafaf5;
  padding: 56px 24px;
  font-family: var(--font-sans, "Inter", "PingFang SC", sans-serif);
}
.mono {
  font-family: var(--font-mono, "JetBrains Mono", "Menlo", monospace);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

.er-card {
  max-width: 760px;
  margin: 0 auto;
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  padding: 48px;
  position: relative;
  box-shadow: 0 8px 32px rgb(2 78 186 / 0.06);

  &::before {
    content: "";
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    height: 4px;
    background: linear-gradient(90deg, #024eba, #4a8df0);
    border-radius: 12px 12px 0 0;
  }
}

/* 头 */
.er-head {
  margin-bottom: 32px;
}
.er-eyebrow {
  font-size: 11px;
  letter-spacing: 0.24em;
  font-weight: 500;
  color: #024eba;
  margin-bottom: 12px;
}
.er-title {
  font-size: 30px;
  font-weight: 600;
  letter-spacing: -0.02em;
  margin: 0 0 8px;
  color: #18181b;
}
.er-name-tail {
  font-weight: 400;
  color: #71717a;
  font-size: 24px;
}
.er-meta {
  font-size: 12px;
  color: #71717a;
  letter-spacing: 0.06em;
}
.m-sep {
  margin: 0 8px;
  color: #d4d4d8;
}

/* 大成绩 */
.er-score {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 32px;
  align-items: stretch;
  background: #fafaf5;
  border-radius: 8px;
  padding: 28px 32px;
  margin-bottom: 28px;
  border: 1px solid #f4f4f5;
}
.score-main {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.score-num {
  font-size: 64px;
  font-weight: 600;
  line-height: 1;
  letter-spacing: -0.04em;
  color: #024eba;
  font-style: italic;
}
.score-divider {
  font-size: 36px;
  color: #d4d4d8;
  margin: 0 8px;
  font-style: normal;
}
.score-total {
  font-size: 32px;
  color: #a1a1aa;
  font-weight: 500;
  font-style: normal;
}
.score-label {
  font-size: 12px;
  color: #71717a;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}
.score-bar {
  height: 6px;
  background: #e5e7eb;
  border-radius: 3px;
  overflow: hidden;
  margin-top: 8px;
}
.score-bar-fill {
  height: 100%;
  background: linear-gradient(90deg, #024eba, #4a8df0);
  border-radius: 3px;
  transition: width 0.6s ease-out;
}

.score-side {
  display: flex;
  flex-direction: column;
  gap: 16px;
  justify-content: center;
}
.ss-cell {
  text-align: right;
  padding: 8px 0;
  border-left: 1px solid #e5e7eb;
  padding-left: 24px;
}
.ss-num {
  font-size: 24px;
  font-weight: 600;
  color: #18181b;
  line-height: 1;
}
.ss-lab {
  font-size: 11px;
  color: #71717a;
  letter-spacing: 0.1em;
  margin-top: 4px;
}

/* 主观题状态 */
.er-pending {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 16px 20px;
  background: rgb(245 158 11 / 0.06);
  border-left: 3px solid #f59e0b;
  border-radius: 0 6px 6px 0;
  margin-bottom: 32px;

  &.done {
    background: rgb(34 197 94 / 0.06);
    border-left-color: #22c55e;
  }
}
.pd-icon {
  width: 36px;
  height: 36px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #f59e0b;
  color: #fff;
  border-radius: 50%;
  font-size: 16px;
  font-weight: 600;
}
.er-pending.done .pd-icon {
  background: #22c55e;
}
.pd-title {
  font-size: 14px;
  font-weight: 600;
  color: #18181b;
}
.pd-sub {
  font-size: 12.5px;
  color: #52525b;
  margin-top: 4px;
  line-height: 1.6;
  strong {
    color: #024eba;
    font-weight: 600;
  }
}

/* 详情 */
.er-details {
  margin-bottom: 32px;
}
.d-eyebrow {
  font-size: 11px;
  letter-spacing: 0.18em;
  font-weight: 600;
  color: #18181b;
  margin-bottom: 18px;
  text-transform: uppercase;
  padding-bottom: 10px;
  border-bottom: 1px solid #e5e7eb;
}
.d-section {
  margin-bottom: 24px;
}
.ds-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 10px;
}
.ds-name {
  font-size: 14px;
  font-weight: 600;
  color: #024eba;
}
.ds-stat {
  font-size: 12px;
  color: #71717a;
}
.ds-tag {
  background: rgb(245 158 11 / 0.12);
  color: #b45309;
  padding: 2px 6px;
  border-radius: 3px;
  margin-left: 8px;
  font-size: 10px;
}

.ds-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.d-item {
  display: grid;
  grid-template-columns: 28px 1fr;
  gap: 12px;
  padding: 10px 12px;
  background: #fff;
  border: 1px solid #f4f4f5;
  border-radius: 4px;
  border-left: 3px solid transparent;

  &.correct {
    border-left-color: #22c55e;
    background: rgb(34 197 94 / 0.04);
  }
  &.wrong {
    border-left-color: #dc2626;
    background: rgb(220 38 38 / 0.04);
  }
  &.pending {
    border-left-color: #f59e0b;
    background: rgb(245 158 11 / 0.04);
  }
  &.partial {
    border-left-color: #f59e0b;
    background: rgb(245 158 11 / 0.04);
  }
}
.di-no {
  font-size: 12px;
  color: #a1a1aa;
  width: 28px;
  height: 22px;
  display: flex;
  align-items: flex-start;
  justify-content: center;
}
.di-body {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.di-title {
  font-size: 13px;
  line-height: 1.55;
  color: #18181b;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.di-line {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  color: #71717a;
  strong {
    color: #18181b;
  }
}
.di-sep {
  color: #d4d4d8;
}
.di-mark {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 3px;
  margin-left: auto;
  font-family: var(--font-mono);
  letter-spacing: 0.04em;
  &.ok {
    background: rgb(34 197 94 / 0.12);
    color: #16a34a;
  }
  &.err {
    background: rgb(220 38 38 / 0.12);
    color: #dc2626;
  }
  &.hold {
    background: rgb(245 158 11 / 0.12);
    color: #b45309;
  }
  &.partial {
    background: rgb(245 158 11 / 0.12);
    color: #b45309;
  }
}
.di-sub-tag {
  background: rgb(245 158 11 / 0.12);
  color: #b45309;
  padding: 2px 8px;
  border-radius: 3px;
  font-size: 11px;
  font-weight: 600;
}

/* 底部 */
.er-foot {
  text-align: center;
  padding-top: 24px;
  border-top: 1px solid #e5e7eb;
}
.btn-back {
  height: 40px;
  padding: 0 28px;
  background: #024eba;
  border: 1px solid #013a8c;
  color: #fff;
  border-radius: 6px;
  cursor: pointer;
  font-size: 13px;
  letter-spacing: 0.14em;
  font-family: inherit;
  transition: background 0.15s;
  &:hover {
    background: #013a8c;
  }
}
.er-disclaimer {
  margin: 16px 0 0;
  font-size: 10px;
  color: #a1a1aa;
  letter-spacing: 0.06em;
  line-height: 1.7;
}

/* ---------- 手机端 ---------- */
@media (max-width: 640px) {
  .ex-result {
    padding: 16px 12px 32px;
  }
  .er-card {
    padding: 24px 18px;
    border-radius: 8px;
  }
  .er-title {
    font-size: 22px;
  }
  .er-name-tail {
    font-size: 17px;
    display: block;
    margin-top: 4px;
  }
  .er-meta {
    font-size: 11.5px;
    line-height: 1.6;
  }
  .m-sep {
    margin: 0 6px;
  }

  /* 大成绩 */
  .er-score {
    grid-template-columns: 1fr;
    gap: 16px;
    padding: 18px;
  }
  .score-num {
    font-size: 48px;
  }
  .score-divider {
    font-size: 28px;
    margin: 0 6px;
  }
  .score-total {
    font-size: 24px;
  }
  .score-side {
    flex-direction: row;
    gap: 0;
    border-top: 1px solid #e5e7eb;
    padding-top: 14px;
  }
  .ss-cell {
    flex: 1;
    text-align: left;
    padding-left: 0;
    padding-right: 12px;
    border-left: none;
    &:not(:first-child) {
      border-left: 1px solid #e5e7eb;
      padding-left: 14px;
    }
  }
  .ss-num {
    font-size: 19px;
  }
  .ss-lab {
    font-size: 10px;
  }

  .er-pending {
    padding: 12px 14px;
    gap: 12px;
    margin-bottom: 22px;
  }
  .pd-icon {
    width: 30px;
    height: 30px;
    font-size: 14px;
  }
  .pd-title {
    font-size: 13.5px;
  }
  .pd-sub {
    font-size: 12px;
  }

  .d-section {
    margin-bottom: 18px;
  }
  .d-item {
    padding: 10px 10px;
    grid-template-columns: 24px 1fr;
    gap: 8px;
  }
  .di-no {
    width: 24px;
  }
  .di-title {
    font-size: 13px;
  }
  .di-line {
    font-size: 11.5px;
    gap: 6px;
  }
  .di-mark {
    font-size: 10.5px;
    padding: 2px 6px;
  }

  .btn-back {
    width: 100%;
    height: 46px;
    font-size: 14px;
  }
}
</style>
