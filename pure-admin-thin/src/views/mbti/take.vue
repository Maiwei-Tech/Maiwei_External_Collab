<script setup lang="ts">
// 候选人 / 员工共用的 MBTI 作答页(免登录全屏,STYLE.md §0.4 豁免)。
//
// 鉴权零分支:两个 start 入口(候选人 /api/mbti/start、员工 /api/mbti/my/start)都发
// 同一种 token,本页只认 token,所以登录态和候选人跑的是同一份代码。
//
// ============================================================================
// 2026-08-03 用 taste-skill 做「更大胆」的第二版。Dials: VARIANCE 8 / MOTION 7 / DENSITY 3。
//
// 前提认知:这**不是** landing page,是一件要被连按 32 次的器械。
// taste-skill §13 明写「不适用于多步向导」,用户明确要求仍要用,所以只取它的设计判断
// (§4.3 反居中 / §4.1 字阶 / §5 动效必须有动机 / §6.B 减少动效 / §9 AI tell),
// 不套它的技术栈默认值(React + Tailwind + Motion 在本项目都不成立)。
//
// 「大胆」落在结构和手感上,不落在一次性特效上:第一次惊艳、第三次就烦的动效,
// 在一个要重复 32 次的界面里是负分。四个结构性决定:
//
//   1. **五个散点变成一把刻度尺**。一条轴线贯穿左右两词,5 个停靠点落在线上;
//      选完从**中点朝所选那侧填充**。双极量表的语义第一次被真正画出来了,
//      旧版的散点只是「五个可点的圈」,没有「刻度」的含义。
//   2. **两个词本身可点**(= 选该侧最极端)。命中区从 56px 圆点扩成整块大字。
//   3. **巨大的幽灵题号**从左侧出血,既是非对称锚点(§4.3 反居中)也是位置指示。
//      顺手删掉右上角那个小计数器:同一个意图只留一个标签。
//      (这不是 §9.F 禁的那种 `001 · Capabilities` 装饰小标签。32 题里「我在第几题」
//       是用户数不出来的真实信息,且全页只有这一处。)
//   4. **悬停即预览**填充会走到哪,点下去才落实。
//
// 动效清单(§5「MOTION MUST BE MOTIVATED」:每条都得一句话说清用途):
//   · 填充条从中点弹向所选侧   → 反馈:选了哪边、有多强
//   · 圆点选中弹一下           → 反馈:点到了
//   · 两个词的透明度/缩放变化  → 状态:当前倾向哪边
//   · 卡片方向性滑动           → 叙事:往前走还是往回翻
//   · 幽灵题号位移量更大       → 同上,视差让「翻页」有纵深
//   · 词与刻度尺错峰落位       → 层级:先读词,再看刻度
//   全部纯 CSS(无新依赖),只动 transform / opacity(§6.A),
//   `prefers-reduced-motion` 下整套关掉(§6.B 强制)。
//
// ⚠️ **档位固定 5 档,不要改成 7 档**:OEJTS 的计分键(每维 8–40 分、阈值 24)
//    是按 1..5 定的,换档位分数区间和阈值全部失效。圆点的大小递减只是呈现。
// ============================================================================
import { ref, computed, onMounted, onBeforeUnmount, nextTick } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { mbtiApi, loadSession, saveSession, type MbtiItem } from "@/api/mbti";

defineOptions({ name: "MbtiTake" });

const route = useRoute();
const router = useRouter();
const attemptId = Number(route.params.id);

const loading = ref(true);
const submitting = ref(false);
const items = ref<MbtiItem[]>([]);
const answers = ref<Record<number, number>>({});
const token = ref("");

/**
 * 当前题序号。三段:
 *   -1            = 开场提示页(告诉你接下来要干嘛,并让你先试着点一下)
 *   0..length-1   = 题目
 *   length        = 复核页
 */
const INTRO = -1;
const currentIndex = ref(0);
/** 提示页里那把「样例刻度尺」的值。纯演示,不入库。 */
const demoValue = ref<number | null>(null);
/** 提示页只在真正第一次作答时挡一次,看过就不再挡 */
const INTRO_SEEN_KEY = "maiwei.mbti.introSeen";
/** 转场方向:决定新卡从哪边进、旧卡往哪边出 */
const dir = ref<"next" | "prev">("next");
/** 悬停预览的档位(未点下去时先让用户看到填充会走到哪) */
const hoverValue = ref<number | null>(null);

const SCALE = [1, 2, 3, 4, 5];

const totalCount = computed(() => items.value.length);
const currentItem = computed<MbtiItem | null>(
  () => items.value[currentIndex.value] ?? null
);
const onIntro = computed(() => currentIndex.value === INTRO);
const onReview = computed(
  () => totalCount.value > 0 && currentIndex.value >= totalCount.value
);
const answeredCount = computed(
  () => items.value.filter(it => answers.value[it.no] != null).length
);
const progressPct = computed(() =>
  totalCount.value
    ? Math.round((answeredCount.value / totalCount.value) * 100)
    : 0
);
const missingNos = computed(() =>
  items.value.filter(it => answers.value[it.no] == null).map(it => it.no)
);
const currentValue = computed(() =>
  currentItem.value ? (answers.value[currentItem.value.no] ?? null) : null
);

/** 画填充用的档位:悬停优先(预览),否则用已选的 */
const shownValue = computed(() => hoverValue.value ?? currentValue.value);

/**
 * 刻度尺用 5 等分栅格,所以圆心精确落在 10 / 30 / 50 / 70 / 90 百分位。
 * 填充做成「左右各一条、各自 scaleX」而不是改 left/width:
 * §6.A 只允许动 transform 和 opacity。
 */
function fillScale(side: "l" | "r"): number {
  const v = shownValue.value;
  if (v == null || v === 3) return 0;
  const center = (v - 1) * 20 + 10;
  if (side === "l") return v < 3 ? (50 - center) / 50 : 0;
  return v > 3 ? (center - 50) / 50 : 0;
}
/** 悬停预览是「还没定」的状态,画淡一点,和已确认的选择区分开 */
const fillPreview = computed(
  () => hoverValue.value != null && hoverValue.value !== currentValue.value
);

/** 两个词的强调程度:选了哪边哪边实,另一边退后 */
function poleState(side: "l" | "r"): string {
  const v = shownValue.value;
  if (v == null || v === 3) return "";
  return (side === "l") === v < 3 ? "lead" : "trail";
}

/**
 * 每档的可读描述。**只**用于 title 与 aria-label:界面上不渲染成提示文字
 * (选完就翻页,读不到,弹出来只是闪一下)。
 */
function scaleHint(v: number): string {
  const it = currentItem.value;
  if (!it) return "";
  switch (v) {
    case 1:
      return `很像「${it.left.zh}」`;
    case 2:
      return `偏「${it.left.zh}」`;
    case 3:
      return "两边都有 / 说不好";
    case 4:
      return `偏「${it.right.zh}」`;
    default:
      return `很像「${it.right.zh}」`;
  }
}

// ---------- init ----------
onMounted(async () => {
  const sess = loadSession();
  if (!sess || sess.attempt_id !== attemptId) {
    ElMessage.error("找不到测评会话,请从入口重新开始");
    setTimeout(() => router.push("/mbti/start"), 800);
    return;
  }
  token.value = sess.token;
  try {
    const res = await mbtiApi.resume(attemptId, sess.token);
    if (res.status !== "in_progress") {
      router.push(`/mbti/result/${attemptId}`);
      return;
    }
    items.value = res.items;
    // 后端 JSON 的对象键是字符串,统一转成数字键
    const saved: Record<number, number> = {};
    for (const [k, v] of Object.entries(res.saved_answers || {})) {
      saved[Number(k)] = Number(v);
    }
    answers.value = saved;
    // token 可能在服务端换过(员工端续答会回发同一条),回写一次保持一致
    saveSession({ attempt_id: attemptId, token: res.token });
    token.value = res.token;
    // 续答落到第一道没答的题;全答过了就直接进复核页
    const firstUnanswered = res.items.findIndex(it => saved[it.no] == null);
    const landing = firstUnanswered === -1 ? res.items.length : firstUnanswered;
    // 提示页只挡「真·第一次」:一题没答过、且以前没看过。续答的人直接回到断点。
    const fresh = Object.keys(saved).length === 0;
    let seen = false;
    try {
      seen = localStorage.getItem(INTRO_SEEN_KEY) === "1";
    } catch {
      seen = false;
    }
    currentIndex.value = fresh && !seen ? INTRO : landing;
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "加载测评失败");
    setTimeout(() => router.push("/mbti/start"), 1200);
    return;
  } finally {
    loading.value = false;
  }
});

// ---------- 作答 + 防抖存草稿 ----------
const saveTimers: Record<number, any> = {};
let advanceTimer: any = null;

function pick(value: number) {
  const it = currentItem.value;
  if (!it) return;
  answers.value = { ...answers.value, [it.no]: value };
  hoverValue.value = null;

  if (saveTimers[it.no]) clearTimeout(saveTimers[it.no]);
  saveTimers[it.no] = setTimeout(() => doSave(it.no), 400);

  // 停顿够填充条弹到位、被看见,再交给转场接着走
  if (advanceTimer) clearTimeout(advanceTimer);
  advanceTimer = setTimeout(() => goto(currentIndex.value + 1), 340);
}

async function doSave(no: number) {
  const value = answers.value[no];
  if (value == null || !token.value) return;
  delete saveTimers[no];
  try {
    await mbtiApi.saveAnswer(attemptId, token.value, no, value);
  } catch (e) {
    console.warn("[mbti] save failed", e);
  }
}

/** 提交前把所有还在防抖里的草稿冲出去,否则最后几题会丢。 */
async function flushPending() {
  for (const key of Object.keys(saveTimers)) {
    const no = Number(key);
    clearTimeout(saveTimers[no]);
    await doSave(no);
  }
}

// ---------- 导航 ----------
function goto(index: number) {
  // 下界是 INTRO(-1),不是 0:提示页也是这条流水线上的一站
  if (index < INTRO || index > totalCount.value) return;
  dir.value = index >= currentIndex.value ? "next" : "prev";
  hoverValue.value = null;
  currentIndex.value = index;
}

/** 从提示页进第一题。记下「看过了」,以后不再挡。 */
function startFromIntro() {
  try {
    localStorage.setItem(INTRO_SEEN_KEY, "1");
  } catch {
    /* 隐私模式写不了 localStorage 也不该拦着人答题 */
  }
  goto(0);
}
function prev() {
  if (advanceTimer) clearTimeout(advanceTimer);
  goto(currentIndex.value - 1);
}
function next() {
  if (advanceTimer) clearTimeout(advanceTimer);
  goto(currentIndex.value + 1);
}
function jumpTo(no: number) {
  const i = items.value.findIndex(it => it.no === no);
  if (i >= 0) goto(i);
}

// 键盘:1–5 选档,←/→ 翻页。让连续作答不用一直摸鼠标。
function onKey(e: KeyboardEvent) {
  if (loading.value || submitting.value) return;
  if (onReview.value) return;
  // 提示页只认「回车 / 空格 = 开始」,不该按 1-5 就把样例当答案记下去
  if (onIntro.value) {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      startFromIntro();
    }
    return;
  }
  if (e.key >= "1" && e.key <= "5") {
    e.preventDefault();
    pick(Number(e.key));
  } else if (e.key === "ArrowLeft") {
    prev();
  } else if (e.key === "ArrowRight") {
    next();
  }
}

// ---------- 提交 ----------
async function handleSubmit() {
  if (submitting.value) return;
  if (missingNos.value.length > 0) {
    ElMessage.warning(`还有 ${missingNos.value.length} 题没答,答完才能提交`);
    await nextTick();
    jumpTo(missingNos.value[0]);
    return;
  }
  submitting.value = true;
  try {
    await flushPending();
    await mbtiApi.submit(attemptId, token.value);
    router.push(`/mbti/result/${attemptId}`);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "提交失败");
    submitting.value = false;
  }
}

function beforeUnload(e: BeforeUnloadEvent) {
  if (answeredCount.value > 0 && !submitting.value) {
    e.preventDefault();
    e.returnValue = "测评进行中,确定离开?(进度已保存,回到入口可续答)";
    return e.returnValue;
  }
}
window.addEventListener("beforeunload", beforeUnload);
window.addEventListener("keydown", onKey);

onBeforeUnmount(() => {
  for (const t of Object.values(saveTimers)) clearTimeout(t);
  if (advanceTimer) clearTimeout(advanceTimer);
  window.removeEventListener("beforeunload", beforeUnload);
  window.removeEventListener("keydown", onKey);
});
</script>

<template>
  <div v-loading="loading" class="mt">
    <header class="mt-bar">
      <span class="bar-brand">十六型性格测评</span>
    </header>
    <div class="mt-progress" role="progressbar" :aria-valuenow="progressPct">
      <i
        class="prog-fill"
        :style="{ transform: `scaleX(${progressPct / 100})` }"
      />
    </div>

    <main class="mt-stage">
      <div class="stage-inner">
        <Transition :name="`slide-${dir}`">
          <!-- ==================== 开场提示 ====================
               不用文字描述交互,直接给一把**能点的**样例刻度尺让人试一下:
               这是 taste-skill §9.E 允许的「real component preview」,
               不是用 div 拼出来的假截图。样例值不入库。 -->
          <section v-if="onIntro" key="intro" class="card intro">
            <div class="ghost" aria-hidden="true">00</div>

            <h1 class="intro-h">选更像你的那一边</h1>
            <p class="intro-p">
              每题给出一对相反的描述。在中间五档里选一个,越靠边表示越像那一侧。
              凭第一直觉,没有对错。
            </p>

            <div class="rail intro-demo">
              <div class="poles">
                <span class="pole l lead">
                  <span class="pole-zh demo-zh">更像左边</span>
                </span>
                <span class="pole r lead">
                  <span class="pole-zh demo-zh">更像右边</span>
                </span>
              </div>
              <div
                class="scale"
                role="group"
                aria-label="示例刻度尺,可以试着点一下"
                @mouseleave="hoverValue = null"
              >
                <i class="axis" aria-hidden="true" />
                <i
                  class="fill fill-l"
                  :style="{
                    transform: `scaleX(${
                      demoValue && demoValue < 3
                        ? (50 - (demoValue - 1) * 20 - 10) / 50
                        : 0
                    })`
                  }"
                  aria-hidden="true"
                />
                <i
                  class="fill fill-r"
                  :style="{
                    transform: `scaleX(${
                      demoValue && demoValue > 3
                        ? ((demoValue - 1) * 20 + 10 - 50) / 50
                        : 0
                    })`
                  }"
                  aria-hidden="true"
                />
                <button
                  v-for="v in SCALE"
                  :key="v"
                  type="button"
                  :class="['stop', `s-${v}`, { on: demoValue === v }]"
                  :aria-pressed="demoValue === v"
                  @click="demoValue = v"
                >
                  <i class="dot" aria-hidden="true" />
                  <span class="sr-only">示例第 {{ v }} 档</span>
                </button>
              </div>
              <p class="intro-try">
                {{ demoValue ? "就是这样。整条竖带都可以点。" : "试着点一下" }}
              </p>
            </div>

            <button class="go" @click="startFromIntro">
              开始，共 {{ totalCount }} 题
            </button>
          </section>

          <!-- ==================== 单题 ==================== -->
          <section v-else-if="currentItem" :key="currentIndex" class="card">
            <!-- 幽灵题号:非对称锚点 + 「我在第几题」。全页唯一的位置指示。 -->
            <div class="ghost" aria-hidden="true">
              {{ String(currentIndex + 1).padStart(2, "0") }}
            </div>
            <p class="sr-only">
              第 {{ currentIndex + 1 }} 题,共 {{ totalCount }} 题
            </p>

            <div class="rail">
              <!-- 两个词本身可点 = 选该侧最极端,命中区从圆点扩成整块大字 -->
              <div class="poles">
                <button
                  type="button"
                  :class="['pole', 'l', poleState('l')]"
                  :title="scaleHint(1)"
                  @click="pick(1)"
                  @mouseenter="hoverValue = 1"
                  @mouseleave="hoverValue = null"
                >
                  <span class="pole-zh">{{ currentItem.left.zh }}</span>
                  <span class="pole-en">{{ currentItem.left.en }}</span>
                </button>
                <button
                  type="button"
                  :class="['pole', 'r', poleState('r')]"
                  :title="scaleHint(5)"
                  @click="pick(5)"
                  @mouseenter="hoverValue = 5"
                  @mouseleave="hoverValue = null"
                >
                  <span class="pole-zh">{{ currentItem.right.zh }}</span>
                  <span class="pole-en">{{ currentItem.right.en }}</span>
                </button>
              </div>

              <!-- 刻度尺:轴线贯穿两词,填充从中点朝所选侧长出去 -->
              <div
                class="scale"
                role="radiogroup"
                :aria-label="`${currentItem.left.zh} 或 ${currentItem.right.zh}`"
                @mouseleave="hoverValue = null"
              >
                <i class="axis" aria-hidden="true" />
                <i
                  class="fill fill-l"
                  :class="{ preview: fillPreview }"
                  :style="{ transform: `scaleX(${fillScale('l')})` }"
                  aria-hidden="true"
                />
                <i
                  class="fill fill-r"
                  :class="{ preview: fillPreview }"
                  :style="{ transform: `scaleX(${fillScale('r')})` }"
                  aria-hidden="true"
                />
                <button
                  v-for="v in SCALE"
                  :key="v"
                  type="button"
                  role="radio"
                  :class="['stop', `s-${v}`, { on: currentValue === v }]"
                  :aria-checked="currentValue === v"
                  :title="scaleHint(v)"
                  @click="pick(v)"
                  @mouseenter="hoverValue = v"
                >
                  <i class="dot" aria-hidden="true" />
                  <span class="sr-only">{{ scaleHint(v) }}</span>
                </button>
              </div>
            </div>

            <div class="nav">
              <button
                v-if="currentIndex > 0"
                type="button"
                class="nav-btn"
                @click="prev"
              >
                上一题
              </button>
              <span v-else class="nav-gap" />
              <span class="nav-tip">凭第一直觉选,没有对错</span>
              <button
                v-if="currentValue"
                type="button"
                class="nav-btn"
                @click="next"
              >
                {{ currentIndex === totalCount - 1 ? "去提交" : "下一题" }}
              </button>
              <span v-else class="nav-gap" />
            </div>
          </section>

          <!-- ==================== 复核页 ==================== -->
          <section v-else-if="onReview" key="review" class="card review">
            <div class="ghost" aria-hidden="true">
              {{
                missingNos.length
                  ? String(missingNos.length).padStart(2, "0")
                  : "OK"
              }}
            </div>
            <h1 class="review-h">
              {{ missingNos.length ? "还差几题" : "32 题都答完了" }}
            </h1>
            <p class="review-p">
              <template v-if="missingNos.length">
                点题号回去补上,补完就能提交。
              </template>
              <template v-else>
                提交后会看到你的四字母类型、四个维度的偏好,以及解读。
              </template>
            </p>

            <div v-if="missingNos.length" class="chips">
              <button
                v-for="no in missingNos"
                :key="no"
                type="button"
                class="chip"
                @click="jumpTo(no)"
              >
                {{ no }}
              </button>
            </div>

            <button
              class="go"
              :disabled="submitting || missingNos.length > 0"
              @click="handleSubmit"
            >
              {{ submitting ? "正在提交" : "提交，看结果" }}
            </button>

            <div class="nav center">
              <button type="button" class="nav-btn" @click="prev">
                回去检查
              </button>
            </div>
          </section>
        </Transition>
      </div>
    </main>

    <footer v-if="currentItem" class="mt-kbd">
      键盘 1-5 选择，左右方向键翻题
    </footer>
  </div>
</template>

<style scoped lang="scss">
@use "./theme.scss" as t;

.mt {
  @include t.mbti-theme;
  @include t.mbti-type;

  min-height: 100dvh;
  display: flex;
  flex-direction: column;
  background: var(--c-bg);
  color: var(--c-ink);
  overflow-x: hidden; /* 幽灵题号故意出血,别让它撑出横向滚动 */
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

/* ---------- 顶部 ---------- */
.mt-bar {
  flex: none;
  padding: 20px 36px 14px;
}
.bar-brand {
  font-size: 13.5px;
  color: var(--c-muted);
}
.mt-progress {
  flex: none;
  height: 2px;
  background: var(--c-line);
}
.prog-fill {
  display: block;
  height: 100%;
  transform-origin: left;
  background: linear-gradient(90deg, var(--c-brand), var(--c-pole-b));
  transition: transform 0.45s cubic-bezier(0.22, 0.61, 0.36, 1);
}

/* ---------- 舞台 ---------- */
.mt-stage {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 36px 40px;
}
.stage-inner {
  position: relative;
  width: 100%;
  max-width: 760px;
}
.card {
  position: relative;
  width: 100%;
  min-height: 380px;
  display: flex;
  flex-direction: column;
  justify-content: center;
}

/* ---------- 幽灵题号:非对称锚点(§4.3 反居中) ---------- */
.ghost {
  @include t.mbti-mono;

  position: absolute;
  left: -0.14em;
  top: 50%;
  z-index: 0;
  transform: translateY(-58%);
  font-size: clamp(160px, 26vw, 300px);
  font-weight: 700;
  line-height: 0.8;
  letter-spacing: -0.05em;
  color: var(--c-ink);
  opacity: 0.045;
  pointer-events: none;
  user-select: none;
}

/* ---------- 词 + 刻度尺共用同一条 rail ---------- */
.rail {
  position: relative;
  z-index: 1;
  width: 100%;
}
.poles {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 30px;
  margin-bottom: 46px;
}
.pole {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-width: 46%;
  padding: 0;
  border: 0;
  background: none;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition:
    opacity 0.28s ease,
    transform 0.28s cubic-bezier(0.22, 0.61, 0.36, 1);

  &.r {
    align-items: flex-end;
    text-align: right;
  }

  /* 选中侧压实、另一侧退后:状态一眼可读 */
  &.lead {
    opacity: 1;
  }
  &.trail {
    opacity: 0.34;
    transform: scale(0.97);
  }
  &:hover .pole-zh {
    text-decoration: underline;
    text-decoration-thickness: 2px;
    text-underline-offset: 6px;
  }
  &:focus-visible {
    outline: 2px solid var(--c-brand);
    outline-offset: 6px;
    border-radius: 4px;
  }
}
.pole-zh {
  font-size: clamp(28px, 4.4vw, 50px);
  font-weight: 600;
  line-height: 1.14;
  letter-spacing: -0.03em;
  color: var(--c-ink);
  overflow-wrap: anywhere;
}
.pole-en {
  font-size: 13px;
  color: var(--c-faint);
  overflow-wrap: anywhere;
}

/* ---------- 刻度尺 ---------- */
.scale {
  position: relative;
  display: grid;
  grid-template-columns: repeat(5, 1fr);
  align-items: center;
  /* 高度 = 命中带的高度。5 条带子铺满这块矩形,桌面上每条约 150×92 */
  height: 92px;
}
/* 轴线贯穿整条 rail,一直伸到两个词底下:词和刻度是一体的,不会「错开」 */
.axis {
  position: absolute;
  top: 50%;
  right: 0;
  left: 0;
  height: 2px;
  margin-top: -1px;
  background: var(--c-line);
}
/* 填充:左右各一条,各自 scaleX。只动 transform(§6.A) */
.fill {
  position: absolute;
  top: 50%;
  height: 4px;
  margin-top: -2px;
  border-radius: 2px;
  transition:
    transform 0.42s cubic-bezier(0.2, 1.12, 0.4, 1),
    opacity 0.2s ease;
}
.fill-l {
  left: 0;
  width: 50%;
  background: var(--c-brand);
  transform-origin: right center;
}
.fill-r {
  left: 50%;
  width: 50%;
  background: var(--c-pole-b);
  transform-origin: left center;
}
.fill.preview {
  opacity: 0.4;
}

/* 命中区 = 整个栅格列(一条竖带),不是那颗小圆。
   圆点只是「视觉标记」,真正可点的是它所在的整块矩形:
   5 条带子把刻度尺铺满,鼠标落在哪一段都有反应,不用去瞄圆心。 */
.stop {
  display: grid;
  place-items: center;
  justify-self: stretch;
  width: 100%;
  height: 100%;
  padding: 0;
  border: 0;
  border-radius: var(--r-chip);
  background: none;
  cursor: pointer;
  transition: background 0.16s ease;

  &:hover {
    background: color-mix(in srgb, var(--c-ink) 4%, transparent);
  }

  &:focus-visible {
    outline: 2px solid var(--c-brand);
    outline-offset: 2px;
    border-radius: var(--r-chip);
  }
}
.dot {
  display: block;
  border-radius: 50%;
  /* 不透明底色把轴线挡在圆外,圈内不穿线 */
  background: var(--c-bg);
  border: 2px solid var(--c-line-strong);
  transition:
    transform 0.22s cubic-bezier(0.2, 1.2, 0.4, 1),
    border-color 0.18s ease,
    background 0.18s ease;
}
/* 两端大、中间小:大小本身就在说强度 */
.s-1 .dot,
.s-5 .dot {
  width: 30px;
  height: 30px;
}
.s-2 .dot,
.s-4 .dot {
  width: 22px;
  height: 22px;
}
.s-3 .dot {
  width: 13px;
  height: 13px;
}
.stop:hover .dot {
  transform: scale(1.24);
}
.s-1:hover .dot,
.s-2:hover .dot {
  border-color: var(--c-brand);
}
.s-4:hover .dot,
.s-5:hover .dot {
  border-color: var(--c-pole-b);
}
.s-1.on .dot,
.s-2.on .dot {
  background: var(--c-brand);
  border-color: var(--c-brand);
}
.s-4.on .dot,
.s-5.on .dot {
  background: var(--c-pole-b);
  border-color: var(--c-pole-b);
}
.s-3.on .dot {
  background: var(--c-muted);
  border-color: var(--c-muted);
}
.stop.on .dot {
  animation: pop 0.36s cubic-bezier(0.2, 1.3, 0.4, 1);
}
@keyframes pop {
  0% {
    transform: scale(1);
  }
  45% {
    transform: scale(1.42);
  }
  100% {
    transform: scale(1);
  }
}

/* ---------- 底部导航 ---------- */
.nav {
  position: relative;
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-top: 54px;

  &.center {
    justify-content: center;
    margin-top: 28px;
  }
}
.nav-gap {
  flex: 0 0 88px;
}
.nav-tip {
  font-size: 13.5px;
  color: var(--c-faint);
  text-align: center;
}
.nav-btn {
  flex: none;
  height: 44px;
  padding: 0 18px;
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-control);
  background: transparent;
  font-family: inherit;
  font-size: 14.5px;
  color: var(--c-body);
  cursor: pointer;
  transition:
    border-color 0.16s ease,
    color 0.16s ease,
    transform 0.1s ease;

  &:hover {
    border-color: var(--c-brand);
    color: var(--c-brand);
  }
  &:active {
    transform: translateY(1px);
  }
}

/* ---------- 开场提示 ---------- */
.intro {
  align-items: center;
  text-align: center;
}
.intro-h {
  margin: 0 0 16px;
  font-size: clamp(30px, 4.2vw, 46px);
  font-weight: 600;
  letter-spacing: -0.03em;
}
.intro-p {
  max-width: 30em;
  margin: 0 0 46px;
  font-size: 16px;
  line-height: 1.85;
  color: var(--c-body);
}
.intro-demo {
  max-width: 560px;
}
/* 样例两端的词只是标签,不该跟真题的大字抢分量 */
.demo-zh {
  font-size: clamp(17px, 2.2vw, 21px);
  color: var(--c-muted);
}
.intro-try {
  margin: 6px 0 0;
  font-size: 13.5px;
  color: var(--c-faint);
  transition: color 0.2s ease;
}
.intro .go {
  margin-top: 42px;
}

/* ---------- 复核页 ---------- */
.review {
  align-items: center;
  text-align: center;
}
.review-h {
  margin: 0 0 14px;
  font-size: clamp(30px, 4vw, 44px);
  font-weight: 600;
  letter-spacing: -0.03em;
}
.review-p {
  margin: 0 0 30px;
  font-size: 16px;
  line-height: 1.8;
  color: var(--c-body);
}
.chips {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
  margin-bottom: 32px;
}
.chip {
  @include t.mbti-mono;

  min-width: 46px;
  height: 46px;
  padding: 0 10px;
  border: 1px solid var(--c-warn);
  border-radius: var(--r-control);
  background: var(--c-warn-soft);
  font-size: 14.5px;
  color: var(--c-warn);
  cursor: pointer;
  transition: transform 0.14s ease;

  &:hover {
    transform: translateY(-2px);
  }
}
.go {
  width: 100%;
  max-width: 340px;
  height: 56px;
  border: 0;
  border-radius: var(--r-control);
  background: var(--c-brand);
  font-family: inherit;
  font-size: 16.5px;
  font-weight: 500;
  color: var(--c-brand-ink);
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
    opacity: 0.45;
    cursor: not-allowed;
  }
}

.mt-kbd {
  flex: none;
  padding-bottom: 30px;
  font-size: 12px;
  color: var(--c-faint);
  text-align: center;
}

/* ---------- 转场:新旧同时位移,来去同向 ---------- */
.slide-next-enter-active,
.slide-next-leave-active,
.slide-prev-enter-active,
.slide-prev-leave-active {
  transition:
    opacity 0.3s ease-out,
    transform 0.44s cubic-bezier(0.22, 0.61, 0.36, 1);
}
/* 离场卡片脱离文档流压在原位,两张卡才会真正「同时」动 */
.slide-next-leave-active,
.slide-prev-leave-active {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
}
.slide-next-enter-from {
  opacity: 0;
  transform: translateX(56px);
}
.slide-next-leave-to {
  opacity: 0;
  transform: translateX(-56px);
}
.slide-prev-enter-from {
  opacity: 0;
  transform: translateX(-56px);
}
.slide-prev-leave-to {
  opacity: 0;
  transform: translateX(56px);
}
/* 幽灵题号位移量更大 = 视差,让「翻页」有纵深 */
.slide-next-enter-active .ghost,
.slide-prev-enter-active .ghost,
.slide-next-leave-active .ghost,
.slide-prev-leave-active .ghost {
  transition: transform 0.52s cubic-bezier(0.22, 0.61, 0.36, 1);
}
.slide-next-enter-from .ghost {
  transform: translateY(-58%) translateX(46px);
}
.slide-next-leave-to .ghost {
  transform: translateY(-58%) translateX(-46px);
}
.slide-prev-enter-from .ghost {
  transform: translateY(-58%) translateX(-46px);
}
.slide-prev-leave-to .ghost {
  transform: translateY(-58%) translateX(46px);
}

/* 卡片重建时,词与刻度尺错峰落位:先读词,再看刻度 */
@keyframes rise {
  from {
    opacity: 0;
    transform: translateY(14px);
  }
  to {
    opacity: 1;
    transform: none;
  }
}
.card .pole.l {
  animation: rise 0.44s cubic-bezier(0.22, 0.61, 0.36, 1) both;
}
.card .pole.r {
  animation: rise 0.44s cubic-bezier(0.22, 0.61, 0.36, 1) 0.07s both;
}
.card .scale {
  animation: rise 0.5s cubic-bezier(0.22, 0.61, 0.36, 1) 0.13s both;
}

/* ---------- §6.B 强制:减少动效时整套关掉 ---------- */
@media (prefers-reduced-motion: reduce) {
  .slide-next-enter-active,
  .slide-next-leave-active,
  .slide-prev-enter-active,
  .slide-prev-leave-active,
  .slide-next-enter-active .ghost,
  .slide-prev-enter-active .ghost,
  .slide-next-leave-active .ghost,
  .slide-prev-leave-active .ghost,
  .fill,
  .dot,
  .pole,
  .prog-fill,
  .nav-btn,
  .chip,
  .go {
    transition: none;
  }
  .card .pole.l,
  .card .pole.r,
  .card .scale,
  .stop.on .dot {
    animation: none;
  }
  .stop:hover .dot {
    transform: none;
  }
}

/* ---------- 窄屏:高变化版面塌成单列(§7 MOBILE OVERRIDE) ---------- */
@media (max-width: 760px) {
  .mt-bar {
    padding: 16px 18px 12px;
  }
  .mt-stage {
    padding: 24px 18px;
  }
  .card {
    min-height: 320px;
  }
  .ghost {
    font-size: clamp(120px, 40vw, 190px);
    opacity: 0.05;
  }
  .poles {
    gap: 16px;
    margin-bottom: 34px;
  }
  .pole-zh {
    font-size: clamp(21px, 6.4vw, 30px);
  }
  .pole-en {
    font-size: 11.5px;
  }
  .scale {
    height: 56px;
  }
  .s-1 .dot,
  .s-5 .dot {
    width: 26px;
    height: 26px;
  }
  .s-2 .dot,
  .s-4 .dot {
    width: 19px;
    height: 19px;
  }
  .s-3 .dot {
    width: 12px;
    height: 12px;
  }
  .nav {
    margin-top: 38px;
    flex-wrap: wrap;
  }
  .nav-tip {
    order: 3;
    flex-basis: 100%;
  }
  .nav-gap {
    flex-basis: 0;
  }
  .mt-kbd {
    display: none;
  }
}
</style>
