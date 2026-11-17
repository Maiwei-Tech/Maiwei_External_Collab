<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch
} from "vue";
import { getSongLyrics } from "@/api/jukebox";
import {
  createLyricsReader,
  resolveFocusIndex,
  type LyricState
} from "./lyrics";
import {
  FOCUS_RATIO,
  interludeGaps,
  isMetaLine,
  depthFor,
  lineProgress
} from "./lyricsTiming";
import { createFollowScroll } from "./followScroll";

const props = defineProps<{
  songId: string;
  position: number;
  duration: number;
  playbackState: string;
  stale?: boolean;
}>();

const emit = defineEmits<{ "has-lines": [boolean] }>();

const state = ref<LyricState>({ loading: false });
const scroller = ref<HTMLElement>();
/** 歌词框的实测高度。首尾撑高按它算 —— 框是弹性的，写死或按视口派生都会脱节。 */
const wellHeight = ref(0);
const following = ref(true);
const entering = ref(false);
let entryTimer: ReturnType<typeof setTimeout> | undefined;
let resizeObserver: ResizeObserver | undefined;

const reader = createLyricsReader(getSongLyrics, value => {
  state.value = value;
});
const follow = createFollowScroll({ focusRatio: FOCUS_RATIO });

const lyrics = computed(() => state.value.data);
const lines = computed(() => lyrics.value?.lines ?? []);
const synced = computed(() => lyrics.value?.synced === true);
const playing = computed(() => props.playbackState === "playing");
const focus = computed(() => resolveFocusIndex(lyrics.value, props.position));

/** 间奏渲染成独立节点，绝不塞回 lines —— 那会打乱下标契约。 */
const gapAfter = computed(() => {
  const map = new Map<number, { from: number; to: number }>();
  for (const gap of interludeGaps(lyrics.value))
    map.set(gap.after, { from: gap.from, to: gap.to });
  return map;
});

/** 当前行的明暗：随这一句的进度从 .90 微升到 1.00。 */
const litOpacity = computed(() => {
  if (focus.value < 0 || !playing.value) return null;
  const ratio = lineProgress(
    lyrics.value,
    focus.value,
    props.position,
    props.duration
  );
  return (0.9 + 0.1 * ratio).toFixed(3);
});

function load(retry = false) {
  if (!document.hidden) void reader.load(props.songId, retry);
}
function visibility() {
  if (document.hidden) reader.cancel();
  else load();
}

async function followFocus() {
  if (!synced.value || focus.value < 0) return;
  await nextTick();
  const container = scroller.value;
  const line = container?.querySelector<HTMLElement>("[aria-current='true']");
  if (container && line) follow.to(container, line, focus.value);
}
function takeOver() {
  if (!synced.value) return;
  follow.takeOver(() => {
    following.value = true;
    void followFocus();
  });
  following.value = false;
}
function backToCurrent() {
  follow.resume();
  following.value = true;
  void followFocus();
}
function onScrollKey(event: KeyboardEvent) {
  if (
    ["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " "].includes(
      event.key
    )
  )
    takeOver();
}

watch(
  () => props.songId,
  () => {
    backToCurrent();
    load();
  }
);
watch(focus, () => void followFocus());
// 切歌后歌词到位：让前几行错峰进场一次，然后把标记摘掉。
watch(lyrics, () => {
  entering.value = true;
  clearTimeout(entryTimer);
  entryTimer = setTimeout(() => (entering.value = false), 1200);
  void followFocus();
});
// 上报给外壳：这首到底有没有词。没词时中栏让给「接下来」，
// 别硬撑一块只写着「暂无歌词」的空面板。加载中不报，免得每次切歌闪一下。
watch([lines, () => state.value.loading], ([rows, loading]) => {
  if (!loading) emit("has-lines", rows.length > 0);
});

watch(scroller, element => {
  resizeObserver?.disconnect();
  if (element && typeof ResizeObserver !== "undefined") {
    resizeObserver = new ResizeObserver(entries => {
      wellHeight.value = Math.round(entries[0]?.contentRect.height ?? 0);
      void followFocus();
    });
    resizeObserver.observe(element);
  }
});

onMounted(() => {
  load();
  document.addEventListener("visibilitychange", visibility);
});
onBeforeUnmount(() => {
  reader.dispose();
  follow.dispose();
  clearTimeout(entryTimer);
  resizeObserver?.disconnect();
  document.removeEventListener("visibilitychange", visibility);
});
</script>

<template>
  <section
    class="lyrics-panel"
    :style="wellHeight ? { '--lyric-h': `${wellHeight}px` } : undefined"
    aria-label="当前歌曲歌词"
  >
    <div class="lyrics-head">
      <button
        v-if="!following && synced"
        type="button"
        class="lyrics-link lyrics-back"
        @click="backToCurrent"
      >
        回到当前歌词
      </button>
    </div>

    <p v-if="state.loading" class="lyrics-note" role="status">正在加载歌词…</p>
    <div v-else-if="state.error" class="lyrics-note" role="status">
      <span>{{ state.error }}</span>
      <button type="button" class="lyrics-link" @click="load(true)">
        重试
      </button>
    </div>
    <p v-else-if="!lines.length" class="lyrics-note">
      {{
        state.data?.message || "这首歌暂无歌词，可能是纯音乐或来源尚未提供。"
      }}
    </p>

    <template v-else>
      <p v-if="!synced" class="lyrics-plainhint">无时间标记 · 手动阅读</p>
      <div
        ref="scroller"
        class="lyrics-well"
        :class="{
          'is-plain': !synced,
          'is-grabbed': !following,
          'is-entering': entering,
          'is-paused': !playing
        }"
        tabindex="0"
        role="region"
        aria-label="歌词内容，可滚动阅读"
        @wheel.passive="takeOver"
        @touchstart.passive="takeOver"
        @keydown="onScrollKey"
      >
        <div class="lyrics-lines">
          <template
            v-for="(line, index) in lines"
            :key="`${index}:${line.time}`"
          >
            <p
              class="lyric-line"
              :class="[
                synced ? 'is-graded' : undefined,
                {
                  'is-blank': !line.text,
                  'is-meta': isMetaLine(line.text, index)
                }
              ]"
              :style="{
                '--d': synced ? depthFor(index, focus) : 0,
                ...(index === focus && litOpacity
                  ? { opacity: litOpacity }
                  : {})
              }"
              :aria-current="index === focus ? 'true' : undefined"
            >
              <span>{{ line.text }}</span>
              <span v-if="line.translation" class="lyric-tr">{{
                line.translation
              }}</span>
            </p>
            <div
              v-if="synced && gapAfter.has(index)"
              class="lyric-gap"
              :class="{
                'is-live':
                  playing &&
                  position > gapAfter.get(index)!.from &&
                  position < gapAfter.get(index)!.to
              }"
              aria-hidden="true"
            >
              <i /><i /><i />
            </div>
          </template>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped lang="scss">
.lyrics-panel {
  display: flex;
  flex-direction: column;
  min-height: 0;

  /* 景深阶梯。亮色是完整定义，暗色只覆写 —— 亮底上低透明度的深字
     比暗底上的白字更难读，所以亮色的下限刻意比暗色高一档。 */
  --ly-0: 0.94;
  --ly-far: 0.2;
  --bl-max: 2.6px;
  --m-lyric-step: 0.2;
  --m-lyric-min: 0.6;
  /* 歌词的行宽。⚠️ 不要写成 `44ch`：ch 按容器自己的字号算，而字号在子元素
     上，容器继承的是门户默认 14px，算出来只有 ~308px（踩过）。 */
  /* 与搜索条共用同一条阅读宽度(定义在 .music-workbench 的 --jb-measure);
     这里的 620px 只是组件被单独使用时的兜底。 */
  --lyric-measure: var(--jb-measure, 620px);

  position: relative;
  min-width: 0;
}

.lyrics-head {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  align-items: center;
  justify-content: flex-end;
  width: min(100%, var(--lyric-measure));
  margin-inline: auto;
  min-height: 32px;
}

.lyrics-link {
  padding: 5px 10px;
  color: var(--ink-muted);
  font: inherit;
  font-size: 13px;
  white-space: nowrap;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: var(--jb-r-ctl);
  transition:
    background 0.15s ease,
    color 0.15s ease;
}

.lyrics-link:hover {
  color: var(--ink-strong);
  background: var(--surface-inset, var(--jb-accent-soft));
}

/* 「回到当前歌词」是个动作,不是状态 —— 给它品牌色,和「全文」区分开 */
.lyrics-back {
  color: var(--jb-accent);
}

.lyrics-back:hover {
  color: var(--jb-accent);
  background: var(--jb-accent-soft);
}

.lyrics-note {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  margin: 0;
  padding: 10px 0 14px;
  color: var(--ink-muted);
  font-size: 13.5px;
  line-height: 1.7;
}

.lyrics-plainhint {
  margin: 0 0 6px;
  color: var(--ink-muted);
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: 11px;
  letter-spacing: 0.06em;
}

.lyrics-well {
  position: relative;
  /* 高度由父容器给，不再自己按视口派生 —— 舞台高度是实测的，
     这里再派生一次就会和它脱节（舞台长高了歌词框却不动）。 */
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-width: none;
  /* 上下渐隐：让进出视口的行淡出，而不是被硬边切断 */
  mask-image: linear-gradient(
    to bottom,
    transparent 0,
    #000 9%,
    #000 84%,
    transparent 100%
  );

  /* 首尾撑高，让首行能到焦点位、末行不贴底 */
  .lyrics-lines {
    display: flex;
    flex-direction: column;
    gap: 0.22em;
    width: min(100%, var(--lyric-measure));
    margin-inline: auto;
    padding-block: calc(var(--lyric-h, 320px) * 0.35 - 0.6em)
      calc(var(--lyric-h, 320px) * 0.65);
  }
}

.lyrics-well::-webkit-scrollbar {
  width: 0;
}

.lyric-line {
  margin: 0;
  padding: 0.32em 8px;
  color: var(--ink-strong);

  /* 中文走思源黑体而不是系统雅黑。两个理由，都是实测的：
     ① 这一列的字要挨模糊梯度，思源 500 糊化率 0.653 < 雅黑 500 的 0.788，
        糊过之后残留的墨也更多（102.6 vs 91.1）——「越远越糊」才不会烂成灰雾。
     ② 雅黑取决于每台 Windows 装了什么，思源是随包打进来的，所有人看到的一样。
     ⚠️ 别把苹方加回栈首：Windows 上根本没有这个字体（已用字形宽度实测），
     写了等于没写，只会让人以为生效了。 */
  font-family: Inter, "Noto Sans SC", "Microsoft YaHei", sans-serif;

  /* 字重 500：Inter 与思源黑体都**真的**有 500 这一档（main.ts 各自 import 了）。
     写 600 两边都只能合成加粗，24px 下肉眼可辨。 */
  font-weight: 500;
  font-size: calc(var(--text-xl) + var(--text-md));
  line-height: 1.28;
  letter-spacing: -0.01em;
  overflow-wrap: anywhere;
  border-radius: var(--jb-r-ctl, 12px);
  transform-origin: left center;
  /* scale 比位移慢三成：眼睛看到的是「先到位、再定形」 */
  transition:
    opacity var(--motion-slow) var(--ease-out),
    filter var(--motion-slow) var(--ease-out),
    transform var(--motion-number) var(--ease-out);
}

.lyric-tr {
  display: block;
  margin-top: 4px;
  /* 按整行缩放后的尺寸保底，远处的译文也不能低于阅读下限。 */
  font-weight: 400;
  font-size: max(calc(var(--text-reading) / var(--m-lyric-min)), 0.58em);
  line-height: 1.45;
}

.lyric-line.is-blank {
  height: 0.5em;
  padding: 0;
}

.lyric-line.is-meta {
  font-weight: 400;
  /* ⚠️ 这里曾经是 0.72em，本意是「歌词的 72%」，但 font-size 里的 em 按**父级**
     解析 —— 父级 .lyrics-lines 是 14px，于是算出 10.08px，中文这个尺寸已经糊了。
     写死绝对值，别改回相对单位。（同一个坑这版面上栽过三次：44ch 也是这样。） */
  font-size: 17px;
  opacity: 0.45 !important;
  filter: none !important;
  transform: none !important;
}

/* 连续景深：越靠近正在唱的那行越清晰，越远越糊。
   之前是五档 + 封顶，而一屏十几行里绝大多数都落在封顶档，
   看上去不是渐变、是断崖：满屏一样糊。 */
.is-graded {
  /* 当前句 100%、下一句 80%、远处 60%，沿左侧阅读轴缩放。 */
  --lyric-scale: max(
    var(--m-lyric-min),
    calc(1 - var(--d) * var(--m-lyric-step))
  );

  opacity: max(var(--ly-far), calc(var(--ly-0) - var(--d) * 0.13));
  filter: blur(min(var(--bl-max), calc(var(--d) * 0.55px)));
  transform: scale(var(--lyric-scale));
}

/* 暂停保留字号层级，只停过渡，避免当前句和前后句突然变成同样大小。 */
.lyrics-well.is-paused .lyric-line {
  transition: none;
}

/* 人在找词的时候不该把词糊掉 */
.lyrics-well.is-grabbed .lyric-line {
  filter: none !important;
}

.lyrics-well.is-grabbed .lyric-line:not([style*="--d: 0"]) {
  opacity: 0.55 !important;
}

/* 没有时间轴：另一种构图。无阶梯、无高亮、无跟随，字更小行更松，均匀可读。 */
.lyrics-well.is-plain .lyric-line {
  font-weight: 400;
  font-size: 18px;
  line-height: 1.7;
  opacity: 0.7 !important;
  filter: none !important;
  transform: none !important;
}

.lyrics-well.is-plain .lyric-tr {
  font-size: var(--text-reading);
}

/* 切歌后前几行错峰进场 */
.lyrics-well.is-entering .lyric-line:nth-child(-n + 10) {
  animation: lyric-in 0.28s ease-out backwards;
}

@for $i from 1 through 10 {
  .lyrics-well.is-entering .lyric-line:nth-child(#{$i}) {
    animation-delay: #{0.05 + ($i - 1) * 0.028}s;
  }
}

@keyframes lyric-in {
  from {
    opacity: 0;
    transform: translateY(6px);
  }
}

.lyric-gap {
  display: flex;
  gap: 7px;
  align-items: center;
  padding: 0.5em 8px;

  i {
    width: 7px;
    height: 7px;
    background: var(--ink-strong);
    border-radius: var(--jb-r-pill);
    opacity: 0.2;
  }
}

/* 不可点击：我们没有 seek 能力，一个能点的东西是在骗人 */
.lyric-gap.is-live i {
  animation: lyric-breathe 4s ease-in-out infinite;
}

.lyric-gap.is-live i:nth-child(2) {
  animation-delay: 0.28s;
}

.lyric-gap.is-live i:nth-child(3) {
  animation-delay: 0.56s;
}

@keyframes lyric-breathe {
  0%,
  100% {
    transform: scale(0.4);
    opacity: 0.2;
  }

  50% {
    transform: scale(1.25);
    opacity: 0.9;
  }
}

.lyrics-link:focus-visible,
.lyrics-well:focus-visible {
  outline: 2px solid var(--jb-accent);
  outline-offset: 3px;
}

html.dark .lyrics-panel {
  --ly-0: 0.92;
  --ly-far: 0.18;
  --bl-max: 3.2px;
}

/* 非当前行的对比度本就不达 AA —— 这是景深的本质代价。
   高对比偏好下整套阶梯让位，模糊与缩放全关。 */
@media (prefers-contrast: more) {
  .lyrics-panel {
    --ly-0: 1;
    --ly-far: 0.62;
    --bl-max: 0;
  }

  .lyric-line {
    transform: none !important;
  }
}

@media (prefers-reduced-motion: reduce) {
  .lyric-line {
    transition: none;
    animation: none !important;
  }

  .lyric-gap.is-live i {
    animation: none;
  }
}

/* ⚠️ 这条是止血的,别删。
   舞台在 <=1100px 时是 height:auto —— 没有任何东西约束歌词框的高度。
   而 .lyrics-lines 的首尾撑高是按 ResizeObserver 实测的 --lyric-h 算的
   (0.35 + 0.65 = 整整一个 --lyric-h),于是:
     well 变高 → --lyric-h 变大 → padding 变大 → well 更高 → …
   是个**不收敛的回环**。2026-09-21 实测 1.5 秒内从 7.3 万 px 涨到 23 万 px 还在涨,
   手机 / 平板上会直接失控。
   所以窄屏下歌词框必须有自己的高度,不能再 flex:1 1 auto 跟着内容走。 */
@media (width <= 1100px) {
  .lyrics-well {
    flex: none;
    height: clamp(280px, 52vh, 460px);
  }
}

@media (width <= 760px) {
  .lyrics-panel {
    --lyric-measure: 440px;
  }

  .lyric-line {
    padding: 0.28em 6px;
    font-size: var(--text-2xl);
    line-height: 1.3;
  }
}
</style>
