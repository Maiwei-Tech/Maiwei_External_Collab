import { onScopeDispose, ref, watch } from "vue";
import { getToken, userKey } from "@/utils/auth";
import { useUserStoreHook } from "@/store/modules/user";
import { emitter } from "@/utils/mitt";

/**
 * 侧栏菜单红点的取数与刷新。
 *
 * 从 DigitalWorkBadge 里抽出来的公共部分（那个组件先不动 —— 它在线上跑着，
 * 没有前端测试兜底时不值得为了去重去改它；要迁移随时可以，行为是一样的）。
 *
 * 几条不显眼但要紧的：
 * - **换账号要清零**：不清的话 A 退出、B 登录，B 会先看到 A 的数字。
 *   watch username + 监听 storage（另一个标签页登出也算）。
 * - **revision 防竞态**：慢请求回来时可能已经换人了，用序号把过期结果丢掉。
 * - **没有 token 直接归零**，别在登录页发请求。
 * - 取数失败归零而不是保留旧值：红点宁可少显示，也别让人点进去发现是空的。
 */
export function useBadgeCount(load: () => Promise<number>, event?: string) {
  const count = ref(0);
  let revision = 0;

  async function refresh() {
    const request = ++revision;
    const token = getToken()?.accessToken;
    if (!token) {
      count.value = 0;
      return;
    }
    try {
      const value = await load();
      if (request === revision && token === getToken()?.accessToken) {
        count.value = Number.isFinite(value) && value > 0 ? value : 0;
      }
    } catch {
      if (request === revision) count.value = 0;
    }
  }

  function reset() {
    count.value = 0;
    void refresh();
  }

  function onStorage(e: StorageEvent) {
    if (e.key === userKey || e.key === null) reset();
  }

  function onVisible() {
    if (!document.hidden) void refresh();
  }

  watch(() => useUserStoreHook().username, reset);
  // 立即开始,清理挂在 onScopeDispose 上(2026-09-29 从 onMounted / onBeforeUnmount 改过来):
  // 这样它既能在组件里用,也能放进脱离组件的 effectScope 当全应用共用的计数
  // (useQcReviewCount —— 侧栏两处共用一个轮询)。onMounted 在没有组件实例的 scope 里根本不执行。
  void refresh();
  const timer = setInterval(onVisible, 30000);
  window.addEventListener("focus", onVisible);
  window.addEventListener("storage", onStorage);
  document.addEventListener("visibilitychange", onVisible);
  if (event) emitter.on(event as any, refresh);
  onScopeDispose(() => {
    ++revision;
    clearInterval(timer);
    window.removeEventListener("focus", onVisible);
    window.removeEventListener("storage", onStorage);
    document.removeEventListener("visibilitychange", onVisible);
    if (event) emitter.off(event as any, refresh);
  });

  return { count, refresh };
}
