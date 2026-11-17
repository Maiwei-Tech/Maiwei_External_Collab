/**
 * Playback position between polls.
 *
 * The room owns the clock; the poll only reaches us every few seconds, which
 * used to land the lyric highlight up to a full interval late. So the browser
 * advances the reported position locally and every poll re-anchors it.
 *
 * The estimate is always recomputed from elapsed wall time, never accumulated
 * per tick, so a throttled background timer costs resolution but never drift.
 */

export type Playback = { state: string; position: number; duration: number };
export type PlaybackAnchor = Playback & { at: number };

/** Fine enough to flip a lyric line on time, cheap enough to ignore. */
export const TICK_MS = 250;
/** A stalled poll must not run the lyrics to the end of the song on its own. */
export const MAX_DRIFT_SECONDS = 10;

export function estimatePosition(anchor: PlaybackAnchor, now: number) {
  const base = Number.isFinite(anchor.position)
    ? Math.max(0, anchor.position)
    : 0;
  // Paused playback never ticks locally: we would be inventing progress.
  if (anchor.state !== "playing") return base;
  const elapsed = Number.isFinite(now - anchor.at)
    ? Math.max(0, (now - anchor.at) / 1000)
    : 0;
  const advanced = base + Math.min(elapsed, MAX_DRIFT_SECONDS);
  return anchor.duration > 0 ? Math.min(advanced, anchor.duration) : advanced;
}

/** One clock per view. The server value always wins; locally we only fill gaps. */
export function createPlaybackClock(
  update: (position: number) => void,
  now: () => number = () => performance.now()
) {
  let anchor: PlaybackAnchor | undefined;
  let timer: ReturnType<typeof setInterval> | undefined;

  function publish() {
    if (anchor) update(estimatePosition(anchor, now()));
  }
  function clear() {
    if (timer !== undefined) clearInterval(timer);
    timer = undefined;
  }

  return {
    /** Call on every poll, including unchanged ones: a fresh anchor is the point. */
    set(playback: Playback) {
      anchor = { ...playback, at: now() };
      clear();
      publish();
      if (playback.state === "playing") timer = setInterval(publish, TICK_MS);
    },
    stop() {
      clear();
      anchor = undefined;
    }
  };
}
