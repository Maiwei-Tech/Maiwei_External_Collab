/**
 * 从 JWT 里读出它自己的到期时间。
 *
 * 单独成一个文件、不放进 utils/auth.ts,是因为 auth.ts 拖着 js-cookie / pinia store
 * 一堆运行时依赖,而这里是纯函数,拆出来才跑得了单测。
 */

/**
 * 读 JWT 载荷里的 `exp`,返回毫秒时间戳;读不出来返回 `null`。
 *
 * 只解码不验签 —— 验签是后端的事。这里只想知道「这个 token 什么时候到期」,
 * 好把本地的 expires / cookie 有效期跟它对齐。
 *
 * 用在后端滑动续期(响应头 X-New-Access-Token)换新 token 的时候:
 * 不同步更新 expires 的话,本地记的还是旧 token 的到期时间,cookie 到点就没了,
 * 用户明明天天在用也会被踢出去重登。
 */
/**
 * base64url → 标准 base64。`atob` 只认标准字母表。
 *
 * 两件事:
 *   1. `-` `_` 换回 `+` `/` —— 少了这步,载荷里一旦出现这两个字符(用户名带 `?` `>` `~`
 *      就会编出来)`atob` 直接抛 InvalidCharacterError,续期就静默失效了。
 *   2. 补 `=` padding —— Node 和符合 forgiving-base64 规范的浏览器其实都不需要,
 *      但这一行成本是零,不必赌每个运行时都宽容。
 */
export function toStandardBase64(base64url: string): string {
  const base64 = base64url.replace(/-/g, "+").replace(/_/g, "/");
  return base64 + "=".repeat((4 - (base64.length % 4)) % 4);
}

export function readTokenExpiry(token: string): number | null {
  try {
    const payload = token.split(".")[1];
    if (!payload) return null;
    const exp = JSON.parse(atob(toStandardBase64(payload)))?.exp;
    return typeof exp === "number" ? exp * 1000 : null;
  } catch {
    return null;
  }
}
