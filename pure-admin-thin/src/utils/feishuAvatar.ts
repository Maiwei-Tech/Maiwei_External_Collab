/**
 * 导航栏右上角的飞书头像。
 *
 * 链路:后端 `/api/feishu/my-avatar` 只回一个**飞书 CDN 公网直链**(不代理图片字节),
 * 图片由浏览器自己去 feishucdn 取(已确认员工机器能直连)。
 *
 * 「一天刷新一次」落在两层,缺一不可:
 *   - 后端:contact API 结果进程内缓存 24h(见 backend/feishu/service.py)
 *   - 这里:URL 连同取回时刻写 localStorage,24h 内刷新页面不再请求后端,
 *     头像直接吃缓存瞬间显示,不会先闪一下默认 logo
 *
 * 三处导航栏(lay-navbar / NavHorizontal / NavMix)各自调 useNav(),所以状态必须是
 * **模块级单例** —— 否则一次进站会打三次接口、三个组件各存一份。
 *
 * 缓存的判定逻辑在 `feishuAvatarCache.ts`(纯函数,有单测),这里只负责接线。
 */
import { ref } from "vue";
import { storageLocal } from "@pureadmin/utils";
import { getMyFeishuAvatar } from "@/api/user";
import {
  AVATAR_CACHE_KEY,
  decideAvatar,
  type AvatarCache
} from "@/utils/feishuAvatarCache";

/** 空串 = 没有飞书头像,调用方回退本地默认头像 */
export const feishuAvatarUrl = ref<string>("");

let pending = false;

/**
 * 先确认图真的能加载出来再显示。
 *
 * 指向的是外部 CDN,链接失效或这台机器出不去网时 `<img>` 会直接渲染成裂图 ——
 * 导航栏是每个人每天都看的位置,宁可继续用默认 logo 也不能出裂图。
 */
function showWhenLoadable(url: string) {
  const probe = new Image();
  probe.onload = () => (feishuAvatarUrl.value = url);
  probe.onerror = () => {
    if (feishuAvatarUrl.value === url) feishuAvatarUrl.value = "";
    storageLocal().removeItem(AVATAR_CACHE_KEY);
  };
  probe.src = url;
}

/**
 * 保证头像是最新的:缓存新鲜就直接用,过期 / 没有 / 换人了才问后端。
 * @param username 当前登录用户名(store 里的 username,即 normalized 手机号)
 */
export function ensureFeishuAvatar(username: string) {
  if (!username || pending) return;

  const cached = storageLocal().getItem<AvatarCache>(AVATAR_CACHE_KEY);
  const { show, refetch } = decideAvatar(cached, username, Date.now());
  if (show) showWhenLoadable(show);
  else feishuAvatarUrl.value = "";
  if (!refetch) return;

  pending = true;
  getMyFeishuAvatar()
    .then(res => {
      if (res?.ok && res.url) {
        storageLocal().setItem<AvatarCache>(AVATAR_CACHE_KEY, {
          username,
          url: res.url,
          fetchedAt: Date.now()
        });
        showWhenLoadable(res.url);
      } else {
        // 后端明确说没有(没匹配到飞书账号 / 没设头像)→ 清缓存,回退默认头像
        feishuAvatarUrl.value = "";
        storageLocal().removeItem(AVATAR_CACHE_KEY);
      }
    })
    .catch(() => {
      // 网络 / 后端异常:什么都不动,有缓存就继续用缓存,没有就是默认头像
    })
    .finally(() => {
      pending = false;
    });
}

/** 登出时调用 —— 不把上一个人的头像留在这台机器上 */
export function clearFeishuAvatar() {
  feishuAvatarUrl.value = "";
  storageLocal().removeItem(AVATAR_CACHE_KEY);
}
