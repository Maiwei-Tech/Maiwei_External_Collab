<script setup lang="ts">
// 员工端在线考试 · 逐题复盘(设计 §8.1)。
// 门户原生视觉(PageHeader + MetricCard + hairline 分组列表),数据来自
// GET /api/exam/my/attempts/{id}/review —— 按答卷快照逐题显示我的作答/正确答案/
// 本题得分/解析或评分要点/AI 或人工评语。submitted 未判完显示「判分中」,
// AI 永久失败显示「待管理员处理」,空分不显示成 0(§5.4)。
import { ref, computed, onMounted } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import {
  examMyApi,
  type MyReviewResp,
  type MyReviewDetail
} from "@/api/exam-my";
import { examTeamApi } from "@/api/exam-team";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";

defineOptions({ name: "OnlineExamReview" });

// 后端 review 端点按「显示序」发回选项(键与 your_answer_key / correct_answer_key_displayed
// 同处显示空间)。MyReviewDetail 暂未带上 options,本页就近扩展 —— options 可选,
// 老响应仍可赋值。
interface ReviewOption {
  key: string;
  text: string;
}
type ReviewDetail = MyReviewDetail & { options?: ReviewOption[] | null };

const route = useRoute();
const router = useRouter();
const attemptId = Number(route.params.attemptId);

const loading = ref(true);
const data = ref<MyReviewResp | null>(null);

// 组长 / 管理员从「我的团队」下钻时带 ?team=1:同一个页面、同一套渲染逻辑,
// 只换数据源(/api/exam/team/... 的 payload 与 /api/exam/my/... 逐字同构,多两个归属字段)。
// 范围校验全在服务端,越权一律 404 —— 这个 query 只是选端点,不构成权限判断。
const isTeamView = route.query.team === "1";
const subjectName = ref("");

async function load() {
  loading.value = true;
  try {
    if (isTeamView) {
      const resp = await examTeamApi.review(attemptId);
      subjectName.value = resp.user_name;
      data.value = resp;
    } else {
      data.value = await examMyApi.review(attemptId);
    }
  } catch (e: any) {
    const status = e?.response?.status;
    if (status === 400 && !isTeamView) {
      // 进行中的答卷还没有复盘数据 —— 转去续答(团队视图不能替别人答题,不做这个跳转)
      router.replace(`/online-exam/take/${attemptId}`);
      return;
    }
    ElMessage.error(e?.response?.data?.detail || "加载复盘失败");
    setTimeout(() => router.replace("/online-exam"), 1000);
  } finally {
    loading.value = false;
  }
}
onMounted(load);

function isAiType(t: string): boolean {
  return t === "fill_blank" || t === "subjective";
}
function isPartialMulti(q: MyReviewDetail): boolean {
  return (
    q.type === "multi_choice" &&
    q.rule_score != null &&
    q.rule_score > 0 &&
    q.rule_score < q.score
  );
}

/** 这份卷子是谁的 —— 团队视图下不是「我的」。全页唯一的归属称谓来源(选项徽标也用它)。 */
const answerLabel = computed(() =>
  isTeamView ? `${subjectName.value || "该成员"}的作答` : "我的作答"
);

// ---------- 选项内容:把干巴巴的「正确答案 A」落到具体文字上 ----------
function isChoice(q: ReviewDetail): boolean {
  return q.type === "single_choice" || q.type === "multi_choice";
}
function isMyPick(q: ReviewDetail, key: string): boolean {
  return q.type === "multi_choice"
    ? (q.your_answer_keys || []).includes(key)
    : q.your_answer_key === key;
}
function isRightKey(q: ReviewDetail, key: string): boolean {
  return q.type === "multi_choice"
    ? (q.correct_keys_displayed || []).includes(key)
    : q.correct_answer_key_displayed === key;
}
/** 单一真相:同时决定该项的徽标与整行染色。错选与正确项各自留痕,两者不同时都看得见。
 *  多选题按「我对这一项的处置对不对」四态染色 —— 漏选是丢分原因,不能和选对一样是绿的;
 *  文字(选对 / 漏选 / 错选)自带语义,不靠色相区分,红绿色盲也读得出。
 *  单选题保持原样:「没选对」和「选错了」是同一个错误,再加琥珀等于把一个错误画两遍。 */
function optionMark(
  q: ReviewDetail,
  key: string
): { text: string; icon: string; tone: "right" | "miss" | "wrong" } | null {
  const mine = isMyPick(q, key);
  const right = isRightKey(q, key);
  if (q.type === "multi_choice") {
    if (right && mine)
      return { text: "选对", icon: "ri/check-line", tone: "right" };
    if (right)
      return { text: "漏选", icon: "ri/error-warning-line", tone: "miss" };
    if (mine) return { text: "错选", icon: "ep/close", tone: "wrong" };
    return null;
  }
  // 归属跟着「这是谁的卷子」走(answerLabel):组长下钻看组员的卷子时不能写「我的作答」,
  // 否则同一屏上归属自相矛盾(下面摘要行写的是「张三的作答」)。自己看自己时逐字不变。
  if (mine && right)
    return {
      text: `${answerLabel.value} · 正确`,
      icon: "ri/check-line",
      tone: "right"
    };
  if (mine) return { text: answerLabel.value, icon: "ep/close", tone: "wrong" };
  if (right) return { text: "正确答案", icon: "ri/check-line", tone: "right" };
  return null;
}
/** 多选题计分规则(漏选与错选的后果不同,得把规则写在题头)。miss_score 来自答卷冻结值。 */
function multiRuleText(q: ReviewDetail): string {
  return q.miss_score != null
    ? `本题 ${q.score} 分 · 漏选得 ${q.miss_score} 分`
    : `本题 ${q.score} 分 · 全对才给分`;
}
function formatKeys(keys: string[] | null): string {
  return keys && keys.length ? keys.join("、") : "—";
}
function formatBlanks(
  blanks: string[] | null,
  emptyText = "（未作答）"
): string {
  return blanks && blanks.length && blanks.some(b => b && b.trim())
    ? blanks.join(" / ")
    : emptyText;
}

// ---------- 按快照 section_order 分组(§9:复盘读快照,不读当前题库) ----------
const groups = computed(() => {
  const d = data.value;
  if (!d) return [];
  const labels = d.section_labels || {};
  const map = new Map<string, ReviewDetail[]>();
  for (const item of d.details as ReviewDetail[]) {
    if (!map.has(item.section)) map.set(item.section, []);
    map.get(item.section)!.push(item);
  }
  const order =
    d.section_order && d.section_order.length
      ? d.section_order
      : [...map.keys()];
  const known = order.filter(s => map.has(s));
  const extra = [...map.keys()].filter(s => !order.includes(s));
  return [...known, ...extra].map(key => ({
    key,
    label: labels[key] || key,
    items: (map.get(key) || [])
      .slice()
      .sort((a, b) => a.section_no - b.section_no)
  }));
});

// ---------- 每题状态徽章(不把空分显示成 0) ----------
function itemBadge(q: MyReviewDetail): { text: string; tone: string } {
  if (q.type === "single_choice" || q.type === "multi_choice") {
    if (isPartialMulti(q))
      return {
        text: `部分正确 · ${q.rule_score}/${q.score} 分`,
        tone: "warning"
      };
    if (q.is_correct === true) return { text: "✓ 正确", tone: "success" };
    if (q.is_correct === false) return { text: "✗ 错误", tone: "danger" };
    return { text: "—", tone: "muted" };
  }
  // AI 类型(fill_blank / subjective)
  if (q.manual_score != null)
    return { text: `人工 ${q.manual_score}/${q.score} 分`, tone: "brand" };
  if (q.ai_status === "graded")
    return { text: `AI ${q.ai_score ?? "—"}/${q.score} 分`, tone: "brand" };
  if (q.ai_status === "failed") return { text: "待管理员处理", tone: "danger" };
  return { text: "判分中", tone: "warning" };
}

const hasFailedAi = computed(() =>
  (data.value?.details || []).some(
    q => isAiType(q.type) && q.manual_score == null && q.ai_status === "failed"
  )
);

// ---------- 格式化(不把空分显示成 0) ----------
function fmtDateTime(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "—";
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
function fmtDuration(sec: number | null): string {
  if (sec == null) return "—";
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m} 分 ${s} 秒`;
}
function fmtOverall(v: number | null): string {
  return v == null ? "判分中" : String(v);
}

const headerSubtitle = computed(() => {
  const d = data.value;
  if (!d) return "";
  const base = `第 ${d.attempt_no ?? "—"} 次尝试 · 提交于 ${fmtDateTime(d.submitted_at)}`;
  return isTeamView && subjectName.value
    ? `${subjectName.value} · ${base}`
    : base;
});

function backToList() {
  router.push(isTeamView ? "/online-exam?tab=team" : "/online-exam");
}
</script>

<template>
  <div v-loading="loading" class="rv-page">
    <PageHeader
      :title="data?.paper_name || '考试复盘'"
      :subtitle="headerSubtitle"
    >
      <el-button @click="backToList">返回在线考试</el-button>
    </PageHeader>

    <template v-if="data">
      <!-- 判分中 / 待管理员处理 横幅 -->
      <div
        v-if="data.status !== 'graded'"
        class="rv-banner"
        :class="{ danger: hasFailedAi }"
      >
        <IconifyIconOffline
          :icon="hasFailedAi ? 'ri/error-warning-line' : 'ri/timer-line'"
        />
        <span v-if="hasFailedAi"
          >部分题目 AI 判分失败,已转交管理员处理,请稍后查看最终成绩。</span
        >
        <span v-else
          >判分中,填空 / 主观题正在等待 AI
          或人工评阅,完成后总分会同步更新。</span
        >
      </div>

      <MetricGrid class="rv-metrics">
        <MetricCard
          label="客观题"
          :value="fmtOverall(data.score_objective)"
          :unit="`/ ${data.total_objective}`"
        />
        <MetricCard
          v-if="data.total_subjective > 0"
          label="主观题(含填空)"
          :value="fmtOverall(data.score_subjective)"
          :unit="`/ ${data.total_subjective}`"
          tone="warning"
        />
        <MetricCard
          label="总分"
          :value="fmtOverall(data.score_total)"
          :unit="`/ ${data.total_objective + data.total_subjective}`"
          tone="brand"
        />
        <MetricCard label="用时" :value="fmtDuration(data.duration_seconds)" />
      </MetricGrid>

      <section v-for="g in groups" :key="g.key" class="rv-section">
        <div class="rv-section-head">
          <span>{{ g.label }}</span>
          <span class="rv-section-count mono">{{ g.items.length }} 题</span>
        </div>
        <div class="rv-list">
          <article
            v-for="(q, i) in g.items"
            :key="q.question_id"
            class="rv-item"
          >
            <div class="rv-item-head">
              <span class="rv-no mono">{{
                String(i + 1).padStart(2, "0")
              }}</span>
              <span :class="['rv-badge', `tone-${itemBadge(q).tone}`]">{{
                itemBadge(q).text
              }}</span>
              <span v-if="q.type === 'multi_choice'" class="rv-rule">
                {{ multiRuleText(q) }}
              </span>
            </div>

            <div class="rv-title">{{ q.title }}</div>
            <img
              v-if="q.title_image_url"
              :src="q.title_image_url"
              class="rv-img"
              alt="题图"
            />

            <!-- 单选 -->
            <div v-if="q.type === 'single_choice'" class="rv-line">
              <span
                >{{ answerLabel }}
                <strong class="mono">{{
                  q.your_answer_key || "未作答"
                }}</strong></span
              >
              <span class="rv-sep">·</span>
              <span
                >正确答案
                <strong class="mono">{{
                  q.correct_answer_key_displayed || "—"
                }}</strong></span
              >
            </div>

            <!-- 多选 -->
            <div v-else-if="q.type === 'multi_choice'" class="rv-line">
              <span
                >{{ answerLabel }}
                <strong class="mono">{{
                  formatKeys(q.your_answer_keys)
                }}</strong></span
              >
              <span class="rv-sep">·</span>
              <span
                >正确答案
                <strong class="mono">{{
                  formatKeys(q.correct_keys_displayed)
                }}</strong></span
              >
            </div>

            <!-- 填空 -->
            <div v-else-if="q.type === 'fill_blank'" class="rv-block-group">
              <div class="rv-block">
                <div class="rv-block-label">{{ answerLabel }}</div>
                <pre class="rv-pre">{{
                  formatBlanks(q.your_answer_blanks)
                }}</pre>
              </div>
              <div class="rv-block">
                <div class="rv-block-label">正确答案</div>
                <pre class="rv-pre ref">{{
                  formatBlanks(q.blanks, "未配置参考答案")
                }}</pre>
              </div>
            </div>

            <!-- 主观题 -->
            <div v-else class="rv-block-group">
              <div class="rv-block">
                <div class="rv-block-label">{{ answerLabel }}</div>
                <pre class="rv-pre">{{
                  q.your_answer_text || "（未作答）"
                }}</pre>
              </div>
            </div>

            <!-- 选项内容(单选/多选):后端已按显示序发回,键与上面的 A/B/C 一致 -->
            <ul
              v-if="isChoice(q) && q.options && q.options.length"
              class="rv-options"
            >
              <li
                v-for="o in q.options"
                :key="o.key"
                class="rv-option"
                :class="optionMark(q, o.key)?.tone"
              >
                <span class="rv-option-key mono">{{ o.key }}</span>
                <span class="rv-option-text">{{ o.text }}</span>
                <span v-if="optionMark(q, o.key)" class="rv-option-mark">
                  <IconifyIconOffline :icon="optionMark(q, o.key)!.icon" />
                  {{ optionMark(q, o.key)!.text }}
                </span>
              </li>
            </ul>

            <!-- 解析 / 参考答案(客观题也可能填写作解析,设计 §5.5) -->
            <div v-if="q.reference_answer" class="rv-block">
              <div class="rv-block-label">解析 / 参考答案</div>
              <pre class="rv-pre ref">{{ q.reference_answer }}</pre>
            </div>

            <!-- 评分要点 -->
            <div
              v-if="q.rubric_items && q.rubric_items.length"
              class="rv-rubric"
            >
              <div class="rv-block-label">评分要点</div>
              <ul>
                <li v-for="(r, ri) in q.rubric_items" :key="ri">
                  <span>{{ r.criterion }}</span>
                  <span class="mono">{{ r.points }} 分</span>
                </li>
              </ul>
            </div>

            <!-- AI / 人工评语 -->
            <div
              v-if="isAiType(q.type)"
              class="rv-ai"
              :class="{
                failed: q.manual_score == null && q.ai_status === 'failed',
                pending:
                  q.manual_score == null &&
                  (q.ai_status === 'pending' || !q.ai_status)
              }"
            >
              <div class="rv-ai-eyebrow">评阅</div>
              <template v-if="q.manual_score != null">
                <div class="rv-ai-body">
                  人工评分 <strong class="mono">{{ q.manual_score }}</strong> /
                  {{ q.score }} 分
                </div>
                <p v-if="q.reviewer_comment" class="rv-ai-feedback">
                  {{ q.reviewer_comment }}
                </p>
              </template>
              <template v-else-if="q.ai_status === 'graded'">
                <div class="rv-ai-body">
                  AI 评分
                  <strong class="mono">{{ q.ai_score ?? "—" }}</strong> /
                  {{ q.score }} 分
                </div>
                <p v-if="q.ai_feedback" class="rv-ai-feedback">
                  {{ q.ai_feedback }}
                </p>
              </template>
              <template v-else-if="q.ai_status === 'failed'">
                <div class="rv-ai-body">
                  待管理员处理{{ q.ai_feedback ? "：" + q.ai_feedback : "" }}
                </div>
              </template>
              <template v-else>
                <div class="rv-ai-body">判分中…</div>
              </template>
            </div>
          </article>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * 在线考试 · 复盘(STYLE.md §2.2/§4.2/§5.6:PageHeader + MetricCard + hairline)
 * ============================================================ */
.rv-page {
  padding: 0 48px 64px;
  min-height: 100%;
  position: relative;
}
.mono {
  font-family: var(--font-mono);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

.rv-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 16px;
  margin-bottom: 16px;
  background: color-mix(in srgb, var(--warning) 8%, transparent);
  border-left: 3px solid var(--warning);
  border-radius: 0 var(--radius-lg) var(--radius-lg) 0;
  font-size: 13.5px;
  color: var(--ink-body);

  &.danger {
    background: color-mix(in srgb, var(--danger) 8%, transparent);
    border-left-color: var(--danger);
  }
  :deep(svg) {
    width: 16px;
    height: 16px;
    flex-shrink: 0;
  }
}

.rv-metrics {
  margin-bottom: 24px;
}

.rv-section + .rv-section {
  margin-top: 24px;
}
.rv-section-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding: 0 2px 8px;
  font-family: var(--font-sans);
  font-size: 14px;
  font-weight: 600;
  color: var(--ink-strong);
}
.rv-section-count {
  font-size: 12px;
  font-weight: 400;
  color: var(--ink-muted);
}

.rv-list {
  border: 1px solid var(--line);
  border-radius: calc(var(--radius-lg) + 4px);
  overflow: hidden;
  background: var(--surface-panel);
}
.rv-item {
  padding: 16px 18px;
  border-bottom: 1px solid var(--line);
  &:last-child {
    border-bottom: 0;
  }
}
.rv-item-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
}
.rv-no {
  font-size: 12px;
  color: var(--ink-faint);
}
.rv-badge {
  font-family: var(--font-sans);
  font-size: 12px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: calc(var(--radius-lg) + 2px);
}
.tone-muted {
  color: var(--ink-muted);
  background: var(--surface-sunken);
}
.tone-brand {
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 10%, transparent);
}
.tone-success {
  color: var(--success);
  background: color-mix(in srgb, var(--success) 12%, transparent);
}
.tone-warning {
  color: var(--warning);
  background: color-mix(in srgb, var(--warning) 14%, transparent);
}
.tone-danger {
  color: var(--danger);
  background: color-mix(in srgb, var(--danger) 12%, transparent);
}
.rv-rule {
  margin-left: auto;
  font-size: 13.5px;
  color: var(--ink-muted);
}

.rv-title {
  font-size: 14.5px;
  line-height: 1.65;
  color: var(--ink-strong);
  white-space: pre-wrap;
  margin-bottom: 10px;
}
.rv-img {
  display: block;
  max-width: 100%;
  margin: 0 0 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.rv-line {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 13.5px;
  color: var(--ink-body);
  strong {
    color: var(--ink-strong);
  }
}
.rv-sep {
  color: var(--ink-ghost);
}

/* 选项内容:默认中性,只给有徽标的项染色 —— 单选是「我的作答」(红/绿)与「正确答案」(绿);
   多选是选对(绿)/ 漏选(琥珀)/ 错选(红)三态,漏选单独一色才看得出分是怎么丢的。
   radius 沿用本页 HIG 手势(控件 ~10 = --radius-lg + 2)。 */
.rv-options {
  list-style: none;
  margin: 10px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.rv-option {
  display: flex;
  align-items: baseline;
  gap: 10px;
  padding: 8px 12px;
  border: 1px solid var(--line);
  border-radius: calc(var(--radius-lg) + 2px);
  background: var(--surface-panel);
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-body);

  &.right {
    border-color: color-mix(in srgb, var(--success) 45%, var(--line));
    background: color-mix(in srgb, var(--success) 8%, transparent);
    color: var(--ink-strong);
  }
  &.miss {
    border-color: color-mix(in srgb, var(--warning) 55%, var(--line));
    background: color-mix(in srgb, var(--warning) 12%, transparent);
    color: var(--ink-strong);
  }
  &.wrong {
    border-color: color-mix(in srgb, var(--danger) 45%, var(--line));
    background: color-mix(in srgb, var(--danger) 8%, transparent);
    color: var(--ink-strong);
  }
}
.rv-option-key {
  flex-shrink: 0;
  min-width: 1.25em;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ink-muted);
  .rv-option.right & {
    color: var(--success);
  }
  .rv-option.miss & {
    color: var(--warning);
  }
  .rv-option.wrong & {
    color: var(--danger);
  }
}
.rv-option-text {
  flex: 1;
  white-space: pre-wrap;
  word-break: break-word;
}
.rv-option-mark {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  align-self: center;
  font-family: var(--font-sans);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  .rv-option.right & {
    color: var(--success);
  }
  .rv-option.miss & {
    color: var(--warning);
  }
  .rv-option.wrong & {
    color: var(--danger);
  }
  :deep(svg) {
    width: 13px;
    height: 13px;
  }
}

.rv-block-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.rv-block + .rv-block,
.rv-block-group + .rv-block,
.rv-block-group + .rv-rubric,
.rv-block + .rv-rubric {
  margin-top: 8px;
}
.rv-block-label {
  font-size: 11.5px;
  letter-spacing: 0.04em;
  color: var(--ink-faint);
  margin-bottom: 4px;
}
.rv-pre {
  margin: 0;
  padding: 8px 10px;
  background: var(--surface-sunken);
  border-radius: var(--radius-md);
  font-family: var(--font-sans);
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-body);
  white-space: pre-wrap;
  word-break: break-word;

  &.ref {
    background: color-mix(in srgb, var(--brand-600) 5%, transparent);
    color: var(--ink-strong);
  }
}

.rv-rubric {
  ul {
    margin: 0;
    padding-left: 18px;
    font-size: 13.5px;
    color: var(--ink-body);
    li {
      display: flex;
      justify-content: space-between;
      gap: 8px;
      padding: 2px 0;
    }
  }
}

.rv-ai {
  margin-top: 10px;
  padding: 10px 12px;
  background: color-mix(in srgb, var(--brand-600) 5%, transparent);
  border-left: 3px solid var(--brand-600);
  border-radius: 0 var(--radius-md) var(--radius-md) 0;

  &.pending {
    background: color-mix(in srgb, var(--warning) 8%, transparent);
    border-left-color: var(--warning);
  }
  &.failed {
    background: color-mix(in srgb, var(--danger) 8%, transparent);
    border-left-color: var(--danger);
  }
}
.rv-ai-eyebrow {
  font-size: 11px;
  letter-spacing: 0.08em;
  color: var(--ink-faint);
  margin-bottom: 4px;
}
.rv-ai-body {
  font-size: 13.5px;
  color: var(--ink-strong);
  strong {
    color: var(--brand-600);
  }
}
.rv-ai-feedback {
  margin: 6px 0 0;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-body);
  white-space: pre-wrap;
}

@media (max-width: 720px) {
  .rv-page {
    padding: 0 16px 48px;
  }
}

@media (max-width: 760px) {
  /* ---------- 手机端触控目标(移动端适配方案 §5-12 / §3.1) ----------
   * 375px 下本页已无横向溢出(实测 scrollWidth == innerWidth:rv-pre / rv-option-text 都有
   * word-break,MetricGrid ≤640 已收成两列)。只补触控尺寸:el-button 默认高 32,低于 44。
   * 断点 760 = layout/index.vue ResizeObserver 判定 mobile 的阈值;上面 720 块保持原样。
   *
   * 注释写在块内:本文件 <style> 顶层已有注释,stylelint order/order 已在报错,
   * --fix 会把 @media 全部提到基础规则之上(既有行为,非本次引入)。这一条不受影响 ——
   * min-height 与 Element Plus 的 height 是不同属性,不参与同属性层叠。 */
  :deep(.el-button) {
    min-height: 44px;
  }
}
</style>
