/** 位移时长。临界阻尼弹簧的近似，过冲低于 1% —— 顺滑但不弹。 */
export const FOLLOW_MS = 480;
/** 跨这么多行以上算「切歌 / 跳转」，瞬移，不要 480ms 扫过整列。 */
export const JUMP_STEPS = 6;
/** 用户接管滚动后，静止这么久自动恢复跟随。 */
export const RELEASE_MS = 5000;
/** 单帧超过这个间隔就丢弃该步：切标签页回来不会一次跳一大段。 */
export const MAX_FRAME_MS = 100;

const EASE = (x: number) => 1 - Math.pow(1 - x, 4);

export type ScrollEnv = {
  /** 目标停在容器高度的哪个位置。调用方给，这个模块不关心歌词。 */
  focusRatio: number;
  raf?: (cb: (timestamp: number) => void) => void;
  setTimer?: (cb: () => void, ms: number) => unknown;
  clearTimer?: (handle: unknown) => void;
  reducedMotion?: () => boolean;
};

/**
 * 歌词跟随滚动：一个可被用户随时打断的 `scrollTop` 缓动。
 *
 * 不用 `scrollTo({behavior:"smooth"})` —— 浏览器原生平滑滚动**不可中断、不可调速**，
 * 和行自己的 transition 叠在一起就是持续的小幅抽搐。
 *
 * 也不用 transform 自绘轨道：那会让页内 Ctrl+F 匹配到文本却滚不进视口，
 * 并丢掉原生滚动的触屏惯性与读屏可达性。容器仍然是真的在滚。
 */
export function createFollowScroll(env: ScrollEnv) {
  const raf =
    env.raf ?? ((cb: (t: number) => void) => void requestAnimationFrame(cb));
  const setTimer =
    env.setTimer ?? ((cb: () => void, ms: number) => setTimeout(cb, ms));
  const clearTimer =
    env.clearTimer ??
    ((handle: unknown) =>
      clearTimeout(handle as ReturnType<typeof setTimeout>));
  const reducedMotion =
    env.reducedMotion ??
    (() =>
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  let token: object | undefined;
  let target: number | undefined;
  let lastIndex = -1;
  let following = true;
  let release: unknown;

  function stop() {
    token = undefined;
    target = undefined;
  }

  function destinationFor(container: HTMLElement, line: HTMLElement) {
    const raw =
      line.offsetTop -
      container.clientHeight * env.focusRatio +
      line.offsetHeight / 2;
    const limit = Math.max(0, container.scrollHeight - container.clientHeight);
    return Math.max(0, Math.min(raw, limit));
  }

  return {
    isFollowing: () => following,

    /** 把 `line` 送到焦点位。每帧调用是安全的。 */
    to(container: HTMLElement, line: HTMLElement, index: number) {
      if (!following) return;
      const destination = destinationFor(container, line);

      // ⚠️ 调用方每帧都会调进来。已经在往同一个目标滚就直接返回 ——
      // 否则每帧都新建一个 token，上一帧排的 step 一看 token 变了就退出，
      // 动画被自己掐死，scrollTop 永远停在起点。
      if (token && target !== undefined && Math.abs(target - destination) < 1)
        return;
      if (Math.abs(destination - container.scrollTop) < 1) {
        lastIndex = index;
        stop();
        return;
      }

      const jump = lastIndex >= 0 && Math.abs(index - lastIndex) > JUMP_STEPS;
      lastIndex = index;
      if (reducedMotion() || jump) {
        container.scrollTop = destination;
        stop();
        return;
      }

      const from = container.scrollTop;
      const mine = {};
      token = mine;
      target = destination;
      let elapsed = 0;
      let previous: number | undefined;
      const step = (timestamp: number) => {
        if (token !== mine) return; // 被用户接管或被切歌打断
        if (previous === undefined) previous = timestamp;
        const frame = timestamp - previous;
        previous = timestamp;
        // 掉帧的那一步整步丢弃，不把时间跳过去
        if (frame <= MAX_FRAME_MS) elapsed += frame;
        const ratio = Math.min(1, elapsed / FOLLOW_MS);
        container.scrollTop = from + (destination - from) * EASE(ratio);
        if (ratio < 1) raf(step);
        else stop(); // 动画结束，rAF 不常驻
      };
      raf(step);
    },

    /** 用户自己滚了。停止跟随，静止 RELEASE_MS 后自动恢复。 */
    takeOver(onResume?: () => void) {
      following = false;
      stop();
      if (release !== undefined) clearTimer(release);
      release = setTimer(() => {
        following = true;
        lastIndex = -1;
        release = undefined;
        onResume?.();
      }, RELEASE_MS);
    },

    /** 立即恢复跟随（切歌、或点了「回到当前歌词」）。 */
    resume() {
      if (release !== undefined) clearTimer(release);
      release = undefined;
      following = true;
      lastIndex = -1;
      stop();
    },

    dispose() {
      if (release !== undefined) clearTimer(release);
      release = undefined;
      following = false;
      stop();
    }
  };
}
