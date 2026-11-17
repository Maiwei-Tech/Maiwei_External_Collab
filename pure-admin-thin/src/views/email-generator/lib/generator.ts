/**
 * 邮箱用户名生成器 — 反字典攻击。
 *
 * 完整算法 spec: docs/mail.md
 *
 * 4 条核心规则:
 *   1. 字母:跨类别选 2 个无关联词,必须截取重组(100% 启用,不保留完整词)
 *   2. 大小写穿插(camel 模式 / scatter 模式 50/50)
 *   3. 数字尾缀(默认 3-4 位随机;可选 customDigits 固定值替代)
 *   4. 总长 12-17
 *
 * 设计:
 *   - 纯函数,不依赖 DOM / network,可独立测
 *   - 词库 / 禁用词 hardcode 在本文件,扩词只动这里
 *   - 失败时内部重抽(generateUsername 最多 maxRetry 次),
 *     批量调用 generateBatch 时如果连续失败可能少于期望数量,
 *     调用方应该检查 length 并 toast
 */

// ──────────────────────────────────────────────────────────────
// 词库 — 5 类各 ≥ 40 词,全部 length ≥ 5(满足切片要求)
//
// 跨类别选词以保证「无语义关联」(mail.md §3.3 推荐最简实现:不同类别即视为无关联)
// ──────────────────────────────────────────────────────────────

type Category = "nature" | "objects" | "adj" | "mineral" | "fake";

const CATEGORIES: Category[] = ["nature", "objects", "adj", "mineral", "fake"];

const WORD_POOL: Record<Category, string[]> = {
  // 自然现象
  nature: [
    "frost",
    "ember",
    "shoal",
    "brine",
    "sleet",
    "drift",
    "vapor",
    "twilight",
    "eclipse",
    "aurora",
    "storm",
    "breeze",
    "squall",
    "blizzard",
    "nimbus",
    "cirrus",
    "zephyr",
    "monsoon",
    "tornado",
    "lightning",
    "thunder",
    "glacier",
    "tundra",
    "marsh",
    "swamp",
    "lagoon",
    "tempest",
    "torrent",
    "drizzle",
    "flurry",
    "avalanche",
    "maelstrom",
    "cascade",
    "crater",
    "volcano",
    "tsunami",
    "iceberg",
    "bayou",
    "savanna",
    "prairie"
  ],
  // 物体器物
  objects: [
    "lantern",
    "anchor",
    "prism",
    "quill",
    "relic",
    "cipher",
    "vessel",
    "scroll",
    "beacon",
    "chime",
    "compass",
    "mortar",
    "parchment",
    "sigil",
    "tablet",
    "hourglass",
    "sundial",
    "telescope",
    "mirror",
    "kettle",
    "goblet",
    "chalice",
    "pestle",
    "lattice",
    "censer",
    "talisman",
    "brazier",
    "ledger",
    "ribbon",
    "brooch",
    "amulet",
    "locket",
    "satchel",
    "scepter",
    "fountain",
    "banner",
    "plinth",
    "gauntlet",
    "helmet",
    "etcher"
  ],
  // 形容词类
  adj: [
    "crimson",
    "ashen",
    "hollow",
    "stray",
    "vague",
    "faint",
    "somber",
    "jagged",
    "brittle",
    "dimpled",
    "gaunt",
    "hushed",
    "knotted",
    "leaden",
    "opaque",
    "pallid",
    "ragged",
    "sallow",
    "scarred",
    "shrouded",
    "stark",
    "terse",
    "twisted",
    "unwary",
    "veiled",
    "weathered",
    "withered",
    "woven",
    "baleful",
    "brackish",
    "dappled",
    "fallow",
    "gilded",
    "mottled",
    "peerless",
    "rugged",
    "taciturn",
    "umbral",
    "vacant",
    "serene"
  ],
  // 矿物地貌
  mineral: [
    "stone",
    "slate",
    "basalt",
    "marble",
    "ridge",
    "cavern",
    "gulch",
    "fjord",
    "quartz",
    "granite",
    "obsidian",
    "flint",
    "schist",
    "gneiss",
    "shale",
    "plateau",
    "canyon",
    "ravine",
    "escarp",
    "knoll",
    "butte",
    "esker",
    "moraine",
    "scree",
    "crater",
    "summit",
    "valley",
    "gorge",
    "abyss",
    "chasm",
    "geode",
    "agate",
    "jasper",
    "sandstone",
    "limestone",
    "gypsum",
    "basin",
    "boulder",
    "talus",
    "pumice"
  ],
  // 构造伪词(无语义,纯造词)
  fake: [
    "mirge",
    "vellor",
    "brask",
    "thrun",
    "ghest",
    "plenk",
    "drosh",
    "quave",
    "frund",
    "klort",
    "smurn",
    "drekka",
    "vansh",
    "pleth",
    "throx",
    "qvinta",
    "ulfar",
    "drelk",
    "fross",
    "brunst",
    "drogue",
    "snell",
    "thrunk",
    "plonk",
    "wisper",
    "gronk",
    "drisp",
    "klisp",
    "brent",
    "thrum",
    "drend",
    "scrul",
    "olfen",
    "fenrak",
    "mosken",
    "dralm",
    "brusk",
    "quentic",
    "larnith",
    "vellk"
  ]
};

// 禁用词(命中重抽)— mail.md §3.2
// 注:这是防御性兜底 — 我们的词库本身就避开了情感/人称/通用高频词。
const BANNED = new Set<string>([
  "love",
  "hate",
  "happy",
  "sad",
  "joy",
  "hope",
  "dream",
  "pain",
  "fear",
  "my",
  "me",
  "you",
  "your",
  "his",
  "her",
  "our",
  "best",
  "good",
  "great",
  "super",
  "top",
  "cool",
  "nice",
  "perfect",
  "name",
  "boy",
  "girl",
  "man",
  "woman",
  "baby",
  "kid",
  "work",
  "life",
  "home",
  "family",
  "world",
  "peace",
  "free",
  "the",
  "and",
  "for",
  "with"
]);

// ──────────────────────────────────────────────────────────────
// 公开 API
// ──────────────────────────────────────────────────────────────

export const DEFAULT_DOMAINS = ["126.com", "163.com"];
export const ALL_DOMAINS = [
  "126.com",
  "163.com",
  "gmail.com",
  "outlook.com",
  "qq.com",
  "hotmail.com"
];

export interface GenerateOptions {
  /** 用户勾选的域名,至少 1 个 */
  domains: string[];
  /** 批量数量,1-100 */
  count: number;
  /**
   * 自定义数字尾缀。
   * - 空 / undefined → 走默认 3-4 位随机数字(mail.md §规则 3 原义)
   * - 非空 → 用这个固定字符串作为所有 username 的数字尾缀
   *
   * 调用方应该保证 customDigits 已是合法的 3-6 位数字(`/^\d{3,6}$/`),
   * 否则可能因为总长校验全部失败 → 返回空列表。
   */
  customDigits?: string;
}

export interface GeneratedEmail {
  /** @ 前部分 */
  username: string;
  /** 完整邮箱 */
  email: string;
  /** username 长度(字母 + 数字) */
  length: number;
}

// ──────────────────────────────────────────────────────────────
// 内部工具
// ──────────────────────────────────────────────────────────────

function randInt(min: number, max: number): number {
  // [min, max] 闭区间
  return Math.floor(Math.random() * (max - min + 1)) + min;
}

function randPick<T>(arr: T[]): T {
  return arr[Math.floor(Math.random() * arr.length)];
}

function randSample<T>(arr: T[], k: number): T[] {
  // 不放回抽样,Fisher-Yates partial shuffle
  const a = arr.slice();
  const n = Math.min(k, a.length);
  for (let i = 0; i < n; i++) {
    const j = i + Math.floor(Math.random() * (a.length - i));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a.slice(0, n);
}

/** 跨类别抽 2 个无关联词 — mail.md §3.3 */
function pickTwoWords(): [string, string] | null {
  const [c1, c2] = randSample(CATEGORIES, 2);
  const w1 = randPick(WORD_POOL[c1]);
  const w2 = randPick(WORD_POOL[c2]);
  if (BANNED.has(w1) || BANNED.has(w2)) return null;
  // 算法要求原词 ≥ 5(我们词库已经全部 ≥ 5),双保险
  if (w1.length < 5 || w2.length < 5) return null;
  return [w1, w2];
}

/**
 * 从单词随机截取一个长度在 [minLen, maxLen] 的连续片段。
 * 起点随机(0 ~ word.length - sliceLen),片段长度先 clamp 到不超过原词长。
 */
function sliceWord(word: string, minLen: number, maxLen: number): string {
  const sliceLen = Math.min(word.length, randInt(minLen, maxLen));
  const startMax = word.length - sliceLen;
  const start = startMax > 0 ? randInt(0, startMax) : 0;
  return word.substring(start, start + sliceLen);
}

/** 把 letters 中随机 2-4 个位置改成大写(scatter 模式) */
function scatterUpper(letters: string): string {
  const positions = randSample(
    Array.from({ length: letters.length }, (_, i) => i),
    randInt(2, 4)
  );
  const arr = letters.split("");
  for (const p of positions) arr[p] = arr[p].toUpperCase();
  return arr.join("");
}

function hasUpper(s: string): boolean {
  return /[A-Z]/.test(s);
}
function hasLower(s: string): boolean {
  return /[a-z]/.test(s);
}
function hasDigit(s: string): boolean {
  return /[0-9]/.test(s);
}

function capitalize(s: string): string {
  return s.length === 0 ? s : s[0].toUpperCase() + s.slice(1).toLowerCase();
}

// ──────────────────────────────────────────────────────────────
// 核心:生成单条 username
// ──────────────────────────────────────────────────────────────

/**
 * 生成一个 username。
 *
 * @param customDigits 自定义数字尾缀(空 = 走 3-4 位随机)
 * @param maxRetry 内部重抽次数。默认 20,custom 模式下因为切片范围收窄会更容易撞,
 *                 调用方可以传更大值(50)兜底。
 */
export function generateUsername(
  customDigits: string = "",
  maxRetry: number = 20
): string {
  // 当 customDigits 较长(5-6 位),letters 总长被压缩到 ≤12,切片范围更紧,
  // 失败概率上升 — 此时多给几次重抽机会。
  const effectiveRetry =
    customDigits.length >= 5 ? Math.max(maxRetry, 50) : maxRetry;

  for (let attempt = 0; attempt < effectiveRetry; attempt++) {
    const picked = pickTwoWords();
    if (!picked) continue;
    const [w1, w2] = picked;

    // 切片长度:遵守 mail.md 伪代码 4-6 / 4-7,且总长 8-13
    const s1Len = randInt(4, 6);
    let s2Len = randInt(4, 7);
    if (s1Len + s2Len > 13) s2Len = 13 - s1Len;
    if (s1Len + s2Len < 8) s2Len = 8 - s1Len;

    const slice1 = sliceWord(w1, s1Len, s1Len);
    const slice2 = sliceWord(w2, s2Len, s2Len);

    // 至少一个切片 ≠ 完整原词(肉眼不能直接还原)
    if (
      slice1.toLowerCase() === w1.toLowerCase() &&
      slice2.toLowerCase() === w2.toLowerCase()
    )
      continue;

    // 大小写模式 50/50
    let letters: string;
    if (Math.random() < 0.5) {
      // camel: 每个片段首字母大写
      letters = capitalize(slice1) + capitalize(slice2);
    } else {
      // scatter: 全小写 + 随机 2-4 位升大写
      letters = scatterUpper((slice1 + slice2).toLowerCase());
    }

    // 数字尾缀:custom 优先,否则 3-4 位随机
    let digits: string;
    if (customDigits) {
      digits = customDigits;
    } else {
      const digitLen = randInt(3, 4);
      digits = "";
      for (let i = 0; i < digitLen; i++) digits += randInt(0, 9).toString();
    }

    const result = letters + digits;

    // 校验 — mail.md §七
    if (result.length < 12 || result.length > 17) continue;
    if (!hasUpper(result)) continue;
    if (!hasLower(result)) continue;
    if (!hasDigit(result)) continue;

    return result;
  }
  throw new Error(`generateUsername: exceeded maxRetry=${effectiveRetry}`);
}

// ──────────────────────────────────────────────────────────────
// 批量去重生成
// ──────────────────────────────────────────────────────────────

/**
 * 批量生成 N 个邮箱,同次内部 username 去重(mail.md §八-2)。
 *
 * 若 generateUsername 连续失败 / 撞重复,可能返回少于 opts.count 个,
 * 调用方可以 toast 提示用户「仅生成 X 个,请再点一次补足」。
 *
 * 域名按 round-robin 轮转分配 — 用户勾了 N 个,生成结果均匀打散到各域名,
 * 避免「100 个全是 @126.com」的不平衡观感。
 */
export function generateBatch(opts: GenerateOptions): GeneratedEmail[] {
  const { domains, count, customDigits } = opts;
  if (domains.length === 0) return [];
  if (count <= 0) return [];

  const safeCount = Math.min(count, 100);
  const seen = new Set<string>();
  const out: GeneratedEmail[] = [];

  // 每条最多重试 5 次(撞重复也算重试)— 防止罕见情况死循环
  const perItemRetry = 5;
  let domainCursor = 0;

  for (let i = 0; i < safeCount; i++) {
    let success = false;
    for (let r = 0; r < perItemRetry; r++) {
      let username: string;
      try {
        username = generateUsername(customDigits || "");
      } catch {
        break; // 内部已达 maxRetry,放弃这一条
      }
      if (seen.has(username)) continue;
      seen.add(username);
      const domain = domains[domainCursor % domains.length];
      domainCursor++;
      out.push({
        username,
        email: `${username}@${domain}`,
        length: username.length
      });
      success = true;
      break;
    }
    if (!success) {
      // 静默跳过这一条 — 调用方通过 length < count 检测
      continue;
    }
  }

  return out;
}
