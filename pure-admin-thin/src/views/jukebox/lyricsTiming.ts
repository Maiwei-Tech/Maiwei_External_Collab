import type { SongLyrics } from "@/api/jukebox";

/** 当前行停在容器高度的这个位置，下方留出「未来」几行。 */
export const FOCUS_RATIO = 0.35;
/**
 * 相邻两行间隔到这个数，中间就是一段间奏。
 *
 * ⚠️ 这个数必须**大于慢歌本来的句距**，否则标记就不再携带信息。
 * 7s 的时候，程璧 / 柳爽这类民谣的正常句距(8–10s)条条命中 ——
 * 实测一首 23 行的慢歌打出 22 个间奏点，整列读起来像歌词是碎的。
 * 12s 让它重新只标注真正的器乐段。
 */
export const INTERLUDE_MS = 12_000;
/** 元信息行只可能出现在开头，越界就不再猜。 */
export const META_SCAN_LINES = 8;

const META_PREFIX = /^(作词|作曲|编曲|制作|监制|混音|录音|母带|和声)\s*[:：]/;

/** 距离封顶：再远也不会更糊，模糊是整屏唯一贵的东西。 */
export const MAX_DEPTH = 8;

/**
 * 某一行离焦点多远。0 = 正在唱的那一行，数值越大越远。
 *
 * 返回的是**连续**的距离，不是档位 —— 模糊与明暗都由它线性算出来，
 * 所以「越靠近越清晰、越远越糊」是真的渐变，不是几级断崖。
 *
 * ⚠️ 距离**不对称**：已唱过的行比同样距离的未唱行多沉一格。
 * 这条红了 = 有人把它改成了对称距离 —— 那样「过去沉下去、未来浮着等」的
 * 层次就没了，整列看起来是均匀发散的一团。
 */
export function depthFor(index: number, focus: number): number {
  if (focus < 0) return MAX_DEPTH;
  if (index === focus) return 0;
  const distance = index < focus ? focus - index + 1 : index - focus;
  return Math.min(distance, MAX_DEPTH);
}

export type InterludeGap = { after: number; from: number; to: number };

/**
 * 找出所有间奏段。返回的 `after` 是它插在哪一行之后。
 *
 * ⚠️ 结果**不能塞回 lines 数组**：那会打乱下标，而 `activeLyricIndex` 与
 * `ladderFor` 都按下标工作。渲染成独立节点即可。
 */
export function interludeGaps(
  lyrics: SongLyrics | undefined,
  minMs = INTERLUDE_MS
): InterludeGap[] {
  const lines = lyrics?.lines ?? [];
  const gaps: InterludeGap[] = [];
  for (let i = 1; i < lines.length; i++) {
    const from = lines[i - 1].time;
    const to = lines[i].time;
    if (from === null || to === null) continue;
    if ((to - from) * 1000 >= minMs) gaps.push({ after: i - 1, from, to });
  }
  return gaps;
}

/** 行内进度的分母封顶，避免长句尾在间奏前一直往前爬。 */
export const PROGRESS_CAP_SECONDS = 10;

/**
 * 当前这一句唱到几成（0–1）。
 *
 * 只用来让当前行的明暗从 .90 微升到 1.00 —— 行级下仅剩的「内部还在走」的手段。
 * **不用它做逐字插值**：行内每个字的时长不均匀，均匀插值必然和人声错开，
 * 比不做更廉价。
 */
export function lineProgress(
  lyrics: SongLyrics | undefined,
  index: number,
  position: number,
  duration: number
) {
  const lines = lyrics?.lines ?? [];
  const start = lines[index]?.time;
  if (start === null || start === undefined) return 0;
  const end = lines[index + 1]?.time ?? duration;
  if (!Number.isFinite(end) || !Number.isFinite(position) || end <= start)
    return 0;
  const span = Math.min(end - start, PROGRESS_CAP_SECONDS);
  return Math.min(1, Math.max(0, (position - start) / span));
}

/**
 * 是不是「作词：…」这类元信息行。
 *
 * 这是全模块唯一一处启发式，所以刻意钉死两个条件：前缀命中 **且** 在开头几行内。
 * 漏判（日文 / 英文写法）只是没有变小，不影响阅读；误判的概率接近零。
 */
export function isMetaLine(text: string, index: number) {
  return index < META_SCAN_LINES && META_PREFIX.test(text);
}
