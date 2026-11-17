import type { QueueResponse, QueueState } from "@/api/jukebox";

export function reorderIds(
  ids: string[],
  from: number,
  to: number,
  lockedId?: string | null
): string[] | null {
  if (
    !Number.isInteger(from) ||
    !Number.isInteger(to) ||
    from < 0 ||
    to < 0 ||
    from >= ids.length ||
    to >= ids.length ||
    from === to
  )
    return null;
  const reordered = [...ids];
  reordered.splice(to, 0, ...reordered.splice(from, 1));
  if (lockedId && reordered.indexOf(lockedId) !== ids.indexOf(lockedId))
    return null;
  return reordered;
}

export function canAddPersonal(
  songId: string,
  list?: { items: { song: { id: string } }[]; maxItems: number }
) {
  return (
    !!list &&
    list.items.length < Math.min(list.maxItems, 10) &&
    !list.items.some(item => item.song.id === songId)
  );
}

export function lockedPersonalEntry(
  list?: { items: { id: string; status?: string }[] },
  queue?: { current?: { id: string; origin?: string } | null }
) {
  const playing = list?.items.find(
    item => item.status === "playing" || item.status === "paused"
  );
  if (playing) return playing.id;
  const current = queue?.current;
  return current &&
    current.origin !== "fallback" &&
    list?.items.some(item => item.id === current.id)
    ? current.id
    : null;
}

export function mergeQueue(
  previous: QueueState | undefined,
  incoming: QueueResponse
): QueueState | undefined {
  if (previous && incoming.revision < previous.revision) return previous;
  if (!incoming.unchanged) return incoming as QueueState;
  if (!previous || incoming.revision !== previous.revision) return undefined;
  return {
    ...previous,
    playback: incoming.playback,
    queueMode: incoming.queueMode
  };
}

type FallbackState = {
  revision: number;
  songs: { id: string }[];
  enabled: boolean;
  maxItems: number;
};

export function fallbackPayload(
  list: FallbackState,
  songIds = list.songs.map(song => song.id),
  enabled = list.enabled
) {
  return { songIds, enabled, expectedRevision: list.revision };
}

export function canAddFallback(songId: string, list?: FallbackState) {
  return (
    !!list &&
    list.songs.length < Math.min(list.maxItems, 100) &&
    !list.songs.some(song => song.id === songId)
  );
}
