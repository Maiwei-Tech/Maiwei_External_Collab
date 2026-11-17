import { http } from "@/utils/http";
import type { JukeboxSdk } from "@/views/jukebox/session";

declare global {
  interface Window {
    SonicJukebox?: JukeboxSdk;
  }
}

export const checkJukeboxStatus = (signal: AbortSignal) =>
  http.request<{
    ready: boolean;
    mode?: "legacy" | "api";
    can_view_records?: boolean;
  }>("get", "/api/jukebox/status", { signal, timeout: 25000 });

export interface Song {
  id: string;
  source: "qq" | "netease" | "library";
  title: string;
  artist: string;
  album: string;
  duration: number;
  playable: boolean;
  cover?: string | null;
}

export interface QueueEntry {
  id: string;
  song: Song;
  requestedBy?: { id: string; name: string };
  requestedByName?: string;
  requestedByType?: "employee" | "guest" | "fallback";
  addedAt: number;
  status: string;
  mine: boolean;
  canCancel: boolean;
  origin?: "fallback" | null;
}

export interface SongLyrics {
  songId: string;
  source: Song["source"];
  status: "available" | "unavailable";
  synced: boolean;
  lines: { time: number | null; text: string; translation?: string | null }[];
  message?: string;
}

export const getSongLyrics = (songId: string, signal: AbortSignal) =>
  http.request<SongLyrics>("get", "/api/jukebox/lyrics", {
    params: { songId },
    signal,
    timeout: 25000
  });

export interface QueueState {
  revision: number;
  queueMode?: "one-seat" | "legacy";
  unchanged?: false;
  roomName: string;
  enabled: boolean;
  current: QueueEntry | null;
  items: QueueEntry[];
  history: QueueEntry[];
  historyLimit?: number;
  playback: { state: string; position: number; duration: number };
}

export type QueueResponse =
  | QueueState
  | {
      unchanged: true;
      revision: number;
      queueMode?: "one-seat" | "legacy";
      playback: QueueState["playback"];
    };

export interface PersonalList {
  revision: number;
  joined: boolean;
  items: QueueEntry[];
  maxItems: number;
  seatEntryId: string | null;
}

export interface FallbackList {
  revision: number;
  enabled: boolean;
  songs: Song[];
  maxItems: number;
}

export interface FallbackWrite {
  songIds: string[];
  enabled: boolean;
  expectedRevision: number;
}

export const getMusicSources = (signal: AbortSignal) =>
  http.request<{
    sources: { id: "qq" | "netease"; name: string; connected: boolean }[];
  }>("get", "/api/jukebox/sources", { signal, timeout: 25000 });

export const searchMusic = (
  q: string,
  source: "qq" | "netease",
  signal: AbortSignal
) =>
  http.request<{ songs: Song[] }>("get", "/api/jukebox/songs", {
    params: { q, source },
    signal,
    timeout: 25000
  });

export const getMusicQueue = (signal: AbortSignal, afterRevision?: number) =>
  http.request<QueueResponse>("get", "/api/jukebox/queue", {
    params: afterRevision === undefined ? undefined : { afterRevision },
    signal,
    timeout: 25000
  });

export const getMyMusicList = (signal: AbortSignal) =>
  http.request<PersonalList>("get", "/api/jukebox/my-list", {
    signal,
    timeout: 25000
  });

export const reorderMyMusicList = (
  entryIds: string[],
  expectedRevision: number,
  signal: AbortSignal
) =>
  http.request<PersonalList>("put", "/api/jukebox/my-list/order", {
    data: { entryIds, expectedRevision },
    signal,
    timeout: 45000
  });

export const removeMyMusicItem = (
  id: string,
  expectedRevision: number,
  signal: AbortSignal
) =>
  http.request<PersonalList>(
    "delete",
    `/api/jukebox/my-list/items/${encodeURIComponent(id)}`,
    { data: { expectedRevision }, signal, timeout: 45000 }
  );

export const setMyMusicEnrollment = (
  joined: boolean,
  expectedRevision: number,
  signal: AbortSignal
) =>
  http.request<PersonalList>("put", "/api/jukebox/my-list/enrollment", {
    data: { joined, expectedRevision },
    signal,
    timeout: 45000
  });

export const getMusicFallback = (signal: AbortSignal) =>
  http.request<FallbackList>("get", "/api/jukebox/admin/fallback", {
    signal,
    timeout: 25000
  });

export const saveMusicFallback = (data: FallbackWrite, signal: AbortSignal) =>
  http.request<FallbackList>("put", "/api/jukebox/admin/fallback", {
    data,
    signal,
    timeout: 45000
  });

export const getMusicRecords = (signal: AbortSignal) =>
  http.request<QueueState>("get", "/api/jukebox/admin/records", {
    signal,
    timeout: 25000
  });

export const requestMusic = (
  songId: string,
  requestKey: string,
  signal: AbortSignal
) =>
  http.request<{ request: QueueEntry; replayed: boolean }>(
    "post",
    "/api/jukebox/requests",
    {
      data: { songId, requestKey },
      signal,
      timeout: 45000
    }
  );

export const cancelMusic = (id: string, signal: AbortSignal) =>
  http.request<{ removed: boolean }>(
    "delete",
    `/api/jukebox/requests/${encodeURIComponent(id)}`,
    { signal, timeout: 45000 }
  );

export async function getJukeboxTicket(signal: AbortSignal) {
  const result = await http.request<{ assertion: string }>(
    "post",
    "/api/jukebox/ticket",
    { signal }
  );
  return result.assertion;
}

let pendingSdk: Promise<JukeboxSdk> | undefined;

export function loadJukeboxSdk(): Promise<JukeboxSdk> {
  if (window.SonicJukebox) return Promise.resolve(window.SonicJukebox);
  if (pendingSdk) return pendingSdk;
  pendingSdk = new Promise<JukeboxSdk>((resolve, reject) => {
    const script = document.createElement("script");
    const finish = (error?: Error) => {
      window.clearTimeout(timeout);
      script.onload = script.onerror = null;
      script.remove();
      if (error || !window.SonicJukebox) {
        reject(error ?? new Error("点歌台组件加载失败，请稍后重试"));
      } else resolve(window.SonicJukebox);
    };
    const timeout = window.setTimeout(
      () => finish(new Error("点歌台组件加载超时，请检查网络后重试")),
      10000
    );
    script.src = "/music/embed.js";
    script.onload = () => finish();
    script.onerror = () => finish(new Error("点歌台组件加载失败，请稍后重试"));
    document.head.appendChild(script);
  }).catch(error => {
    pendingSdk = undefined;
    throw error;
  });
  return pendingSdk;
}
