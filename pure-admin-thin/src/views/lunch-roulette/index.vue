<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import {
  LUNCH_OPTIONS,
  LUNCH_POOL_TOTAL,
  rollLunchOption,
  type LunchOption
} from "./lunch-options";
import { CUT_OPTIONS, CUT_POOL_TOTAL, rollCutOption } from "./cut-options";

defineOptions({ name: "LunchRoulette" });

/* ------------------------------------------------------------------ *
 * 午餐时刻表 —— Solari 翻页牌(split-flap)。
 * 按「发车」→ 每个字格独立哗啦啦翻字 → 从左到右错峰定格成菜名。
 * 翻页机构是纯 CSS 3D:每格 4 层(静态上/下半 + 翻落的旧上半 + 翻起的新下半),
 * JS 只负责每 FLIP_MS 提交一次字符并给动画层换 key 重启动画,零依赖。
 * ------------------------------------------------------------------ */

const IDLE_TEXT = "今天吃什么";
const CUT_IDLE_TEXT = "减脂吃什么";
const FLIP_MS = 80; // 单次翻页时长,与 CSS --flip 同步
const BASE_TICKS = 8; // 第一格翻多少次后定格
const MIN_CELLS = 5; // 字段最小格数,短菜名两侧补空白格(真实站牌就是定宽字段)

interface FlapCell {
  cur: string; // 当前显示的字
  next: string; // 正在翻出来的字
  tick: number; // 每翻一次 +1,用作动画层的 key(强制重启动画)
  live: boolean; // 是否处于翻动中
}

const cells = ref<FlapCell[]>([]);
const rolling = ref(false);
const cutMode = ref(false); // 减脂班次:换一整池带配料克数的食谱
const revealed = ref(false);
const winner = ref<LunchOption | null>(null);
const history = ref<LunchOption[]>([]);
const now = ref(new Date());

const timers = new Set<number>();
let clockTimer = 0;
const reduceMotion =
  typeof matchMedia === "function"
    ? matchMedia("(prefers-reduced-motion: reduce)")
    : null;

/* 翻动过程中乱闪的字,取自真实菜名字库 —— 糊掉的那一瞬也全是吃的 */
const CHAR_POOL = Array.from(
  new Set([...LUNCH_OPTIONS, ...CUT_OPTIONS].flatMap(opt => [...opt.name]))
).filter(ch => ch.trim().length > 0);

function randChar(): string {
  return CHAR_POOL[Math.floor(Math.random() * CHAR_POOL.length)];
}

/* ===================== 展示文案 ===================== */
const recent = computed(() => history.value.slice(0, 5));

const statusText = computed(() => {
  if (rolling.value) return "检票中";
  return winner.value ? "已发车" : "候车中";
});

const btnLabel = computed(() => {
  if (rolling.value) return "检票中";
  return winner.value ? "再发一班" : "发车";
});

const poolTotal = computed(() =>
  cutMode.value ? CUT_POOL_TOTAL : LUNCH_POOL_TOTAL
);

const signSub = computed(() =>
  cutMode.value ? "LOW-CAL DEPARTURES" : "LUNCH DEPARTURES"
);

const destText = computed(() =>
  winner.value && revealed.value
    ? winner.value.category
    : `${poolTotal.value} 个目的地候选`
);

const noteText = computed(() => {
  if (winner.value && revealed.value) return winner.value.vibe;
  return cutMode.value
    ? "按下发车,让运气替你安排今天这几百千卡"
    : "按下发车,把选择困难交给运气";
});

/* 配料单只跟着「这道菜自己带没带食谱」走 —— 于是从历史里翻回一道减脂餐时,
 * 哪怕当前挂着常规班次,它的克数也照样在。 */
const recipe = computed(() =>
  winner.value && revealed.value ? (winner.value.recipe ?? null) : null
);

const liveText = computed(() => {
  if (!winner.value || !revealed.value) return "";
  const base = `今天的午餐:${winner.value.name},${winner.value.category}`;
  const r = recipe.value;
  if (!r) return base;
  const parts = r.parts.map(p => `${p.food} ${p.grams} 克`).join("、");
  return `${base}。合计约 ${r.kcal} 千卡,蛋白质 ${r.protein} 克、脂肪 ${r.fat} 克、碳水 ${r.carb} 克。配料:${parts}`;
});

function pad(n: number): string {
  return n < 10 ? `0${n}` : `${n}`;
}

const clockText = computed(() => {
  const d = now.value;
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
});

const departText = computed(() => {
  const d = now.value;
  const noon = new Date(d);
  noon.setHours(12, 0, 0, 0);
  const diff = noon.getTime() - d.getTime();
  if (diff <= 0) return "本班已发车";
  const mins = Math.ceil(diff / 60000);
  if (mins >= 60) return `距发车 ${Math.floor(mins / 60)} 小时 ${mins % 60} 分`;
  return `距发车 ${mins} 分`;
});

/* ===================== 翻页引擎 ===================== */
function setTimer(fn: () => void, ms: number) {
  const id = window.setTimeout(() => {
    timers.delete(id);
    fn();
  }, ms);
  timers.add(id);
  return id;
}

function hardReset() {
  timers.forEach(id => window.clearTimeout(id));
  timers.clear();
}

// 菜名居中,不足 MIN_CELLS 的两侧补空白格
function fieldChars(text: string): string[] {
  const chars = [...text];
  const gap = MIN_CELLS - chars.length;
  if (gap <= 0) return chars;
  const left = Math.floor(gap / 2);
  return [
    ...Array<string>(left).fill(" "),
    ...chars,
    ...Array<string>(gap - left).fill(" ")
  ];
}

// 直接定格(降级 / 回看历史用)
function setBoardText(text: string) {
  cells.value = fieldChars(text).map(ch => ({
    cur: ch,
    next: ch,
    tick: 0,
    live: false
  }));
}

/**
 * 翻到 text。每格独立跑自己的节拍,第 i 格多翻 i × per 次 —— 于是定格从左往右
 * 依次落定,形成时刻表那种「哗啦啦……啪、啪、啪」的错峰收尾。
 */
function runBoard(
  text: string,
  onDone: () => void,
  base = BASE_TICKS,
  perMax = 8
) {
  const chars = fieldChars(text);
  const per = Math.min(perMax, Math.max(3, Math.round(30 / chars.length)));

  cells.value = chars.map((_, i) => ({
    cur: cells.value[i]?.cur ?? randChar(),
    next: randChar(),
    tick: 0,
    live: true
  }));

  let landed = 0;
  chars.forEach((ch, i) => {
    const total = base + i * per;
    let k = 0;
    const step = () => {
      const cell = cells.value[i];
      if (!cell) return;
      cell.cur = cell.next; // 提交刚翻完的这一页
      k += 1;
      if (k >= total) {
        cell.live = false;
        landed += 1;
        if (landed === chars.length) onDone();
        return;
      }
      cell.next = k === total - 1 ? ch : randChar(); // 倒数第二翻开始压最终字
      cell.tick += 1;
      setTimer(step, FLIP_MS);
    };
    setTimer(step, FLIP_MS);
  });
}

/* ===================== 发车流程 ===================== */
function vibrate(pattern: number | number[]) {
  if (reduceMotion?.matches) return;
  try {
    navigator.vibrate?.(pattern);
  } catch {
    /* iOS Safari 不支持,静默跳过 */
  }
}

function pushHistory(opt: LunchOption) {
  history.value = [opt, ...history.value].slice(0, 10);
}

function land(opt: LunchOption) {
  winner.value = opt;
  rolling.value = false;
  revealed.value = true;
  pushHistory(opt);
  vibrate([16, 26, 16]);
}

function depart() {
  if (rolling.value) return;
  hardReset();

  // 先锁结果,并躲开上一次那道菜(免得看起来像没抽)
  const roll = cutMode.value ? rollCutOption : rollLunchOption;
  const last = winner.value;
  let next = roll();
  for (let i = 0; i < 8 && last && next.id === last.id; i++) {
    next = roll();
  }

  revealed.value = false;
  vibrate(14);

  if (reduceMotion?.matches) {
    setBoardText(next.name);
    land(next);
    return;
  }

  rolling.value = true;
  runBoard(next.name, () => land(next));
}

function recall(opt: LunchOption) {
  if (rolling.value) return;
  hardReset();
  setBoardText(opt.name);
  winner.value = opt;
  revealed.value = true;
}

function showIdle() {
  const text = cutMode.value ? CUT_IDLE_TEXT : IDLE_TEXT;
  if (reduceMotion?.matches) {
    setBoardText(text);
  } else {
    // 进场 / 换班次都翻一小段:一眼说明这块牌子是会翻字的
    runBoard(text, () => undefined, 3, 3);
  }
}

// 换班次 = 换一整池菜,上一班的结果就不再算数,牌子退回候车态
function setMode(cut: boolean) {
  if (rolling.value || cutMode.value === cut) return;
  hardReset();
  cutMode.value = cut;
  winner.value = null;
  revealed.value = false;
  showIdle();
}

onMounted(() => {
  showIdle();
  clockTimer = window.setInterval(() => (now.value = new Date()), 1000);
});

onBeforeUnmount(() => {
  window.clearInterval(clockTimer);
  hardReset();
});
</script>

<template>
  <main class="lunch-page">
    <div class="station">
      <header class="sign">
        <h1 class="sign-title">午餐时刻表</h1>
        <span class="sign-sub">{{ signSub }}</span>
      </header>

      <section class="board" :class="{ 'has-slip': recipe }">
        <div class="rail rail--top">
          <span class="status">
            <i class="status-dot" :class="{ 'is-live': rolling }" />
            {{ statusText }}
          </span>
          <span class="mode" role="group" aria-label="班次">
            <button
              class="mode-btn"
              type="button"
              :class="{ 'is-on': !cutMode }"
              :aria-pressed="!cutMode"
              :disabled="rolling"
              @click="setMode(false)"
            >
              常规
            </button>
            <button
              class="mode-btn"
              type="button"
              :class="{ 'is-on': cutMode }"
              :aria-pressed="cutMode"
              :disabled="rolling"
              @click="setMode(true)"
            >
              减脂
            </button>
          </span>
          <span class="clock">
            <b>{{ clockText }}</b>
            <em>{{ departText }}</em>
          </span>
        </div>

        <div class="stage">
          <div
            class="flaps"
            :style="{ '--n': cells.length, '--flip': `${FLIP_MS}ms` }"
            aria-hidden="true"
          >
            <div v-for="(c, i) in cells" :key="i" class="flap">
              <span class="face face--top"
                ><i>{{ c.live ? c.next : c.cur }}</i></span
              >
              <span class="face face--bottom"
                ><i>{{ c.cur }}</i></span
              >
              <span v-if="c.live" :key="c.tick" class="leaves">
                <span class="leaf leaf--top"
                  ><i>{{ c.cur }}</i></span
                >
                <span class="leaf leaf--bottom"
                  ><i>{{ c.next }}</i></span
                >
              </span>
            </div>
          </div>

          <p class="note" :class="{ 'is-hidden': rolling }">{{ noteText }}</p>

          <section v-if="recipe" class="slip">
            <header class="slip-head">
              <span class="slip-label">配料单 · 一人份</span>
              <span class="slip-kcal"
                ><b>{{ recipe.kcal }}</b> kcal</span
              >
            </header>

            <ul class="slip-list">
              <li v-for="p in recipe.parts" :key="p.food" class="slip-row">
                <span class="sl-food">{{ p.food }}</span>
                <i class="sl-lead" />
                <span class="sl-gram">{{ p.grams }} g</span>
                <span class="sl-kcal">{{ p.kcal }} <em>kcal</em></span>
              </li>
            </ul>

            <p class="slip-macro">
              <span
                >蛋白 <b>{{ recipe.protein }}</b> g</span
              >
              <span
                >脂肪 <b>{{ recipe.fat }}</b> g</span
              >
              <span
                >碳水 <b>{{ recipe.carb }}</b> g</span
              >
            </p>

            <p class="slip-tip">{{ recipe.tip }}</p>
            <p class="slip-fine">成分取常见食物近似值,娱乐向,不作营养建议</p>
          </section>
        </div>

        <div class="rail rail--bottom">
          <span class="dest">{{ destText }}</span>
          <span v-if="winner && revealed" class="tags">
            <span
              v-for="(tag, i) in winner.tags"
              :key="tag"
              class="tag"
              :style="{ '--ti': i }"
              >{{ tag }}</span
            >
          </span>
        </div>
      </section>

      <div class="controls">
        <button
          class="depart"
          type="button"
          :disabled="rolling"
          :aria-busy="rolling"
          @click="depart"
        >
          {{ btnLabel }}
        </button>

        <div v-if="recent.length" class="recent">
          <span class="recent-label">最近</span>
          <button
            v-for="(item, index) in recent"
            :key="`${item.id}-${index}`"
            class="recent-chip"
            type="button"
            :class="{ 'is-cut': item.recipe }"
            :title="
              item.recipe
                ? `${item.name} · ${item.category} · 约 ${item.recipe.kcal} kcal`
                : `${item.name} · ${item.category}`
            "
            @click="recall(item)"
          >
            {{ item.name }}
          </button>
        </div>
        <p v-else class="recent-hint">还没发过车,按一下试试</p>
      </div>
    </div>

    <p class="sr-live" aria-live="polite">{{ liveText }}</p>
  </main>
</template>

<style scoped lang="scss">
/* 页面外壳跟随站点主题(亮/暗自动切),翻页牌本体是一件「设备」,两种主题下
 * 都保持深色机身 —— 就像车站大厅里的那块牌子,不会因为天亮了就变白。 */
.lunch-page {
  box-sizing: border-box;
  display: grid;

  /* 行轨道必须封死在一屏内:留 auto 的话它会被内容(出了配料单的那一屏)撑高,
   * .station 的 max-height:100% 跟着一起长,里面就再也没人肯收缩了 —— 底下的
   * 发车按钮会被 overflow:hidden 切掉。 */
  grid-template-rows: minmax(0, 1fr);
  place-items: center;
  width: 100%;
  height: 100%;
  padding: clamp(14px, 2.4vw, 32px);
  overflow: hidden; /* 单屏,不滚动 */
  background: var(--surface-base);
}

.station {
  display: flex;
  flex-direction: column;
  gap: clamp(14px, 2.4vh, 26px);
  width: 100%;
  max-width: 880px;
  max-height: 100%;
}

/* -------- 站牌标题 -------- */
.sign {
  display: flex;
  gap: 16px;
  align-items: baseline;
  justify-content: space-between;
  padding-inline: 4px;
}

.sign-title {
  margin: 0;
  font-family: var(--font-display);

  /* Smiley Sans 只有一个字重,给 700 会触发合成粗体(字形糊成双影) */
  font-size: clamp(22px, 3.4vw, 30px);
  font-weight: 400;
  line-height: 1.2;
  color: var(--ink-strong);
}

.sign-sub {
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 500;
  color: var(--ink-faint);
  letter-spacing: 0.24em;
  white-space: nowrap;
}

/* -------- 翻页牌机身 -------- */
.board {
  --bd-body-a: #202429;
  --bd-body-b: #14171b;
  --bd-flap-a: #2b3138;
  --bd-flap-b: #1d2127;
  --bd-flap-c: #191d22;
  --bd-flap-d: #23282f;
  --bd-ink: #f5f0e4;
  --bd-amber: #f0aa38;
  --bd-dim: #8d95a1;
  --bd-hair: rgb(255 255 255 / 8%);

  display: flex;
  flex-direction: column;
  gap: clamp(12px, 2vh, 20px);
  min-height: 0; /* 配料单能在矮屏里自己滚,而不是把整页顶出去 */
  padding: clamp(14px, 2.2vw, 22px) clamp(14px, 2.4vw, 26px)
    clamp(12px, 1.8vw, 18px);
  background: linear-gradient(180deg, var(--bd-body-a), var(--bd-body-b));
  border: 1px solid rgb(255 255 255 / 7%);
  border-radius: 20px;
  box-shadow:
    0 26px 60px rgb(10 14 20 / 26%),
    0 2px 8px rgb(10 14 20 / 18%),
    inset 0 1px 0 rgb(255 255 255 / 7%);
}

/* 暗色下页面底也是近黑,机身要比页面亮一档 + 加一圈轮廓光,否则整块牌子会糊进背景 */
html.dark .board {
  --bd-body-a: #23272e;
  --bd-body-b: #171b21;

  border-color: rgb(255 255 255 / 13%);
  box-shadow:
    0 26px 60px rgb(0 0 0 / 60%),
    0 0 0 1px rgb(0 0 0 / 40%),
    inset 0 1px 0 rgb(255 255 255 / 9%);
}

/* -------- 上下信息条 -------- */
.rail {
  display: flex;
  gap: 14px;
  align-items: center;
  justify-content: space-between;
  min-height: 22px;
  font-family: var(--font-mono);
  font-size: 12px;
  letter-spacing: 0.06em;
}

.rail--top {
  padding-bottom: clamp(10px, 1.6vh, 16px);
  border-bottom: 1px solid var(--bd-hair);
}

.rail--bottom {
  padding-top: clamp(10px, 1.6vh, 16px);
  border-top: 1px solid var(--bd-hair);
}

.status {
  display: inline-flex;
  gap: 8px;
  align-items: center;
  font-weight: 600;
  color: var(--bd-amber);
  letter-spacing: 0.16em;
}

.status-dot {
  width: 7px;
  height: 7px;
  background: var(--bd-amber);
  border-radius: 50%;
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--bd-amber) 18%, transparent);

  &.is-live {
    animation: dot-pulse 0.9s ease-in-out infinite;
  }
}

/* 班次拨挡:机身上的一个小开关。强调色仍然只有琥珀这一个 */
.mode {
  display: inline-flex;
  flex: 0 0 auto;
  gap: 2px;
  padding: 2px;
  background: rgb(0 0 0 / 28%);
  border: 1px solid var(--bd-hair);
  border-radius: 999px;
}

.mode-btn {
  height: 24px;
  padding: 0 13px;
  font-family: var(--font-sans);
  font-size: 12.5px;
  font-weight: 600;
  color: var(--bd-dim);
  letter-spacing: 0.06em;
  white-space: nowrap;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: 999px;
  transition:
    color 0.16s ease-out,
    background 0.16s ease-out;

  &:hover:not(:disabled, .is-on) {
    color: var(--bd-ink);
  }

  &:focus-visible {
    outline: none;
    box-shadow: 0 0 0 2px color-mix(in srgb, var(--bd-amber) 55%, transparent);
  }

  &.is-on {
    color: #1b1305;
    background: var(--bd-amber);
  }

  &:disabled {
    cursor: wait;
  }
}

.clock {
  display: inline-flex;
  gap: 12px;
  align-items: baseline;
  color: var(--bd-dim);

  b {
    font-size: 13px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: var(--bd-ink);
  }

  em {
    font-style: normal;
  }
}

.dest {
  font-family: var(--font-sans);
  font-size: 14.5px;
  font-weight: 600;
  color: var(--bd-ink);
  letter-spacing: 0.02em;
}

.tags {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 6px;
  justify-content: flex-end;
}

.tag {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 9px;
  font-size: 12.5px;
  color: var(--bd-dim);
  letter-spacing: 0.04em;
  border: 1px solid rgb(255 255 255 / 12%);
  border-radius: 999px;
  animation: tag-in 0.34s cubic-bezier(0.16, 1, 0.3, 1) both;
  animation-delay: calc(var(--ti) * 70ms);
}

/* -------- 字格矩阵 -------- */
.stage {
  display: flex;
  flex-direction: column;
  gap: clamp(12px, 2vh, 18px);
  align-items: center;
  justify-content: center;
  min-height: 0;
}

.flaps {
  display: grid;
  grid-template-columns: repeat(var(--n, 5), minmax(0, 1fr));
  gap: clamp(4px, 0.7vw, 8px);
  width: 100%;
  max-width: calc(var(--n, 5) * 110px);
  margin-inline: auto;
}

.flap {
  position: relative;
  aspect-ratio: 4 / 5;
  container-type: inline-size;
  border-radius: 8px;
  filter: drop-shadow(0 3px 6px rgb(0 0 0 / 34%));
  perspective: 460px;
}

/* 中缝:翻页牌的签名细节 */
.flap::after {
  position: absolute;
  inset-inline: 0;
  top: 50%;
  z-index: 3;
  height: 2px;
  pointer-events: none;
  content: "";
  background: rgb(0 0 0 / 58%);
  transform: translateY(-1px);
}

.face,
.leaf {
  position: absolute;
  inset-inline: 0;
  height: 50%;
  overflow: hidden;
  backface-visibility: hidden;
}

.face--top,
.leaf--top {
  top: 0;
  background: linear-gradient(180deg, var(--bd-flap-a), var(--bd-flap-b));
  border-radius: 8px 8px 0 0;
  box-shadow: inset 0 1px 0 rgb(255 255 255 / 7%);
}

.face--bottom,
.leaf--bottom {
  bottom: 0;
  background: linear-gradient(180deg, var(--bd-flap-c), var(--bd-flap-d));
  border-radius: 0 0 8px 8px;
  box-shadow: inset 0 -1px 0 rgb(0 0 0 / 34%);
}

/* 字整体在「整格」里居中,再被上下半格各自裁一半 */
.face i,
.leaf i {
  position: absolute;
  inset-inline: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  height: 200%;
  font-family: var(--font-display);
  font-size: 58cqw;
  font-style: normal;
  line-height: 1;
  color: var(--bd-ink);
}

.face--top i,
.leaf--top i {
  top: 0;
}

.face--bottom i,
.leaf--bottom i {
  bottom: 0;
}

.leaves {
  position: absolute;
  inset: 0;
  z-index: 2;
}

.leaf--top {
  transform-origin: bottom center;
  animation: leaf-fall calc(var(--flip, 80ms) * 0.52)
    cubic-bezier(0.36, 0, 0.66, 0.32) both;
}

.leaf--bottom {
  transform-origin: top center;
  animation: leaf-rise calc(var(--flip, 80ms) * 0.52)
    cubic-bezier(0.34, 0.68, 0.4, 1) calc(var(--flip, 80ms) * 0.48) both;
}

/* -------- 牌下一行说明 / 今日文案 -------- */
.note {
  min-height: 1.6em;
  margin: 0;
  font-size: 15px;
  line-height: 1.6;
  color: color-mix(in srgb, var(--bd-ink) 68%, transparent);
  text-align: center;
  opacity: 1;
  transition: opacity 0.24s ease-out;

  &.is-hidden {
    opacity: 0;
  }
}

/* -------- 减脂配料单:机身吐出来的一张小票 -------- */
.slip {
  box-sizing: border-box;
  width: 100%;
  max-width: 640px;
  min-height: 0;
  padding: 10px 16px;
  overflow-y: auto; /* 屏幕矮时小票自己滚,整页仍然单屏不滚 */

  /* 系统默认那条浅色滚动条压在机身上像块脏东西,收成一条暗色细线 */
  scrollbar-color: rgb(255 255 255 / 22%) transparent;
  scrollbar-width: thin;
  background: rgb(0 0 0 / 22%);
  border: 1px solid var(--bd-hair);
  border-radius: 12px;
  animation: slip-in 0.34s cubic-bezier(0.16, 1, 0.3, 1) both;

  &::-webkit-scrollbar {
    width: 6px;
  }

  &::-webkit-scrollbar-track {
    background: transparent;
  }

  &::-webkit-scrollbar-thumb {
    background: rgb(255 255 255 / 22%);
    border-radius: 999px;
  }
}

.slip-head {
  display: flex;
  gap: 12px;
  align-items: baseline;
  justify-content: space-between;
  padding-bottom: 8px;
  border-bottom: 1px dashed rgb(255 255 255 / 14%);
}

.slip-label {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--bd-dim);
  letter-spacing: 0.2em;
}

.slip-kcal {
  font-family: var(--font-mono);
  font-size: 11.5px;
  color: var(--bd-dim);
  letter-spacing: 0.1em;

  b {
    margin-right: 3px;
    font-size: 19px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: var(--bd-amber);
  }
}

.slip-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 28px;
  padding: 0;
  margin: 7px 0 0;
  list-style: none;
}

.slip-row {
  display: flex;
  gap: 8px;
  align-items: baseline;
  min-width: 0;
  font-size: 13.5px;
  line-height: 1.72;
  color: var(--bd-ink);
}

.sl-food {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 小票上那排点线,把菜名和数字连起来 */
.sl-lead {
  flex: 1 1 auto;
  min-width: 10px;
  border-bottom: 1px dotted rgb(255 255 255 / 22%);
  transform: translateY(-4px);
}

.sl-gram,
.sl-kcal {
  flex: 0 0 auto;
  font-family: var(--font-mono);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.sl-kcal {
  min-width: 5em;
  color: var(--bd-dim);
  text-align: right;

  em {
    margin-left: 2px;
    font-size: 10.5px;
    font-style: normal;
    letter-spacing: 0.06em;
  }
}

.slip-macro {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 20px;
  padding-top: 8px;
  margin: 8px 0 0;
  font-size: 13px;
  color: var(--bd-dim);
  border-top: 1px dashed rgb(255 255 255 / 14%);

  b {
    font-family: var(--font-mono);
    font-size: 14.5px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: var(--bd-ink);
  }
}

.slip-tip {
  margin: 7px 0 0;
  font-size: 13.5px;
  line-height: 1.6;
  color: color-mix(in srgb, var(--bd-ink) 74%, transparent);
}

.slip-fine {
  margin: 6px 0 0;
  font-family: var(--font-mono);
  font-size: 10.5px;
  color: color-mix(in srgb, var(--bd-dim) 74%, transparent);
  letter-spacing: 0.04em;
}

/* 出了配料单就把字格收窄一档,给小票腾出高度(单屏不滚是这页的底线) */
.board.has-slip .flaps {
  max-width: calc(var(--n, 5) * 78px);
}

/* -------- 控制区 -------- */
.controls {
  display: flex;
  flex-wrap: wrap;
  gap: 14px 20px;
  align-items: center;
  padding-inline: 4px;
}

.depart {
  flex: 0 0 auto;
  min-height: 56px;
  padding: 0 48px;
  font-family: var(--font-display);
  font-size: 22px;
  font-weight: 400;
  color: #1b1305;
  letter-spacing: 0.14em;
  white-space: nowrap;
  cursor: pointer;
  background: linear-gradient(180deg, #f7bc57, #eba22c);
  border: 0;
  border-radius: 999px;
  box-shadow:
    0 8px 20px rgb(224 155 34 / 30%),
    inset 0 1px 0 rgb(255 255 255 / 42%);
  transition:
    transform 0.14s ease-out,
    box-shadow 0.14s ease-out,
    filter 0.14s ease-out;

  &:hover:not(:disabled) {
    box-shadow:
      0 12px 26px rgb(224 155 34 / 38%),
      inset 0 1px 0 rgb(255 255 255 / 48%);
    transform: translateY(-2px);
  }

  &:active:not(:disabled) {
    transform: translateY(1px) scale(0.985);
  }

  &:focus-visible {
    outline: none;
    box-shadow:
      0 8px 20px rgb(224 155 34 / 30%),
      0 0 0 4px color-mix(in srgb, #eba22c 42%, transparent);
  }

  &:disabled {
    cursor: wait;
    filter: saturate(0.55) brightness(0.94);
  }
}

.recent {
  display: flex;
  flex: 1 1 260px;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  min-width: 0;
}

.recent-label {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--ink-faint);
  letter-spacing: 0.2em;
}

.recent-chip {
  max-width: 10em;
  height: 30px;
  padding: 0 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 13.5px;
  color: var(--ink-body);
  white-space: nowrap;
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 999px;
  transition:
    border-color 0.14s ease-out,
    color 0.14s ease-out,
    transform 0.14s ease-out;

  &:hover,
  &:focus-visible {
    color: var(--ink-strong);
    outline: none;
    border-color: #eba22c;
    transform: translateY(-1px);
  }

  /* 历史里两种班次是混着的,给减脂那几个点一颗琥珀,免得看不出区别 */
  &.is-cut::before {
    display: inline-block;
    width: 5px;
    height: 5px;
    margin-right: 6px;
    vertical-align: 1px;
    content: "";
    background: #eba22c;
    border-radius: 50%;
  }
}

.recent-hint {
  flex: 1 1 auto;
  margin: 0;
  font-size: 13.5px;
  color: var(--ink-faint);
}

.sr-live {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  overflow: hidden;
  white-space: nowrap;
  clip-path: inset(50%);
}

/* -------- keyframes -------- */
@keyframes leaf-fall {
  from {
    transform: rotateX(0deg);
  }

  to {
    transform: rotateX(-90deg);
  }
}

@keyframes leaf-rise {
  from {
    transform: rotateX(90deg);
  }

  to {
    transform: rotateX(0deg);
  }
}

@keyframes dot-pulse {
  0%,
  100% {
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--bd-amber) 18%, transparent);
    opacity: 1;
  }

  50% {
    box-shadow: 0 0 0 6px color-mix(in srgb, var(--bd-amber) 6%, transparent);
    opacity: 0.45;
  }
}

@keyframes slip-in {
  from {
    opacity: 0;
    transform: translateY(-8px);
  }

  to {
    opacity: 1;
    transform: none;
  }
}

@keyframes tag-in {
  from {
    opacity: 0;
    transform: translateY(6px);
  }

  to {
    opacity: 1;
    transform: none;
  }
}

/* -------- 窄屏 -------- */
@media (width <= 720px) {
  .sign-sub {
    display: none;
  }

  .flaps,
  .board.has-slip .flaps {
    max-width: calc(var(--n, 5) * 64px);
  }

  .rail {
    font-size: 11px;
  }

  .mode-btn {
    height: 30px; /* 手指够得着 */
    padding: 0 14px;
  }

  .slip-list {
    grid-template-columns: minmax(0, 1fr);
  }

  .clock em {
    display: none;
  }

  .controls {
    flex-direction: column;
    align-items: stretch;
  }

  .depart {
    width: 100%;
  }

  .recent {
    flex: 0 0 auto; /* 竖排时别再 grow,否则按钮和最近之间被撑出一大片空 */
    justify-content: center;
  }
}

/* -------- 降级:关掉一切非必要动效,结果直出 -------- */
@media (prefers-reduced-motion: reduce) {
  .leaf--top,
  .leaf--bottom,
  .status-dot.is-live,
  .tag,
  .slip {
    animation: none;
  }

  .note {
    transition: none;
  }

  .mode-btn,
  .depart,
  .recent-chip {
    transition: none;

    &:hover:not(:disabled) {
      transform: none;
    }
  }
}
</style>
