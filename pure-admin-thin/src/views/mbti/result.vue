<script setup lang="ts">
// MBTI 结果页(候选人 / 员工共用,免登录全屏 —— STYLE.md §0.4 豁免)。
//
// 2026-08-03 用 taste-skill 重做。Dials: VARIANCE 6 / MOTION 4 / DENSITY 3。
//
// 改掉的 AI tell:
//   §4.7 eyebrow 上限:原来 5 条(RESULT / DIMENSIONS / PROFILE / FUNCTIONS / TEAMWORK),
//        5 个内容段落上限是 2 条。**全删** —— 标题本身已经说清是什么了。
//   §4.7 版式重复:原来 5 段全是「小标签 + 竖直堆行」同一个家族。现在 5 段 5 种:
//        非对称头图 / 满宽刻度行 / 非对称双栏 / 阶梯层级 / 2×2 网格。
//   §9.F 装饰:删掉背景十字网格。
//   §9.C 三等分:优势与留意原来是等宽双栏,改成主次分明的非对称。
//   §6.C 深色模式:原来只有浅色。
//
// 四维仍用双极条不用雷达:雷达画的是四个可以同时高的独立维度(DISC 那样),
// 而 MBTI 是四条对立轴,画成雷达在语义上就是错的。
import { ref, computed, onMounted } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import {
  mbtiApi,
  loadSession,
  clearSession,
  type MbtiResult
} from "@/api/mbti";
import {
  DIMENSIONS,
  POLES,
  typeMeta,
  letterNames,
  functionStack,
  bridges
} from "./interpretation";
import { renderShareCard, shareCardFilename } from "./shareCard";

defineOptions({ name: "MbtiResult" });

const route = useRoute();
const router = useRouter();
const attemptId = Number(route.params.id);

const loading = ref(true);
const result = ref<MbtiResult | null>(null);

const meta = computed(() => typeMeta(result.value?.type_code));
const letters = computed(() => letterNames(result.value?.type_code));
const stack = computed(() => functionStack(result.value?.type_code));
const bridgeRows = computed(() => bridges(result.value?.type_code));
const borderlineDims = computed(() =>
  result.value ? DIMENSIONS.filter(d => result.value!.borderline[d.dim]) : []
);

/** 指针位置 = 高位字母的百分比。0% 在最左(低位),100% 在最右(高位)。 */
function highPct(dim: (typeof DIMENSIONS)[number]): number {
  return result.value?.percentages[dim.high] ?? 50;
}
function pickedLetter(dim: (typeof DIMENSIONS)[number]) {
  return result.value?.letters[dim.dim] ?? dim.low;
}

// ---------- 导出长图 ----------
const exporting = ref(false);

async function exportImage() {
  if (!result.value || exporting.value) return;
  exporting.value = true;
  try {
    const blob = await renderShareCard(result.value);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = shareCardFilename(result.value);
    document.body.appendChild(a);
    a.click();
    a.remove();
    // 立刻 revoke 会让部分浏览器的下载拿不到数据,放到下一帧
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    ElMessage.success("长图已保存");
  } catch (e: any) {
    ElMessage.error(e?.message || "导出失败");
  } finally {
    exporting.value = false;
  }
}

function fmtDuration(seconds: number | null): string {
  if (seconds == null) return "";
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m > 0 ? `${m} 分 ${s} 秒` : `${s} 秒`;
}

onMounted(async () => {
  const sess = loadSession();
  if (!sess || sess.attempt_id !== attemptId) {
    ElMessage.error("找不到测评会话,请从入口重新开始");
    setTimeout(() => router.push("/mbti/start"), 800);
    return;
  }
  try {
    result.value = await mbtiApi.result(attemptId, sess.token);
    if (result.value.status === "submitted") clearSession();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "加载结果失败");
  } finally {
    loading.value = false;
  }
});
</script>

<template>
  <div v-loading="loading" class="mr">
    <article v-if="result" class="mr-page">
      <!-- ============ 1. 头图:非对称,类型码是主角 ============ -->
      <header class="hero">
        <div class="hero-code">{{ result.type_code || "" }}</div>
        <div class="hero-meta">
          <h1 v-if="meta" class="hero-nick">{{ meta.nickname }}</h1>
          <p v-if="meta" class="hero-tag">{{ meta.tagline }}</p>
          <p class="hero-letters">{{ letters }}</p>
          <div class="hero-act">
            <button
              v-if="result.type_code"
              type="button"
              class="btn-primary"
              :disabled="exporting"
              @click="exportImage"
            >
              {{ exporting ? "正在生成" : "导出长图" }}
            </button>
            <span class="hero-who">
              {{ result.candidate_name
              }}<template v-if="fmtDuration(result.duration_seconds)">
                &nbsp;·&nbsp;用时 {{ fmtDuration(result.duration_seconds) }}
              </template>
            </span>
          </div>
        </div>
      </header>

      <!-- ============ 2. 四条对立轴:满宽刻度行 ============ -->
      <section class="axes">
        <h2 class="sec-h">四个偏好</h2>
        <div v-for="d in DIMENSIONS" :key="d.dim" class="axis">
          <div class="axis-top">
            <span class="axis-title">{{ d.title }}</span>
            <span class="axis-q">{{ d.question }}</span>
          </div>
          <div class="axis-row">
            <div class="end lo" :class="{ on: pickedLetter(d) === d.low }">
              <span class="end-l">{{ d.low }}</span>
              <span class="end-n">{{ POLES[d.low].name }}</span>
              <span class="end-p">{{ result.percentages[d.low] }}%</span>
            </div>
            <div class="track">
              <i class="track-mid" aria-hidden="true" />
              <i class="track-pin" :style="{ left: highPct(d) + '%' }" />
            </div>
            <div class="end hi" :class="{ on: pickedLetter(d) === d.high }">
              <span class="end-l">{{ d.high }}</span>
              <span class="end-n">{{ POLES[d.high].name }}</span>
              <span class="end-p">{{ result.percentages[d.high] }}%</span>
            </div>
          </div>
          <p class="axis-blurb">{{ POLES[pickedLetter(d)].blurb }}</p>
          <p v-if="result.borderline[d.dim]" class="axis-warn">
            这一维很接近中间线,换个时间重测这个字母可能会变。别把它当成固定标签。
          </p>
        </div>
      </section>

      <!-- ============ 3. 型号解读:非对称双栏(主 7 / 次 5) ============ -->
      <section v-if="meta" class="profile">
        <div class="pf-main">
          <h2 class="sec-h">{{ meta.code }} 是怎么回事</h2>
          <p class="pf-sum">{{ meta.summary }}</p>
          <div class="pf-tip">
            <span class="pf-tip-k">协作提示</span>
            <span>{{ meta.collaboration }}</span>
          </div>
        </div>
        <div class="pf-side">
          <div class="pf-list">
            <h3>可能的优势</h3>
            <ul>
              <li v-for="s in meta.strengths" :key="s">{{ s }}</li>
            </ul>
          </div>
          <div class="pf-list">
            <h3>值得留意</h3>
            <ul>
              <li v-for="w in meta.watchouts" :key="w">{{ w }}</li>
            </ul>
          </div>
        </div>
      </section>

      <!-- ============ 4. 八维功能:阶梯,越靠前越顺手 ============ -->
      <section v-if="stack" class="fns">
        <h2 class="sec-h">你的四层思维习惯</h2>
        <p class="sec-lede">
          从最顺手排到最费劲。它由四个字母直接推出来,不是另外测的。
        </p>
        <ol class="fn-steps">
          <li
            v-for="(s, i) in stack"
            :key="s.fn.code"
            :class="['fn-step', `lv-${i}`]"
          >
            <div class="fn-key">
              <span class="fn-code">{{ s.fn.code }}</span>
              <span class="fn-role">{{ s.roleLabel }}</span>
            </div>
            <div class="fn-body">
              <h3 class="fn-name">{{ s.fn.name }}</h3>
              <p class="fn-blurb">{{ s.fn.blurb }}</p>
              <p class="fn-hint">{{ s.roleHint }}</p>
            </div>
          </li>
        </ol>
      </section>

      <!-- ============ 5. 和别人怎么配合:2×2 网格 ============ -->
      <section v-if="bridgeRows.length" class="bridges">
        <h2 class="sec-h">和别人怎么配合</h2>
        <p class="sec-lede">
          沟通卡壳通常卡在你们不一样的那条轴上。遇到另一边的同事,可以这样调整。
        </p>
        <div class="br-grid">
          <div v-for="b in bridgeRows" :key="b.dim" class="br-cell">
            <div class="br-head">
              <span class="br-mine">{{ b.mine }}</span>
              <span class="br-to">遇上</span>
              <span class="br-theirs">{{ b.theirs }}</span>
              <span class="br-name">{{ b.theirName }}</span>
            </div>
            <p class="br-advice">{{ b.advice }}</p>
          </div>
        </div>
      </section>

      <footer class="mr-foot">
        <p v-if="borderlineDims.length" class="foot-warn">
          有 {{ borderlineDims.length }} 个维度接近临界（{{
            borderlineDims.map(d => `${d.low}/${d.high}`).join("、")
          }}）。这类结果的重测稳定性本来就有限,把它当作聊自己的起点,不是结论。
        </p>
        <p class="foot-note">
          结果仅供自我认知与团队沟通参考,<strong>不作为招聘、晋升、绩效等人事决策依据</strong>。性格偏好本就会随情境和时间变化,换个时间重测结果可能不同。
        </p>
      </footer>
    </article>

    <div v-else-if="!loading" class="mr-empty">
      <h1>没有找到这次测评的结果</h1>
      <button
        type="button"
        class="btn-primary"
        @click="router.push('/mbti/start')"
      >
        回到测评入口
      </button>
    </div>
  </div>
</template>

<style scoped lang="scss">
@use "./theme.scss" as t;

.mr {
  @include t.mbti-theme;
  @include t.mbti-type;

  min-height: 100dvh;
  background: var(--c-bg);
  color: var(--c-ink);
  padding: 0 40px 96px;
}
.mr-page {
  max-width: 1000px;
  margin: 0 auto;
}
.mr-empty {
  max-width: 1000px;
  margin: 0 auto;
  padding-top: 22vh;
  text-align: center;

  h1 {
    font-size: 24px;
    font-weight: 600;
    margin: 0 0 20px;
  }
}

/* 唯一的主按钮样式,全页复用(§4.5 对比度 + 触觉反馈) */
.btn-primary {
  height: 46px;
  padding: 0 22px;
  border: 0;
  border-radius: var(--r-control);
  background: var(--c-brand);
  color: var(--c-brand-ink);
  font-family: inherit;
  font-size: 15px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition:
    filter 0.15s ease,
    transform 0.1s ease;

  &:hover:not(:disabled) {
    filter: brightness(1.08);
  }
  &:active:not(:disabled) {
    transform: translateY(1px);
  }
  &:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
}

/* 段落标题:全页只有这一种,不再给每段戴 mono 小帽子 */
.sec-h {
  margin: 0;
  font-size: clamp(24px, 2.6vw, 31px);
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--c-ink);
}
.sec-lede {
  margin: 12px 0 0;
  max-width: 46em;
  font-size: 15.5px;
  line-height: 1.75;
  color: var(--c-muted);
}

/* ---------- 1. 头图:非对称 ---------- */
.hero {
  display: grid;
  grid-template-columns: auto 1fr;
  align-items: center;
  gap: 52px;
  padding: 92px 0 68px;
  border-bottom: 1px solid var(--c-line);
}
.hero-code {
  @include t.mbti-mono;
  font-size: clamp(76px, 12vw, 148px);
  font-weight: 700;
  line-height: 0.86;
  letter-spacing: -0.04em;
  color: var(--c-brand);
}
.hero-nick {
  margin: 0;
  font-size: clamp(26px, 3vw, 36px);
  font-weight: 600;
  letter-spacing: -0.02em;
}
.hero-tag {
  margin: 8px 0 0;
  font-size: 17px;
  line-height: 1.6;
  color: var(--c-body);
}
.hero-letters {
  margin: 14px 0 0;
  font-size: 14.5px;
  color: var(--c-muted);
}
.hero-act {
  margin-top: 26px;
  display: flex;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
}
.hero-who {
  @include t.mbti-mono;
  font-size: 13px;
  color: var(--c-faint);
}

/* ---------- 2. 四条轴:满宽刻度行 ---------- */
.axes {
  padding: 68px 0 8px;
}
.axis {
  padding: 30px 0;
  border-bottom: 1px solid var(--c-line);

  &:first-of-type {
    margin-top: 26px;
    border-top: 1px solid var(--c-line);
  }
}
.axis-top {
  display: flex;
  align-items: baseline;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 18px;
}
.axis-title {
  font-size: 17px;
  font-weight: 600;
}
.axis-q {
  font-size: 14px;
  color: var(--c-faint);
}
.axis-row {
  display: grid;
  grid-template-columns: 128px 1fr 128px;
  align-items: center;
  gap: 22px;
}
.end {
  display: flex;
  align-items: baseline;
  gap: 8px;
  opacity: 0.4;
  transition: opacity 0.2s ease;

  &.on {
    opacity: 1;
  }
  &.hi {
    justify-content: flex-end;
  }
}
.end-l {
  @include t.mbti-mono;
  font-size: 22px;
  font-weight: 700;
  line-height: 1;
}
/* 左极品牌蓝、右极青。青色只承载「哪一端」的语义,不作装饰外溢(§4.2) */
.lo .end-l {
  color: var(--c-brand);
}
.hi .end-l {
  color: var(--c-pole-b);
}
.end-n {
  font-size: 14px;
  color: var(--c-body);
}
.end-p {
  @include t.mbti-mono;
  font-size: 13px;
  color: var(--c-faint);
}
.track {
  position: relative;
  height: 6px;
  border-radius: 3px;
  background: var(--c-panel-sunken);
}
.track-mid {
  position: absolute;
  left: 50%;
  top: -5px;
  bottom: -5px;
  width: 1px;
  background: var(--c-line-strong);
}
.track-pin {
  position: absolute;
  top: 50%;
  width: 16px;
  height: 16px;
  margin-left: -8px;
  transform: translateY(-50%);
  border-radius: 50%;
  background: var(--c-panel);
  border: 3px solid var(--c-brand);
}
.axis-blurb {
  margin: 18px 0 0;
  font-size: 15px;
  line-height: 1.8;
  color: var(--c-body);
}
.axis-warn {
  margin: 10px 0 0;
  font-size: 14px;
  line-height: 1.7;
  color: var(--c-warn);
}

/* ---------- 3. 型号解读:非对称双栏 ---------- */
.profile {
  display: grid;
  grid-template-columns: 7fr 5fr;
  gap: 64px;
  padding: 76px 0;
  border-bottom: 1px solid var(--c-line);
}
.pf-sum {
  margin: 20px 0 0;
  font-size: 16.5px;
  line-height: 1.9;
  color: var(--c-body);
}
.pf-tip {
  margin-top: 26px;
  padding: 18px 20px;
  border-radius: var(--r-panel);
  background: var(--c-brand-soft);
  font-size: 15px;
  line-height: 1.8;
  color: var(--c-body);
}
.pf-tip-k {
  display: block;
  margin-bottom: 4px;
  font-weight: 600;
  color: var(--c-brand);
}
.pf-side {
  display: flex;
  flex-direction: column;
  gap: 30px;
  padding-top: 8px;
}
.pf-list {
  h3 {
    margin: 0 0 12px;
    font-size: 14px;
    font-weight: 600;
    color: var(--c-muted);
  }
  ul {
    margin: 0;
    padding: 0;
    list-style: none;
  }
  li {
    padding: 11px 0;
    border-top: 1px solid var(--c-line);
    font-size: 15px;
    line-height: 1.7;
    color: var(--c-body);
  }
}

/* ---------- 4. 八维:阶梯 ---------- */
.fns {
  padding: 76px 0;
  border-bottom: 1px solid var(--c-line);
}
.fn-steps {
  margin: 34px 0 0;
  padding: 0;
  list-style: none;
}
.fn-step {
  display: grid;
  grid-template-columns: 132px 1fr;
  gap: 26px;
  padding: 22px 0 22px 22px;
  border-left: 3px solid var(--c-brand);
  border-top: 1px solid var(--c-line);

  /* 层级用「左侧色条浓淡 + 递减缩进」表达,不靠字号乱跳 */
  &.lv-1 {
    border-left-color: color-mix(in srgb, var(--c-brand) 60%, transparent);
    margin-left: 16px;
  }
  &.lv-2 {
    border-left-color: color-mix(in srgb, var(--c-brand) 34%, transparent);
    margin-left: 32px;
  }
  &.lv-3 {
    border-left-color: var(--c-line-strong);
    margin-left: 48px;
  }
}
.fn-key {
  display: flex;
  align-items: baseline;
  gap: 10px;
}
.fn-code {
  @include t.mbti-mono;
  font-size: 21px;
  font-weight: 700;
  color: var(--c-brand);
}
.fn-role {
  font-size: 13.5px;
  color: var(--c-muted);
}
.fn-name {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
}
.fn-blurb {
  margin: 7px 0 0;
  font-size: 15px;
  line-height: 1.8;
  color: var(--c-body);
}
.fn-hint {
  margin: 6px 0 0;
  font-size: 14px;
  line-height: 1.7;
  color: var(--c-faint);
}

/* ---------- 5. 配合建议:2×2 ---------- */
.bridges {
  padding: 76px 0 8px;
}
.br-grid {
  margin-top: 34px;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px;
}
.br-cell {
  padding: 24px 26px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-panel);
  background: var(--c-panel);
}
.br-head {
  display: flex;
  align-items: baseline;
  gap: 9px;
  margin-bottom: 12px;
}
.br-mine,
.br-theirs {
  @include t.mbti-mono;
  font-size: 19px;
  font-weight: 700;
}
.br-mine {
  color: var(--c-faint);
}
.br-theirs {
  color: var(--c-brand);
}
.br-to {
  font-size: 13px;
  color: var(--c-faint);
}
.br-name {
  font-size: 15px;
  font-weight: 600;
  color: var(--c-ink);
}
.br-advice {
  margin: 0;
  font-size: 15px;
  line-height: 1.85;
  color: var(--c-body);
}

/* ---------- 页脚 ---------- */
.mr-foot {
  padding-top: 56px;
}
.foot-warn {
  margin: 0 0 18px;
  padding: 16px 20px;
  border-radius: var(--r-panel);
  background: var(--c-warn-soft);
  font-size: 14.5px;
  line-height: 1.8;
  color: var(--c-warn);
}
.foot-note {
  margin: 0;
  font-size: 14px;
  line-height: 1.85;
  color: var(--c-muted);

  strong {
    color: var(--c-body);
    font-weight: 600;
  }
}

/* ---------- 窄屏:高变化版面一律塌成单列(§7 MOBILE OVERRIDE) ---------- */
@media (max-width: 900px) {
  .profile,
  .br-grid {
    grid-template-columns: 1fr;
    gap: 32px;
  }
  .hero {
    grid-template-columns: 1fr;
    gap: 20px;
    padding: 56px 0 44px;
  }
  .fn-step {
    grid-template-columns: 1fr;
    gap: 10px;

    &.lv-1,
    &.lv-2,
    &.lv-3 {
      margin-left: 0;
    }
  }
}
@media (max-width: 640px) {
  .mr {
    padding: 0 18px 64px;
  }
  .axis-row {
    grid-template-columns: 76px 1fr 76px;
    gap: 12px;
  }
  .end {
    flex-direction: column;
    align-items: flex-start;
    gap: 2px;

    &.hi {
      align-items: flex-end;
    }
  }
  .end-l {
    font-size: 18px;
  }
  .axes,
  .profile,
  .fns,
  .bridges {
    padding: 48px 0;
  }
}
</style>
