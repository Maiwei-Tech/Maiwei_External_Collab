import type { SongLyrics } from "@/api/jukebox";

export function activeLyricIndex(
  lyrics: SongLyrics | undefined,
  position: number
) {
  if (!lyrics?.synced || !Number.isFinite(position) || position < 0) return -1;
  let active = -1;
  for (let index = 0; index < lyrics.lines.length; index++) {
    const time = lyrics.lines[index].time;
    if (time !== null && time <= position) active = index;
    else if (time !== null && time > position) break;
  }
  return active;
}

/**
 * 当前该高亮哪一行。
 *
 * 比 `activeLyricIndex` 多做一件事：空行不能当焦点行，向前回溯到最近的非空行。
 * 否则经过一个空行时整列会往上跳一格再跳回来。
 * `synced=false` 由 `activeLyricIndex` 兜底返回 -1，这里不重复判断。
 */
export function resolveFocusIndex(
  lyrics: SongLyrics | undefined,
  position: number
) {
  const lines = lyrics?.lines ?? [];
  let index = activeLyricIndex(lyrics, position);
  while (index >= 0 && !lines[index]?.text) index--;
  return index;
}

export type LyricState = {
  loading: boolean;
  data?: SongLyrics;
  error?: string;
};

/** One reader per view. A late response can never replace the selected song. */
export function createLyricsReader(
  fetchLyrics: (songId: string, signal: AbortSignal) => Promise<SongLyrics>,
  update: (state: LyricState) => void
) {
  let pending: AbortController | undefined;
  let disposed = false;
  const cache = new Map<string, SongLyrics>();
  function cancel() {
    pending?.abort();
    pending = undefined;
  }
  async function load(songId: string | undefined, retry = false) {
    cancel();
    if (disposed) return;
    if (!songId) return update({ loading: false });
    if (!/^(qq:[A-Za-z0-9]{5,64}|netease:[1-9][0-9]{0,19})$/.test(songId)) {
      return update({
        loading: false,
        data: {
          songId,
          source: "library",
          status: "unavailable",
          synced: false,
          lines: [],
          message: "本地曲库歌曲暂未提供歌词。"
        }
      });
    }
    const cached = cache.get(songId);
    if (cached && !retry) return update({ loading: false, data: cached });
    const request = new AbortController();
    pending = request;
    update({ loading: true });
    try {
      const data = await fetchLyrics(songId, request.signal);
      if (request.signal.aborted || disposed || pending !== request) return;
      if (data.songId !== songId) throw new Error("Mismatched lyrics");
      cache.set(songId, data);
      if (cache.size > 20) cache.delete(cache.keys().next().value!);
      update({ loading: false, data });
    } catch {
      if (!request.signal.aborted && !disposed && pending === request)
        update({ loading: false, error: "歌词暂时未能加载，请重试。" });
    } finally {
      if (pending === request) pending = undefined;
    }
  }
  return {
    load,
    cancel,
    dispose() {
      disposed = true;
      cancel();
      cache.clear();
    }
  };
}
