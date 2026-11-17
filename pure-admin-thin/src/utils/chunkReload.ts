/**
 * 发版后「点菜单白屏 / 转圈不动」的兜底 —— chunk 掉了就自动刷新一次。
 *
 * 背景:路由组件是懒加载的,文件名带内容 hash(assets/js/xxx-<hash>.js)。
 * 发版时 deploy.sh 把整个 dist 换掉,旧 hash 文件立刻消失。此时:
 *   - 新开页面的人没事(index.html 已经 no-cache,拿到的是新 HTML + 新 hash)
 *   - **但发版前就开着页面的人**,内存里跑的还是旧代码,一点新菜单就去要
 *     一个已经 404 的 chunk → 动态 import 失败 → 路由跳不过去,页面卡住不动。
 *
 * Vite 在这种情况下会在 window 上派发 `vite:preloadError`。接住它刷新一次就好了 ——
 * 刷新后拿到的是新 index.html 和新 chunk,问题自愈。
 *
 * 唯一要小心的是**别刷成死循环**:万一刷完还是加载不出来(dist 真的坏了),
 * 无限刷新比白屏更糟。所以这里有两道闸:
 *   1. 一次事件风暴(多个 import 同时失败)只刷一次 —— 内存标志位
 *   2. 同一个标签页最多自动刷 MAX_CHUNK_RELOADS 次 —— sessionStorage 计数
 * 计数在**成功启动后清零**(见 main.ts),所以这个上限的含义是「连续失败 3 次就放弃」,
 * 而不是「这个标签页一辈子只能自动刷 3 次」。
 */

/** 同一标签页里连续自动刷新的上限。超过就放弃,把错误交还给调用方。 */
export const MAX_CHUNK_RELOADS = 3;

/** sessionStorage 里记连续自动刷新次数的键。用 session 而非 local:换标签页重新计数。 */
export const CHUNK_RELOAD_COUNT_KEY = "chunk-auto-reload-count";

type ChunkReloadDeps = {
  storage: Pick<Storage, "getItem" | "setItem" | "removeItem">;
  reload: () => void;
};

/**
 * 造一个 chunk 加载失败的处理函数。
 * @returns 真的触发了刷新返回 `true`;被闸门挡下返回 `false`(调用方应让错误继续冒泡)。
 */
export function createChunkReloadHandler({ storage, reload }: ChunkReloadDeps) {
  // 内存标志:刷新是异步生效的,这中间可能还有好几个 import 失败事件砸进来。
  let reloading = false;

  return function handleChunkLoadFailure(): boolean {
    if (reloading) return false;

    const count = Number(storage.getItem(CHUNK_RELOAD_COUNT_KEY)) || 0;
    if (count >= MAX_CHUNK_RELOADS) return false;

    reloading = true;
    storage.setItem(CHUNK_RELOAD_COUNT_KEY, String(count + 1));
    reload();
    return true;
  };
}

/** 启动成功后调用,把连续失败计数清零。 */
export function clearChunkReloadCount(
  storage: Pick<Storage, "removeItem"> = sessionStorage
) {
  try {
    storage.removeItem(CHUNK_RELOAD_COUNT_KEY);
  } catch {
    /* 隐私模式下 sessionStorage 可能不可用 —— 清不掉不影响主流程 */
  }
}

/** 挂到 window 上。在 main.ts 最早期调用一次即可。 */
export function installChunkReloadGuard() {
  const handleChunkLoadFailure = createChunkReloadHandler({
    storage: sessionStorage,
    reload: () => location.reload()
  });

  window.addEventListener("vite:preloadError", event => {
    // 只有真刷了才 preventDefault;放弃时让 Vite 继续把错误抛出去,
    // 免得问题被静默吞掉、现场反而更难查。
    if (handleChunkLoadFailure()) event.preventDefault();
  });
}
