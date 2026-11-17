/**
 * 歌曲 → 它在自己来源平台上的页面链接。
 *
 * 上游给的 `song.id` 形如 `netease:12345` / `qq:<mid>`,前缀之后就是平台自己的 id,
 * 所以不需要任何第三方接口(Genius 之类)就能精确跳转,而且那边有中文歌词。
 *
 * **拼不出可信链接就返回空串** —— 调用方据此渲染成纯文本。
 * 死链比没有链接更糟:用户点过去发现是错的歌或 404,比一开始就不能点更难受。
 *
 * ⚠️ `id` 来自上游,**这两条正则同时是消毒器**:只放行纯数字 / 受限字符集,
 * 任何带 `:` `/` `?` 的东西(包括 `javascript:`)都拼不进 URL。改正则前先想清楚这一点。
 */

type Linkable = { id: string; source: string };

/** 网易云的歌曲 id 是纯数字 */
const NETEASE_ID = /^\d+$/;
/** QQ 音乐用 songmid(字母数字,实测长度 14 上下;这里放宽到 8-32 并限制字符集) */
const QQ_MID = /^[A-Za-z0-9_-]{8,32}$/;

/** 取 `<source>:<platformId>` 里冒号后面那段;没有冒号就是整个 id */
function platformId(id: string): string {
  const at = (id || "").indexOf(":");
  return at < 0 ? id || "" : id.slice(at + 1);
}

export function songUrl(song: Linkable | undefined | null): string {
  if (!song) return "";
  const rest = platformId(song.id);
  if (!rest) return "";
  if (song.source === "netease" && NETEASE_ID.test(rest))
    return `https://music.163.com/song?id=${rest}`;
  if (song.source === "qq" && QQ_MID.test(rest))
    return `https://y.qq.com/n/ryqq/songDetail/${rest}`;
  // library = 音乐电脑上的本地曲库,没有对外页面;其余形状不认识,一律不给链接
  return "";
}

const SOURCE_LABEL: Record<string, string> = {
  qq: "QQ 音乐",
  netease: "网易云"
};

/** 链接的 title / aria-label 文案;没有链接时调用方不用它 */
export function songLinkLabel(song: Linkable & { title?: string }): string {
  return `在${SOURCE_LABEL[song.source] || "来源平台"}打开《${song.title ?? ""}》`;
}
