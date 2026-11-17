/**
 * 飞书头像缓存的**决策**部分 —— 纯函数,不碰 vue / localStorage / 网络。
 *
 * 单独一个文件是为了能被 `node --test` 直接跑(测试文件只能 import 不带 `@/` 别名、
 * 不拉 vue 的模块);带副作用的接线在 `feishuAvatar.ts`。
 */
export const AVATAR_CACHE_KEY = "feishu-avatar";

/** 需求:头像一天刷新一次 */
export const AVATAR_TTL = 24 * 60 * 60 * 1000;

export type AvatarCache = {
  /** 缓存归属人。换人登录 / 切视角后用户名对不上,旧头像立即作废 */
  username: string;
  url: string;
  fetchedAt: number;
};

export type AvatarDecision = {
  /** 立刻显示哪张;null = 先撤到默认头像 */
  show: string | null;
  /** 要不要问后端 */
  refetch: boolean;
};

export function decideAvatar(
  cached: AvatarCache | null | undefined,
  username: string,
  now: number
): AvatarDecision {
  const mine =
    cached && cached.url && cached.username === username ? cached : null;
  // 没缓存、或缓存是别人的:先回默认头像,再去拉
  if (!mine) return { show: null, refetch: true };
  // 有自己的缓存:先立刻显示(不闪默认图),超过一天才回后端
  return { show: mine.url, refetch: now - mine.fetchedAt >= AVATAR_TTL };
}
