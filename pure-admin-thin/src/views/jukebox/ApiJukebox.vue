<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { Refresh, Search, Plus, Close, Setting } from "@element-plus/icons-vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import { useUserStore } from "@/store/modules/user";
import { getFeishuAvatars } from "@/api/user";
import {
  getMusicSources,
  searchMusic,
  getMusicQueue,
  getMusicRecords,
  requestMusic,
  getMyMusicList,
  reorderMyMusicList,
  removeMyMusicItem,
  setMyMusicEnrollment,
  getMusicFallback,
  saveMusicFallback,
  type Song,
  type QueueEntry,
  type QueueState
} from "@/api/jukebox";
import { requestKeys } from "./requestKeys";
import SongCover from "./SongCover.vue";
import SongTitle from "./SongTitle.vue";
import LyricsPanel from "./LyricsPanel.vue";
import QueueRow from "./QueueRow.vue";
import QueueRules from "./QueueRules.vue";
import MusicOrderList from "./MusicOrderList.vue";
import { useRevisionList, issueText } from "./listState";
import { useElementBounding, useWindowSize } from "@vueuse/core";
import { createVisiblePoll } from "./visiblePoll";
import { createPlaybackClock } from "./playbackClock";
import {
  canAddPersonal,
  canAddFallback,
  fallbackPayload,
  lockedPersonalEntry,
  mergeQueue
} from "./oneSeat";

const props = defineProps<{ canViewRecords: boolean }>();
const user = useUserStore();
const tab = ref("music");
const query = ref("");
const source = ref<"qq" | "netease">("qq");
const sources = ref<Awaited<ReturnType<typeof getMusicSources>>["sources"]>([]);
const songs = ref<Song[]>([]);
const searched = ref(false);
// 搜索结果分页:一次最多铺 12 张封面,再多就翻页(上游一次返回全部)
const PAGE_SIZE = 12;
const page = ref(1);
const avatars = ref<Record<string, string>>({});
const searching = ref(false);
const refreshing = ref(false);
const queue = ref<QueueState>();
const records = ref<QueueState>();
const filter = ref("");
const error = ref("");
const sourceError = ref("");
const searchError = ref("");
const recordError = ref("");
const busy = ref(new Set<string>());
const accepted = ref(new Set<string>());
const scope = new AbortController();
let searchScope: AbortController | undefined;
let writeVersion = 0;
let queueReadVersion = 0;
let queueReadSignal: AbortSignal | undefined;
const personalList = useRevisionList(getMyMusicList);
const {
  state: personal,
  loading: personalLoading,
  saving: personalSaving,
  stale: personalStale,
  error: personalError,
  notice: personalNotice
} = personalList;
const fallbackList = useRevisionList(getMusicFallback);
const {
  state: fallback,
  loading: fallbackLoading,
  saving: fallbackSaving,
  stale: fallbackStale,
  error: fallbackError,
  notice: fallbackNotice
} = fallbackList;
const keys = requestKeys(
  {
    getItem: key => window.localStorage.getItem(key),
    setItem: (key, value) => window.localStorage.setItem(key, value)
  },
  user.username
);

const labels: Record<string, string> = {
  idle: "待播放",
  loading: "加载中",
  waiting: "等待播放",
  playing: "播放中",
  paused: "已暂停",
  error: "播放异常",
  queued: "待播",
  played: "已播放",
  skipped: "已跳过",
  failed: "播放失败"
};
const sourceNames = { qq: "QQ 音乐", netease: "网易云", library: "本地曲库" };
const statusTone: Record<string, string> = {
  playing: "tone-live",
  paused: "tone-live",
  queued: "tone-wait",
  played: "tone-done",
  skipped: "tone-done",
  failed: "tone-bad"
};
const connected = computed(
  () => sources.value.find(item => item.id === source.value)?.connected === true
);
const oneSeat = computed(() => queue.value?.queueMode === "one-seat");
const fallbackTab = computed(
  () => tab.value === "fallback" && props.canViewRecords && oneSeat.value
);
const pendingSongs = computed(
  () => new Set(personal.value?.items.map(item => item.song.id) ?? [])
);
const lockedId = computed(() =>
  lockedPersonalEntry(personal.value, queue.value)
);
// 刚点成功的那首歌(song id)。它在「我的」列表里那一行会亮一下,告诉人「进来了」。
const justAdded = ref("");
const personalDisabled = computed(
  () =>
    !oneSeat.value ||
    !!error.value ||
    personalStale.value ||
    personalSaving.value ||
    busy.value.size > 0
);
const fallbackDisabled = computed(
  () =>
    !fallbackTab.value ||
    !!error.value ||
    fallbackStale.value ||
    fallbackSaving.value
);
const personalRows = computed(() =>
  (personal.value?.items ?? []).map(item => {
    const status = ["playing", "paused"].includes(item.status)
      ? item.status
      : (queue.value?.playback.state ?? "");
    const locked = item.id === lockedId.value;
    const seat = item.id === personal.value?.seatEntryId;
    return {
      id: item.id,
      song: item.song,
      meta: duration(item.song.duration),
      badge: locked
        ? `${labels[status] || "当前歌曲"} · 已锁定`
        : seat
          ? "排队中"
          : "备选",
      tone: locked ? "live" : seat ? "next" : "wait",
      fresh: item.song.id === justAdded.value
    };
  })
);
// 行要等 my-list 读回来才出现,所以动效的计时从「行真的挂上去」算起,
// 不从点歌成功那一刻算 —— 读得慢时不会动效还没播就先过期。
const mineBody = ref<HTMLElement>();
let freshTimer: ReturnType<typeof setTimeout> | undefined;
watch(
  () => personalRows.value.find(row => row.fresh)?.id,
  id => {
    if (!id) return;
    revealRow(id);
    clearTimeout(freshTimer);
    freshTimer = setTimeout(() => (justAdded.value = ""), 1600);
  },
  { flush: "post" }
);
// 只滚「我的」这一格,不用 scrollIntoView —— 窄屏单栏时各块上下叠着,
// scrollIntoView 会连整页一起滚,把正在翻搜索结果的人拽走。
function revealRow(id: string) {
  const box = mineBody.value;
  if (!box) return;
  const row = box.querySelector(`[data-entry-id="${CSS.escape(id)}"]`);
  if (!row) return;
  const r = row.getBoundingClientRect();
  const b = box.getBoundingClientRect();
  if (r.bottom > b.bottom)
    box.scrollBy({ top: r.bottom - b.bottom, behavior: "smooth" });
  else if (r.top < b.top)
    box.scrollBy({ top: r.top - b.top, behavior: "smooth" });
}
// The strict admin records endpoint is the only place the real requester survives.
function requesterOf(item: QueueEntry) {
  if (item.origin === "fallback" || item.requestedByType === "fallback")
    return { name: "垫场音乐", kind: "自动补位", initial: "垫", uid: "" };
  const name = item.requestedBy?.name?.trim();
  const erp = item.requestedBy?.id?.startsWith("erp:");
  return {
    name: name || "未知点歌人",
    kind: erp ? "ERP 员工" : "原点歌入口",
    initial: (name || "?").slice(0, 1),
    uid: erp ? item.requestedBy!.id.slice(4) : ""
  };
}
const fallbackRows = computed(() =>
  (fallback.value?.songs ?? []).map(song => ({
    id: song.id,
    song,
    meta: duration(song.duration)
  }))
);
const visibleRecords = computed(() => {
  if (!records.value) return [];
  const data = records.value;
  const all = [
    ...(data.current ? [data.current] : []),
    ...data.items,
    ...data.history
  ];
  const needle = filter.value.trim().toLocaleLowerCase();
  return all
    .filter(
      item =>
        !needle ||
        [item.song.title, item.song.artist].some(value =>
          value?.toLocaleLowerCase().includes(needle)
        )
    )
    .sort((a, b) => b.addedAt - a.addedAt)
    .map(item => ({ ...item, requester: requesterOf(item) }));
});
const stageArtFailed = ref(false);
watch(
  () => queue.value?.current?.song.cover,
  () => {
    stageArtFailed.value = false;
  }
);
const pageCount = computed(() =>
  Math.max(1, Math.ceil(songs.value.length / PAGE_SIZE))
);
const pagedSongs = computed(() =>
  songs.value.slice((page.value - 1) * PAGE_SIZE, page.value * PAGE_SIZE)
);
// 浮层的开合完全由搜索状态推导,不另存一个 open 标志 —— 免得两者走散
const resultsOpen = computed(
  () => searching.value || !!songs.value.length || searched.value
);

function closeResults() {
  searchScope?.abort();
  songs.value = [];
  searched.value = false;
  searchError.value = "";
  page.value = 1;
}

function dropAvatar(uid: string) {
  delete avatars.value[uid];
}

// 轮询几秒才落一次地,中间由本地钟补齐。歌词高亮、进度条、右边的计时读同一个
// livePosition —— 两套「当前秒数」并存迟早会打架。
const livePosition = ref(0);
const clock = createPlaybackClock(value => (livePosition.value = value));
watch(
  () => queue.value?.playback,
  playback => (playback ? clock.set(playback) : clock.stop()),
  { immediate: true }
);

const progress = computed(() => {
  const total = queue.value?.playback.duration;
  if (!total) return 0;
  return Math.min(100, Math.max(0, (livePosition.value / total) * 100));
});

// 舞台高度实测。量的是舞台**自己的**顶边，不是页面根节点 ——
// 指挥条与通知位的高度会变（通知位 0 或一行），量根节点还得再减它们。
const stageEl = ref<HTMLElement>();
const { top: stageTop } = useElementBounding(stageEl);
const { height: viewportH } = useWindowSize();
// 切歌时整屏换一次气：氛围层淡入、封面落定、歌词错峰进场。
// 这是页面上唯一一个「所有东西一起动」的时刻，其余时间只有封面在慢转。
const settling = ref(false);
let settleTimer: ReturnType<typeof setTimeout> | undefined;
watch(
  () => queue.value?.current?.song.id,
  id => {
    if (!id) return;
    settling.value = true;
    clearTimeout(settleTimer);
    settleTimer = setTimeout(() => (settling.value = false), 780);
  }
);

const stageStyle = computed(() => {
  const h = Math.round(viewportH.value - stageTop.value - 24);
  return h > 380 ? { "--jb-stage-h": `${h}px` } : undefined;
});

// 右栏两个列表页签。无歌词时右栏专放「我的」，页签让位给固定标题。
const listTab = ref<"next" | "mine">("next");
// LyricsPanel 上报这首歌到底有没有词。初值给 true：宁可先显示歌词区再让位，
// 也不要一上来就把中栏判成队列。
const hasLyrics = ref(true);
// 中栏让给「接下来」：有歌在放但这首没词。
const midIsQueue = computed(() => !!queue.value?.current && !hasLyrics.value);
const showMine = computed(
  () => midIsQueue.value || (oneSeat.value && listTab.value === "mine")
);
const searchPlaceholder = computed(() =>
  connected.value
    ? "搜索歌曲 / 歌手"
    : `${sourceNames[source.value] ?? "当前来源"}未连接，试试另一个`
);
// 通知位一次只说一条，优先级从高到低。原先 5 条 el-alert 竖排，
// 最坏组合能把「正在播放」整个推出首屏。
const topAlert = computed(() => {
  if (error.value) return { text: error.value, tone: "bad" };
  if (sourceError.value) return { text: sourceError.value, tone: "bad" };
  if (queue.value && !queue.value.enabled)
    return { text: "点歌台暂未开放，当前队列仍保留", tone: "warn" };
  if (queue.value && !oneSeat.value)
    return {
      text: "音乐服务尚未支持一人一格排队，当前仅可查看，暂不能修改点歌列表。",
      tone: "warn"
    };
  return null;
});

async function refresh(parentSignal: AbortSignal = scope.signal) {
  if (scope.signal.aborted || parentSignal.aborted || document.hidden) return;
  if (refreshing.value && !queueReadSignal?.aborted) return;
  // Some employee browsers lack AbortSignal.any; keep both cancellation sources.
  const controller = new AbortController();
  const signal = controller.signal;
  const cancel = () => controller.abort();
  scope.signal.addEventListener("abort", cancel, { once: true });
  parentSignal.addEventListener("abort", cancel, { once: true });
  queueReadSignal = signal;
  const read = ++queueReadVersion;
  refreshing.value = true;
  const version = writeVersion;
  try {
    const state = await getMusicQueue(signal, queue.value?.revision);
    if (signal.aborted || read !== queueReadVersion || version !== writeVersion)
      return;
    const merged = mergeQueue(queue.value, state);
    if (!merged) throw new Error("队列版本未能确认，请刷新后重试");
    queue.value = merged;
    error.value = "";
    // Public queue and private lists have independent revision clocks.
    if (oneSeat.value && !busy.value.size) {
      await personalList.load(signal);
      if (!signal.aborted && !personalStale.value && version === writeVersion)
        accepted.value.clear();
    }
    if (fallbackTab.value) {
      await fallbackList.load(signal);
    }
    if (tab.value === "records" && props.canViewRecords)
      await loadRecords(signal);
  } catch (issue) {
    if (
      !signal.aborted &&
      read === queueReadVersion &&
      version === writeVersion
    )
      error.value = issueText(issue);
  } finally {
    scope.signal.removeEventListener("abort", cancel);
    parentSignal.removeEventListener("abort", cancel);
    if (read === queueReadVersion) {
      refreshing.value = false;
      if (!signal.aborted && version !== writeVersion)
        void refresh(parentSignal);
    }
  }
}

async function refreshSources() {
  try {
    const result = await getMusicSources(scope.signal);
    if (scope.signal.aborted) return;
    sources.value = result.sources;
    sourceError.value = "";
    if (!connected.value)
      source.value = result.sources.find(item => item.connected)?.id ?? "qq";
  } catch (issue) {
    if (!scope.signal.aborted) sourceError.value = issueText(issue);
  }
}

async function manualRefresh() {
  await refreshSources();
  await refresh();
}

async function loadRecords(signal: AbortSignal = scope.signal) {
  if (!props.canViewRecords || signal.aborted) return;
  try {
    const result = await getMusicRecords(signal);
    if (!signal.aborted && props.canViewRecords) {
      records.value = result;
      recordError.value = "";
      await loadAvatars(result, signal);
    }
  } catch (issue) {
    if (!signal.aborted && props.canViewRecords) {
      records.value = undefined;
      recordError.value = issueText(issue);
    }
  }
}

/** 点歌记录里那一屏的点歌人头像。取不到就继续用首字母块,不打扰管理员。 */
async function loadAvatars(data: QueueState, signal: AbortSignal) {
  const ids = [
    ...new Set(
      [...(data.current ? [data.current] : []), ...data.items, ...data.history]
        .map(item => item.requestedBy?.id)
        .filter((id): id is string => !!id && id.startsWith("erp:"))
        .map(id => Number(id.slice(4)))
        .filter(id => Number.isInteger(id) && id > 0)
    )
  ].slice(0, 50);
  if (!ids.length) return;
  try {
    const result = await getFeishuAvatars(ids, signal);
    if (!signal.aborted) avatars.value = result.avatars ?? {};
  } catch {
    // 头像是锦上添花,失败保持首字母块即可
  }
}

async function search() {
  searchScope?.abort();
  songs.value = [];
  searched.value = false;
  searchError.value = "";
  page.value = 1;
  if (!query.value.trim() || !connected.value) return;
  const current = new AbortController();
  searchScope = current;
  searching.value = true;
  try {
    const result = await searchMusic(
      query.value.trim(),
      source.value,
      current.signal
    );
    if (!current.signal.aborted) {
      songs.value = result.songs;
      searched.value = true;
    }
  } catch (issue) {
    if (!current.signal.aborted) searchError.value = issueText(issue);
  } finally {
    if (searchScope === current) searching.value = false;
  }
}

// 写入串行。requestKeys 的锁是 per-song 的，两首不同的歌各拿各的锁、
// 完全不互斥；10 首上限又是**纯前端**按本地列表判的，而 refresh() 在写入
// 在途时不读 my-list，本地列表必然陈旧。所以并发添加能越过上限 ——
// 后端的幂等键与 CAS 是最后一道网，不是第一道，这道闸得自己补。
let writeChain: Promise<unknown> = Promise.resolve();
function serialize<T>(task: () => Promise<T>) {
  const next = writeChain.then(task, task);
  writeChain = next.catch(() => undefined);
  return next;
}

// 「我的」是被自己点歌标成过期的,还没读回来。这个过期原因清楚,
// 不该拿它把整页搜索结果置灰(见 addBlocked)。
// ⚠️ 撤销时机是「列表真的读回来了」,不是「runOrder 跑完了」:runOrder 末尾的
// refresh() 撞上一轮在途的轮询会直接返回,列表要等下一轮才读回来 ——
// 按 runOrder 结束来撤,那段空档里整页照样灰(第一版就是这么漏的)。
// 读失败时也撤:那时本地列表是真的不可信了。
const selfStale = ref(false);
watch([personalStale, personalError], ([stale, issue]) => {
  if (!stale || issue) selfStale.value = false;
});

function order(song: Song) {
  return serialize(() => runOrder(song));
}

async function runOrder(song: Song) {
  if (
    personalDisabled.value ||
    !queue.value?.enabled ||
    !song.playable ||
    !canAddPersonal(song.id, personal.value) ||
    accepted.value.has(song.id)
  )
    return;
  busy.value.add(song.id);
  personalList.invalidate();
  selfStale.value = true;
  writeVersion++;
  let requestKey: string | undefined;
  try {
    requestKey = await keys.get(song.id);
    scope.signal.throwIfAborted();
    await requestMusic(song.id, requestKey, scope.signal);
    if (scope.signal.aborted) return;
    writeVersion++;
    accepted.value.add(song.id);
    // 点完就让人看见它排在哪:右栏切到「我的」,新行在那里亮一下。
    // (中栏让给「接下来」时右栏本来就只放「我的」,切页签无害。)
    // ⚠️ 不要再加回「点歌已受理」提示条:它挂在舞台顶上、直到下次点歌才清,
    // 而这里的切页签 + 新行高亮 + 结果行变「已添加」已经说清了(2026-09-23 反馈)。
    // 回执里的 replayed(找回旧回执、没重复入队)对人来说结果一样,也不单独提示。
    justAdded.value = song.id;
    listTab.value = "mine";
    await keys.accepted(song.id, requestKey);
  } catch (issue) {
    if (
      requestKey &&
      (issue as any)?.response?.headers?.["x-jukebox-reset-key"] === "1"
    ) {
      await keys.accepted(song.id, requestKey).catch(() => undefined);
    }
    if (!scope.signal.aborted) ElMessage.error(issueText(issue));
  } finally {
    personalList.invalidate();
    busy.value.delete(song.id);
    writeVersion++;
    if (!scope.signal.aborted) await refresh();
  }
}

function orderIsCurrent(
  ids: string[],
  revision: number,
  kind: "personal" | "fallback"
) {
  const state = kind === "personal" ? personal.value : fallback.value;
  const currentIds =
    kind === "personal"
      ? personal.value?.items.map(item => item.id)
      : fallback.value?.songs.map(song => song.id);
  if (!state || !currentIds) return false;
  if (
    revision !== state.revision ||
    ids.length !== currentIds.length ||
    new Set(ids).size !== ids.length ||
    ids.some(id => !currentIds.includes(id))
  ) {
    const list = kind === "personal" ? personalList : fallbackList;
    list.notice.value = "列表已更新，本次排序未提交，请按最新列表重新调整。";
    void list.load(scope.signal);
    return false;
  }
  return (
    kind !== "personal" ||
    !lockedId.value ||
    ids.indexOf(lockedId.value) === currentIds.indexOf(lockedId.value)
  );
}

async function changePersonal(
  write: (revision: number) => ReturnType<typeof getMyMusicList>
) {
  if (personalDisabled.value) return;
  writeVersion++;
  await personalList.mutate(write, scope.signal);
  writeVersion++;
  if (!scope.signal.aborted) await refresh();
}

function reorderPersonal(ids: string[], revision: number) {
  if (!orderIsCurrent(ids, revision, "personal")) return;
  void changePersonal(expected =>
    reorderMyMusicList(ids, expected, scope.signal)
  );
}

function removePersonal(id: string) {
  if (
    id === lockedId.value ||
    !personal.value?.items.some(item => item.id === id)
  )
    return;
  void changePersonal(revision =>
    removeMyMusicItem(id, revision, scope.signal)
  );
}

function toggleEnrollment() {
  if (!personal.value) return;
  const joined = !personal.value.joined;
  void changePersonal(revision =>
    setMyMusicEnrollment(joined, revision, scope.signal)
  );
}

async function saveFallback(songIds?: string[], enabled?: boolean) {
  if (fallbackDisabled.value || !fallback.value) return;
  const data = fallbackPayload(fallback.value, songIds, enabled);
  writeVersion++;
  await fallbackList.mutate(
    revision =>
      saveMusicFallback({ ...data, expectedRevision: revision }, scope.signal),
    scope.signal
  );
  writeVersion++;
  if (!scope.signal.aborted) await refresh();
}

function reorderFallback(ids: string[], revision: number) {
  if (orderIsCurrent(ids, revision, "fallback")) void saveFallback(ids);
}

function removeFallback(id: string) {
  if (!fallback.value?.songs.some(song => song.id === id)) return;
  void saveFallback(
    fallback.value.songs.filter(song => song.id !== id).map(song => song.id)
  );
}

function addSong(song: Song) {
  if (!fallbackTab.value) return void order(song);
  if (!song.playable || !canAddFallback(song.id, fallback.value)) return;
  void saveFallback([...fallback.value!.songs.map(item => item.id), song.id]);
}

// ⚠️ 这里刻意不用 personalDisabled —— 它含 busy.size > 0 这道全局闸，
// 一次点歌在途期间整页结果会全部置灰，右端的时长还被换成「添加」二字，
// 看起来像整页歌都刚被添加过。只灰在途的那一张。
// 「列表过期」这道闸同理:点歌期间的过期是 runOrder 自己标的,不算数(selfStale);
// 读列表失败之类别的原因造成的过期,本地列表确实不可信,照旧整页置灰。
// 放开不会越过 10 首上限:点歌是串行的,每首执行前 runOrder 都拿刷新后的
// 列表再判一次,后端也会拒。
const addBlocked = computed(
  () =>
    !oneSeat.value || !!error.value || (personalStale.value && !selfStale.value)
);

function addDisabled(song: Song) {
  return (
    !song.playable ||
    (fallbackTab.value
      ? fallbackDisabled.value || !canAddFallback(song.id, fallback.value)
      : addBlocked.value ||
        busy.value.has(song.id) ||
        !queue.value?.enabled ||
        !canAddPersonal(song.id, personal.value) ||
        accepted.value.has(song.id))
  );
}

function addLabel(song: Song) {
  const exists = fallbackTab.value
    ? fallback.value?.songs.some(item => item.id === song.id)
    : pendingSongs.value.has(song.id) || accepted.value.has(song.id);
  return exists ? "已添加" : !song.playable ? "不可播放" : "添加";
}

function duration(value: number) {
  return `${Math.floor(value / 60)}:${String(Math.floor(value % 60)).padStart(2, "0")}`;
}
function timestamp(value: number) {
  return new Date(value).toLocaleString("zh-CN", { hour12: false });
}
// Fills the requester column the anonymous queue left empty: when the room is
// actually playing this is a wait estimate, otherwise just the song length.
function waitLabel(index: number) {
  const state = queue.value;
  if (!state) return "";
  if (state.playback.state !== "playing")
    return `时长 ${duration(state.items[index]?.song.duration ?? 0)}`;
  let seconds = Math.max(
    0,
    (state.playback.duration || 0) - (state.playback.position || 0)
  );
  for (let i = 0; i < index; i += 1)
    seconds += state.items[i]?.song.duration ?? 0;
  return seconds < 60
    ? "1 分钟内播放"
    : `约 ${Math.round(seconds / 60)} 分钟后播放`;
}

watch(source, search);
// 输入框自带的清空按钮点下去,结果也该跟着收 —— 否则清空了浮层还赖着
watch(query, value => {
  if (!value.trim()) closeResults();
});

const searchInput = ref<{ focus?: () => void } | null>(null);
function onEsc(event: KeyboardEvent) {
  if (event.key === "Escape" && resultsOpen.value) return closeResults();
  const typing = /^(INPUT|TEXTAREA)$/.test(
    (event.target as HTMLElement)?.tagName ?? ""
  );
  if (typing) return;
  if (
    event.key === "/" ||
    ((event.ctrlKey || event.metaKey) && event.key === "k")
  ) {
    event.preventDefault();
    searchInput.value?.focus?.();
  }
}
// ⚠️ 门户外壳的全局搜索(lay-search/SearchModal)在 **window** 上挂了
// Enter / ArrowUp / ArrowDown 三个监听，而且它的 handler 里没有「弹窗是否
// 打开」的判据。本页的按键必须自己吃掉，否则在这儿按 ↓ 再按回车会被
// router.push 整页导航走。
function onSearchKey(event: KeyboardEvent) {
  event.stopPropagation();
  if (event.key === "Escape") closeResults();
}
watch(tab, value => {
  if (value === "records") void loadRecords();
  if (value === "fallback" && props.canViewRecords && oneSeat.value)
    void fallbackList.load(scope.signal);
});
watch(oneSeat, enabled => {
  if (!enabled) {
    listTab.value = "next";
    personalList.clear();
    fallbackList.clear();
    if (tab.value === "fallback") tab.value = "music";
  }
});
watch(
  () => props.canViewRecords,
  allowed => {
    if (!allowed) {
      records.value = undefined;
      fallbackList.clear();
      tab.value = "music";
    }
  }
);

const poll = createVisiblePoll(refresh, document);

onMounted(() => {
  void refreshSources();
  poll.start();
  document.addEventListener("keydown", onEsc);
});
onBeforeUnmount(() => {
  scope.abort();
  searchScope?.abort();
  poll.stop();
  clock.stop();
  clearTimeout(settleTimer);
  clearTimeout(freshTimer);
  document.removeEventListener("keydown", onEsc);
});
</script>

<template>
  <div class="music-workbench" :class="{ 'is-split': midIsQueue }">
    <section
      ref="stageEl"
      class="stage"
      :class="{ 'stage-split': midIsQueue, 'is-settling': settling }"
      :style="stageStyle"
      aria-label="当前播放"
    >
      <div
        v-if="queue?.current?.song.cover && !stageArtFailed"
        class="stage-ambient"
        :class="{ 'is-still': queue.playback.state !== 'playing' }"
        aria-hidden="true"
      >
        <img
          class="glow-a"
          :src="queue.current.song.cover"
          alt=""
          referrerpolicy="no-referrer"
          @error="stageArtFailed = true"
        />
        <img
          class="glow-b"
          :src="queue.current.song.cover"
          alt=""
          referrerpolicy="no-referrer"
        />
      </div>

      <!-- 左栏 -->
      <div class="stage-now">
        <template v-if="queue?.current">
          <SongCover
            size="lg"
            :src="queue.current.song.cover"
            :title="queue.current.song.title"
          />
          <div class="stage-kicker">
            <span class="kicker-label">{{
              labels[queue.playback.state] || "正在播放"
            }}</span>
            <span
              v-if="
                queue.current.origin === 'fallback' ||
                queue.current.requestedByType === 'fallback'
              "
              class="pill pill-quiet"
              >垫场音乐</span
            >
            <span v-else-if="queue.current.mine" class="pill pill-mine"
              >我点的</span
            >
          </div>
          <h3 class="stage-title">
            <SongTitle :song="queue.current.song" />
          </h3>
          <p class="stage-artist">{{ queue.current.song.artist }}</p>
          <p v-if="queue.current.song.album" class="stage-album">
            {{ queue.current.song.album }}
          </p>
          <div class="stage-progress">
            <span
              class="stage-bar"
              :style="{ transform: `scaleX(${progress / 100})` }"
            />
          </div>
          <div class="stage-meta">
            <span class="mono">{{ duration(livePosition) }}</span>
            <span class="mono"
              >-{{
                duration(Math.max(0, queue.playback.duration - livePosition))
              }}</span
            >
          </div>
        </template>
        <template v-else>
          <SongCover size="lg" :src="null" title="暂无播放" />
          <div class="stage-kicker">
            <span class="kicker-label">音箱空着</span>
          </div>
          <h3 class="stage-title stage-title-idle">
            {{ queue ? "还没有歌在放，搜一首加进队列" : "正在读取队列" }}
          </h3>
        </template>
      </div>

      <!-- 中栏：搜索结果 / 歌词 / 无歌词时让给「接下来」。
           ⚠️ 三者用 v-show 互换而不是 v-if：LyricsPanel 一旦被卸载，① 它就再也
           报不了「这首有没有歌词」，切歌后中栏会永远卡在队列上；② 它那 20 首的
           歌词缓存也跟着没了，搜一次歌回来要重新打上游。 -->
      <div class="stage-mid">
        <!-- 一次只说一条,优先级最高的那条。
             ⚠️ 它住在中栏**内部**:这一版的立意是框外无元素,放回舞台外面
             就又多出一个框外元素。放中栏而不是横跨三栏,是为了不给舞台加栅格行
             —— 加了行以后「没有提示时三栏落进 auto 行」和窄屏换行都要再排一次。 -->
        <p
          v-if="topAlert"
          class="jb-notice stage-alert"
          :class="`tone-${topAlert.tone}`"
          role="status"
        >
          {{ topAlert.text }}
        </p>
        <form
          class="search-field"
          :class="{ 'is-live': query.trim().length > 0 }"
          @submit.prevent="search"
        >
          <el-icon class="search-lead" aria-hidden="true"><Search /></el-icon>
          <div class="source-pills" role="group" aria-label="音乐来源">
            <button
              v-for="item in sources"
              :key="item.id"
              type="button"
              class="source-pill"
              :class="{ 'is-on': source === item.id }"
              :disabled="!item.connected"
              :title="item.connected ? item.name : `${item.name}（未连接）`"
              @click="source = item.id"
            >
              {{ item.name }}
            </button>
          </div>
          <input
            ref="searchInput"
            v-model="query"
            type="search"
            class="search-input"
            :placeholder="searchPlaceholder"
            aria-label="歌曲或歌手"
            maxlength="200"
            autocomplete="off"
            @keydown="onSearchKey"
          />
          <button
            v-if="query"
            type="button"
            class="search-clear"
            title="清空"
            aria-label="清空搜索"
            @click="query = ''"
          >
            ✕
          </button>
          <button
            v-if="query.trim()"
            class="search-go"
            type="submit"
            :disabled="!connected || searching"
            title="搜索"
            aria-label="搜索"
          >
            <el-icon><Search /></el-icon>
          </button>
        </form>
        <div v-if="resultsOpen" class="mid-pane">
          <div class="res-head">
            <span class="res-count" role="status" aria-live="polite">{{
              searching ? "正在搜索" : `${songs.length} 个结果`
            }}</span>
            <el-button class="res-close" text @click="closeResults"
              >Esc 返回歌词</el-button
            >
          </div>
          <p v-if="searchError" class="jb-notice tone-bad" role="status">
            {{ searchError }}
          </p>
          <div
            class="res-body"
            :class="{ 'is-stale': searching && pagedSongs.length > 0 }"
          >
            <div
              v-if="searching && !pagedSongs.length"
              class="res-skeleton"
              aria-hidden="true"
            >
              <div v-for="i in 8" :key="i" class="res-row res-skel">
                <span class="sk sk-art" />
                <span class="sk-text">
                  <span
                    class="sk sk-title"
                    :style="{ width: `${62 - (i % 3) * 11}%` }"
                  />
                  <span
                    class="sk sk-sub"
                    :style="{ width: `${38 - (i % 4) * 6}%` }"
                  />
                </span>
                <span class="sk sk-dur" />
                <span class="sk sk-add" />
              </div>
            </div>
            <EmptyState
              v-if="searched && !songs.length && !searching && !searchError"
              title="没有找到匹配的歌曲"
              description="换个关键词或切换音乐来源再试。"
            />
            <div
              v-for="song in pagedSongs"
              :key="song.id"
              class="res-row"
              :class="{ 'is-off': addDisabled(song) }"
            >
              <SongCover size="card" :src="song.cover" :title="song.title" />
              <div class="song-info">
                <strong><SongTitle :song="song" /></strong>
                <span>{{
                  song.album ? `${song.artist} · ${song.album}` : song.artist
                }}</span>
              </div>
              <span v-if="addDisabled(song)" class="res-state">{{
                addLabel(song)
              }}</span>
              <span v-else class="res-dur mono">{{
                duration(song.duration)
              }}</span>
              <el-button
                class="res-add"
                :icon="Plus"
                :loading="fallbackTab ? fallbackSaving : busy.has(song.id)"
                :disabled="addDisabled(song)"
                :title="`${addLabel(song)}${song.title}`"
                :aria-label="`${addLabel(song)}${song.title}`"
                @click="addSong(song)"
              />
            </div>
          </div>
          <div v-if="pageCount > 1" class="res-foot">
            <el-button :disabled="page <= 1" @click="page -= 1"
              >上一页</el-button
            >
            <span class="pop-page">第 {{ page }} / {{ pageCount }} 页</span>
            <el-button :disabled="page >= pageCount" @click="page += 1"
              >下一页</el-button
            >
          </div>
        </div>

        <LyricsPanel
          v-if="queue?.current"
          v-show="!resultsOpen && !midIsQueue"
          class="stage-lyrics"
          :song-id="queue.current.song.id"
          :position="livePosition"
          :duration="queue.playback.duration"
          :playback-state="queue.playback.state"
          :stale="!!error"
          @has-lines="hasLyrics = $event"
        />

        <!-- 没歌词就别硬撑一块空面板，把「接下来」摆过来。
             ⚠️ 这里必须是独立的 v-if，不能写成上面那条的 v-else-if：
             LyricsPanel 的条件是「有没有歌在放」，有歌时它恒真，
             接在后面的分支就成了死代码，中栏会整块空掉。 -->
        <div v-if="!resultsOpen && midIsQueue" class="mid-pane">
          <div class="list-head">
            <span class="list-title">接下来</span>
            <QueueRules />
          </div>
          <div class="list-body">
            <EmptyState v-if="!queue?.items.length" title="队列是空的" />
            <QueueRow
              v-for="(item, index) in queue?.items ?? []"
              :key="item.id"
              :item="item"
              :meta="waitLabel(index)"
            />
          </div>
        </div>

        <p v-if="!resultsOpen && !queue?.current" class="stage-idle-hint">
          等一首歌开始
        </p>
      </div>

      <!-- 右栏：接下来 / 我的 -->
      <div class="stage-side">
        <div class="list-head">
          <div
            v-if="oneSeat && !midIsQueue"
            class="list-tabs"
            role="group"
            aria-label="队列视图"
          >
            <button
              type="button"
              :aria-pressed="listTab === 'next'"
              @click="listTab = 'next'"
            >
              接下来 {{ queue?.items.length ?? 0 }}
            </button>
            <button
              type="button"
              :aria-pressed="listTab === 'mine'"
              @click="listTab = 'mine'"
            >
              我的 {{ personal?.items.length ?? 0 }}
            </button>
          </div>
          <span v-else class="list-title">{{
            midIsQueue ? "我的列表" : "接下来"
          }}</span>
          <QueueRules />
          <div class="list-actions">
            <el-button
              :icon="Refresh"
              :loading="refreshing"
              title="刷新队列"
              aria-label="刷新队列"
              @click="manualRefresh"
            />
            <el-button
              v-if="canViewRecords"
              class="jb-admin"
              :icon="Setting"
              title="点歌记录与垫场列表"
              aria-label="点歌记录与垫场列表"
              @click="tab = 'records'"
            />
          </div>
        </div>

        <div v-if="showMine" ref="mineBody" class="list-body">
          <p v-if="personalNotice" class="jb-notice tone-warn" role="status">
            {{ personalNotice }}
          </p>
          <p v-else-if="personalError" class="jb-notice tone-bad" role="status">
            {{ personalError }}
          </p>
          <!-- ⚠️ 别包 v-loading:删歌 / 排序保存那一下,它的白遮罩会闪一整块
               (同 .res-skel 那条注释)。首次读取有下面那行文字占位,不需要遮罩。 -->
          <div
            class="order-wrap"
            :class="{ 'is-saving': personalSaving }"
            :aria-busy="personalSaving || personalLoading"
          >
            <MusicOrderList
              v-if="personal"
              :items="personalRows"
              :revision="personal.revision"
              :locked-id="lockedId"
              :disabled="personalDisabled"
              label="我的点歌顺序"
              @reorder="reorderPersonal"
              @remove="removePersonal"
            />
            <EmptyState
              v-if="personal && !personal.items.length"
              title="我的列表暂无歌曲"
              description="搜一首加进来。"
            />
            <p v-else-if="!personal && !personalError" class="muted">
              正在读取我的列表
            </p>
          </div>
          <div class="list-foot">
            <span class="muted">{{ personal?.items.length ?? "—" }} / 10</span>
            <el-button
              class="head-action"
              :icon="personal?.joined ? Close : Plus"
              :loading="personalSaving"
              :disabled="personalDisabled || !personal"
              @click="toggleEnrollment"
              >{{ personal?.joined ? "不点了" : "加入排队" }}</el-button
            >
          </div>
        </div>

        <div v-else class="list-body">
          <p v-if="!queue" class="muted">正在读取队列</p>
          <EmptyState
            v-else-if="!queue.items.length"
            title="队列是空的"
            description="现在点歌，下一首就是你的。"
          />
          <TransitionGroup tag="div" name="queue">
            <QueueRow
              v-for="(item, index) in queue?.items ?? []"
              :key="item.id"
              :item="item"
              :meta="waitLabel(index)"
            />
          </TransitionGroup>
        </div>
      </div>
    </section>

    <!-- 管理员覆盖层：点歌记录 / 垫场列表 -->
    <div
      v-if="canViewRecords && tab !== 'music'"
      class="admin-sheet"
      role="dialog"
      aria-modal="true"
      aria-label="点歌记录与垫场列表"
      @click.self="tab = 'music'"
    >
      <div class="admin-body">
        <div class="admin-head">
          <div class="list-tabs" role="group" aria-label="管理员视图">
            <button
              type="button"
              :aria-pressed="tab === 'records'"
              @click="tab = 'records'"
            >
              点歌记录
            </button>
            <button
              v-if="oneSeat"
              type="button"
              :aria-pressed="tab === 'fallback'"
              @click="tab = 'fallback'"
            >
              垫场列表
            </button>
          </div>
          <el-button text @click="tab = 'music'">关闭</el-button>
        </div>

        <div v-if="tab === 'records'" class="admin-panel">
          <div class="records-toolbar">
            <el-input
              v-model="filter"
              :prefix-icon="Search"
              placeholder="点歌人 / 歌曲 / 歌手"
              aria-label="筛选点歌记录"
              clearable
            />
            <span class="muted"
              >当前队列及最近
              {{ records?.historyLimit ?? 50 }} 条已结束记录</span
            >
          </div>
          <p v-if="recordError" class="jb-notice tone-bad" role="status">
            {{ recordError }}
          </p>
          <div v-else-if="records" class="records-list">
            <div class="record-heading">
              <span>点歌人</span><span>歌曲 / 歌手</span><span>点歌时间</span
              ><span>状态</span>
            </div>
            <div
              v-for="item in visibleRecords"
              :key="item.id"
              class="record-row"
              :class="{ 'record-mine': item.mine }"
            >
              <div class="requester">
                <img
                  v-if="avatars[item.requester.uid]"
                  class="monogram monogram-img"
                  :src="avatars[item.requester.uid]"
                  alt=""
                  referrerpolicy="no-referrer"
                  @error="dropAvatar(item.requester.uid)"
                />
                <span v-else class="monogram" aria-hidden="true">{{
                  item.requester.initial
                }}</span>
                <span class="requester-text">
                  <strong>{{ item.requester.name }}</strong
                  ><small>{{ item.requester.kind }}</small>
                </span>
              </div>
              <div class="song-info">
                <strong><SongTitle :song="item.song" /></strong
                ><span
                  >{{ item.song.artist }} ·
                  {{ sourceNames[item.song.source] }}</span
                >
              </div>
              <time>{{ timestamp(item.addedAt) }}</time>
              <span class="status-pill" :class="statusTone?.[item.status]">{{
                labels[item.status] || item.status
              }}</span>
            </div>
            <EmptyState
              v-if="!visibleRecords.length"
              title="没有匹配的点歌记录"
            />
          </div>
          <p v-else-if="!recordError" class="muted">正在读取点歌记录</p>
        </div>

        <div v-else class="admin-panel">
          <div class="records-toolbar">
            <span class="muted"
              >{{ fallback?.songs.length ?? "—" }} / 100 ·
              员工队列空时循环播放这里的歌</span
            >
            <el-switch
              :model-value="fallback?.enabled ?? false"
              active-text="启用垫场"
              aria-label="启用垫场"
              :loading="fallbackSaving"
              :disabled="fallbackDisabled || !fallback"
              @change="value => saveFallback(undefined, value === true)"
            />
          </div>
          <p v-if="fallbackNotice" class="jb-notice tone-warn" role="status">
            {{ fallbackNotice }}
          </p>
          <p v-else-if="fallbackError" class="jb-notice tone-bad" role="status">
            {{ fallbackError }}
          </p>
          <p
            v-if="fallback && fallback.songs.length >= 100"
            class="muted"
            role="status"
          >
            垫场列表已满（100 首）
          </p>
          <div
            class="order-wrap"
            :class="{ 'is-saving': fallbackSaving }"
            :aria-busy="fallbackSaving || fallbackLoading"
          >
            <MusicOrderList
              v-if="fallback"
              :items="fallbackRows"
              :revision="fallback.revision"
              :disabled="fallbackDisabled"
              label="垫场歌曲顺序"
              @reorder="reorderFallback"
              @remove="removeFallback"
            />
            <EmptyState
              v-if="fallback && !fallback.songs.length"
              title="垫场列表暂无歌曲"
              description="员工队列空时循环播放这里的歌。"
            />
            <p v-else-if="!fallback && !fallbackError" class="muted">
              正在读取垫场列表
            </p>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped lang="scss">
/* 点歌台是被授权的「好玩页」例外(同 /lunch-roulette),不走 STYLE.md 的冷蓝工程风。
 * 视觉语言参照 Apple Music:封面当主角、氛围色从封面里取、chrome 安静、
 * 圆角厚实、列表分隔线从封面右边缘才起。强调色仍留在门户品牌蓝色阶内。 */
.music-workbench {
  --jb-accent: var(--brand-600);
  --jb-accent-soft: color-mix(in srgb, var(--brand-600) 12%, transparent);
  --jb-tint: color-mix(in srgb, var(--brand-600) 7%, transparent);
  --jb-pill-bg: var(--brand-600);
  --jb-pill-ink: #fff;
  --jb-hover-mix: #000;
  --jb-skel: rgb(28 20 16 / 9%);
  --jb-skel-hi: rgb(28 20 16 / 4%);
  --jb-danger-ink: color-mix(in srgb, var(--danger) 68%, #000);
  /* 一套尺度。审计时这里散着 14 种圆角值。 */
  --jb-r-panel: 20px;
  --jb-r-card: 14px;
  --jb-r-ctl: 12px;
  --jb-r-pill: 999px;

  /* 版面栅格只定义这一次,指挥条与舞台共用 —— 于是「搜索框对齐它的结果、
     队列控件对齐队列」是结构保证的,不是靠两处手写的数字碰巧一致。
     改栏宽只改这一行(以及下面 .is-split / 两个媒体查询里的同名变量)。 */
  --jb-grid: 340px minmax(0, 700px) minmax(360px, 1fr);

  /* 中栏里「一行字该多宽」只定义这一次:歌词和搜索条共用,
     于是这一栏从上到下是同一条轴。LyricsPanel 的 --lyric-measure 读它。 */
  --jb-measure: 620px;
  --jb-card: var(--jb-r-panel);
  --jb-art-shadow:
    0 1px 2px rgb(28 20 16 / 10%), 0 4px 10px rgb(28 20 16 / 8%),
    0 16px 40px rgb(28 20 16 / 12%);
  --jb-panel-shadow:
    0 1px 2px rgb(10 14 20 / 4%), 0 10px 28px rgb(10 14 20 / 5%);
  --jb-glow: 0.82;
  --jb-scroll: rgb(17 23 32 / 22%);

  min-width: 0;
  max-width: 1760px;
  margin-inline: auto;
  font-size: var(--text-base);
  color: var(--ink-body);

  :deep(.el-alert) {
    margin-bottom: 12px;
    border-radius: 12px;
  }

  :deep(.el-alert__title),
  :deep(.el-input__inner),
  :deep(.el-select__selected-item) {
    font-size: var(--text-base);
  }

  /* Apple 的输入框是填充块,没有描边 */
  :deep(.el-input__wrapper) {
    background: var(--surface-panel);
    border-radius: var(--jb-r-ctl);
    box-shadow: 0 0 0 1px var(--line);
  }

  :deep(.el-input__wrapper.is-focus) {
    box-shadow: 0 0 0 2px var(--jb-accent-soft);
  }
}

html.dark .search-pop {
  box-shadow:
    0 0 0 1px var(--line-strong),
    0 18px 48px rgb(0 0 0 / 55%);
}

html.dark .music-workbench {
  /* 深色底上 brand-600(#3877d6)对正文只有 4.0:1,文字与实心块换到 brand-300。 */
  --jb-accent: var(--brand-300);
  --jb-accent-soft: color-mix(in srgb, var(--brand-400) 26%, transparent);
  --jb-tint: color-mix(in srgb, var(--brand-400) 15%, transparent);
  --jb-pill-bg: var(--brand-300);
  --jb-pill-ink: var(--ink-1000);
  --jb-hover-mix: #fff;
  --jb-skel: rgb(255 255 255 / 10%);
  --jb-skel-hi: rgb(255 255 255 / 4%);
  --jb-danger-ink: color-mix(in srgb, var(--danger) 55%, #fff);
  --jb-art-shadow:
    0 1px 2px rgb(0 0 0 / 40%), 0 4px 10px rgb(0 0 0 / 28%),
    0 18px 44px rgb(0 0 0 / 34%);
  --jb-panel-shadow: none;
  --jb-scroll: rgb(210 225 245 / 20%);
  --jb-glow: 0.62;
}

/* ---------- 正在播放 ---------- */
.stage {
  position: relative;
  display: flex;
  flex-wrap: wrap;
  gap: 26px;
  align-items: center;
  padding: 30px 32px;
  margin-bottom: 20px;
  overflow: hidden;
  background: var(--surface-panel);
  border-radius: var(--jb-r-panel);
}

/* 封面模糊成氛围色,再压一层同色 scrim 保证文字对比度 */
.stage::after {
  position: absolute;
  inset: 0;
  z-index: 0;
  content: "";
  background: color-mix(in srgb, var(--surface-panel) 72%, transparent);
}

.stage > * {
  position: relative;
  z-index: 1;
}

/* 氛围层：两层封面反向自转。模糊只在父层做一次 —— 每层各自 blur 会把
   全尺寸高斯算两遍。steps() 把它量化成每秒 3 帧：连续旋转会让这层大高斯
   每一帧重算，核显上是整页最贵的一笔。Apple Music Web 自己钉在 15fps。 */
.stage-ambient {
  position: absolute;
  inset: 0;
  z-index: 0;
  overflow: hidden;
  border-radius: inherit;
  opacity: var(--jb-glow);
  filter: blur(72px) saturate(1.9);
}

.stage-ambient img {
  position: absolute;
  aspect-ratio: 1;
  object-fit: cover;
}

.glow-a {
  top: -24%;
  left: -12%;
  width: 78%;
  animation: jb-spin 120s steps(360) infinite;
}

.glow-b {
  right: -10%;
  bottom: -20%;
  width: 56%;
  animation: jb-spin 84s steps(360) reverse infinite;
}

/* 切歌：氛围层淡入。⚠️ 只过渡 opacity，绝不过渡 filter ——
   过渡模糊半径意味着每一帧重算一次全尺寸高斯，是这套里最贵的一件事。 */
.stage.is-settling .stage-ambient {
  animation: jb-fade-in 780ms ease;
}

/* 封面落定，不是淡入 —— 它是这一屏的主体，该有重量 */
.stage.is-settling :deep(.cover-lg) {
  animation: jb-settle 620ms cubic-bezier(0.22, 1, 0.36, 1);
}

@keyframes jb-fade-in {
  from {
    opacity: 0;
  }
}

@keyframes jb-settle {
  from {
    transform: scale(1.035);
    opacity: 0.55;
  }
}

/* 不在放就停 —— 一个与音乐无关的永动背景是噪音 */
.stage-ambient.is-still img {
  animation-play-state: paused;
}

@keyframes jb-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .stage-ambient img,
  .stage.is-settling .stage-ambient,
  .stage.is-settling :deep(.cover-lg) {
    animation: none;
  }
}

.stage-lyrics {
  box-sizing: border-box;
  flex: 1 1 auto;
  min-height: 0;
  max-width: 100%;
  margin-top: 0;
}

.stage-kicker {
  display: flex;
  gap: 10px;
  align-items: center;
  margin-bottom: 8px;
}

.kicker-label {
  font-size: 13px;
  font-weight: 500;
  color: var(--ink-muted);
}

.stage-title {
  margin: 0;
  overflow: hidden;
  text-overflow: ellipsis;

  /* 得意黑 —— 门户唯一的 display 字体，本就是给「头条 / 大数字」准备的。
     目前全站只有 /lunch-roulette 在用，两个娱乐页因此共用一个声音。
     选它不是因为好看，是因为它是唯一**中英都覆盖**的那张牌：换 inter-tight
     之类，中文会掉回雅黑，同一行里「有性格的英文 + 平淡的中文」比统一
     用 Inter 更难看。歌词区不用它，正是因为那里中英逐行交替。 */
  font-family: var(--font-display);
  font-size: clamp(28px, 2.4vw, 42px);

  /* ⚠️ 得意黑只有一个字重（@font-face 里写死 font-weight: normal）。
     改回 600/700 会触发浏览器合成加粗，字面发糊。
     同理别补 font-style: italic —— 字库本身是 Oblique 却声明成 normal，
     再加一次会二次倾斜。 */
  font-weight: 400;
  line-height: 1.12;

  /* 负 tracking 是给 Inter 调的。得意黑本身又窄又斜，再收就挤成一团。 */
  letter-spacing: 0;
  color: var(--ink-strong);
  white-space: nowrap;
}

.stage-title-idle {
  /* 空态是 21px 的注脚，不是展示位 —— 得意黑全页只出现在最大的那一处，
     别处一律拨回正文字体，否则那一点倾斜会读成「样式坏了」而不是「有意为之」。 */
  font-family: var(--font-sans);
  font-size: 21px;
  font-weight: 500;
  color: var(--ink-muted);
  letter-spacing: 0;
  white-space: normal;
}

.stage-artist {
  margin: 3px 0 20px;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 17px;
  color: var(--ink-muted);
  white-space: nowrap;
}

.stage-progress {
  height: 4px;
  overflow: hidden;
  background: var(--surface-inset);
  border-radius: var(--jb-r-pill);
}

.stage-bar {
  display: block;
  width: 100%;
  height: 100%;
  background: var(--jb-accent);
  border-radius: var(--jb-r-pill);
  transform-origin: left center;
  transition: transform 0.25s linear;
}

.stage-meta {
  display: flex;
  gap: 12px;
  align-items: baseline;
  justify-content: space-between;
  margin-top: 7px;
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
  color: var(--ink-faint);
}

.eq-live i {
  animation: eq 0.9s ease-in-out infinite alternate;
}

.eq-live i:nth-child(2) {
  animation-delay: 0.18s;
}

.eq-live i:nth-child(3) {
  animation-delay: 0.36s;
}

.eq-live i:nth-child(4) {
  animation-delay: 0.1s;
}

@keyframes eq {
  from {
    transform: scaleY(0.18);
  }

  to {
    transform: scaleY(1);
  }
}

.head-action {
  margin-left: auto;
}

.muted {
  font-size: var(--text-base);
  color: var(--ink-muted);
}

/* 一条搜索栏 = 一个视觉对象:来源退化成字段内的药丸(只有两个来源,下拉是杀鸡用牛刀),
 * 搜索退化成右端一个图标键。 */
/* 一条搜索栏 = 一个视觉对象：来源药丸在里面，输入在中间，实心搜索键收右端。
   ⚠️ 输入用的是**原生 input**，不是 el-input —— element-plus 的内部聚焦态
   自带一圈 box-shadow，和这里的外圈叠起来就是两道环，怎么盖都会漏。 */
/* 搜索条坐在中栏顶部、歌词正上方。
   ⚠️ 静止态**没有底色、没有描边**,只是一行「🔍 搜索歌曲 / 歌手」。
   理由:一天里绝大多数时候没人在搜索,而这一栏是整屏最精致的地方 ——
   常驻一个填满的控件,等于把最像 UI 的东西压在歌词头上(2026-09-21 现场反馈
   「太突兀」)。要用的时候(聚焦或已经打了字)才长出底色、蓝环和来源选择。
   宽度与歌词同轴(--jb-measure),这一栏从上到下是一条线。 */
.search-field {
  display: flex;
  flex: none;
  gap: 8px;
  align-items: center;
  width: min(100%, var(--jb-measure));
  min-width: 0;
  height: 44px;
  padding: 0 6px 0 10px;
  margin-inline: auto;
  background: transparent;
  border-radius: var(--jb-r-pill);
  transition:
    box-shadow 0.18s ease,
    background 0.18s ease;
}

.search-field:hover:not(:focus-within):not(.is-live) {
  background: var(--jb-tint);
}

.search-field:focus-within,
.search-field.is-live {
  padding-left: 6px;
  background: var(--surface-sunken);
  box-shadow: inset 0 0 0 1.5px var(--jb-accent);
}

/* 前导放大镜只在静止态露面;一旦开工,右边的提交按钮接手,
   避免同一个控件里出现两个放大镜。 */
.search-lead {
  flex: none;
  color: var(--ink-muted);
  font-size: 17px;
}

.search-field:focus-within .search-lead,
.search-field.is-live .search-lead {
  display: none;
}

/* 来源选择是次要决定(多数人用默认的 QQ 音乐),静止态不占视觉预算。
   ⚠️ 必须写成 .search-field .source-pills(0,2,0):下面那条 .source-pills
   的 display:flex 是 (0,1,0) 但位置在后,同分时它会赢。 */
.search-field .source-pills {
  display: none;
}

.search-field:focus-within .source-pills,
.search-field.is-live .source-pills {
  display: flex;
}

.search-input {
  flex: 1;
  min-width: 0;
  height: 100%;
  padding: 0 4px;
  color: var(--ink-strong);
  font: inherit;
  /* 16px 是硬性的：低于它 iOS Safari 聚焦会把整页缩放 */
  font-size: 16px;
  background: transparent;
  border: 0;
  outline: 0;
}

.search-input::placeholder {
  /* ⚠️ 同 QueueRules 的 .rules-btn：--ink-faint 在这里是 2.78:1。
     placeholder 是真的要读的提示文案，不是装饰。 */
  color: var(--ink-muted);
}

.search-input::-webkit-search-cancel-button {
  display: none;
}

.search-clear,
.search-go {
  display: grid;
  flex: none;
  place-items: center;
  cursor: pointer;
  border: 0;
  transition:
    background 0.15s ease,
    color 0.15s ease;
}

.search-clear {
  width: 28px;
  height: 28px;
  /* 同 .rules-btn：--ink-faint 在这块底上不到 3.5:1，而这是个可点的 ✕。 */
  color: var(--ink-muted);
  font-size: 13px;
  background: transparent;
  border-radius: var(--jb-r-pill);
}

.search-clear:hover {
  color: var(--ink-strong);
  background: var(--surface-inset, var(--jb-accent-soft));
}

/* 幽灵按钮。原来是实心蓝块,在指挥条里没问题,挪到歌词正上方就太吵 ——
   这一屏已经有「QQ 音乐」选中态和「我点的」两处蓝了。回车照样能搜。 */
.search-go {
  width: 36px;
  height: 36px;
  color: var(--ink-muted);
  background: transparent;
  border-radius: var(--jb-r-pill);
}

.search-go:hover:not(:disabled) {
  color: var(--ink-strong);
  background: var(--surface-inset, var(--jb-accent-soft));
}

.search-go:disabled {
  color: var(--ink-faint, var(--ink-muted));
  cursor: not-allowed;
  background: transparent;
}

.source-pills {
  display: flex;
  flex-shrink: 0;
  gap: 2px;
  padding: 2px;
  background: var(--surface-sunken);
  border-radius: var(--jb-r-pill);
}

.source-pill {
  padding: 5px 13px;
  font-family: inherit;
  font-size: 13.5px;
  color: var(--ink-muted);
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: var(--jb-r-pill);
}

.source-pill.is-on {
  font-weight: 600;
  color: var(--jb-pill-ink);
  background: var(--jb-pill-bg);
}

.source-pill:disabled {
  color: var(--ink-ghost);
  cursor: not-allowed;
}

.pop-page {
  font-size: 13.5px;
  font-variant-numeric: tabular-nums;
  color: var(--ink-muted);
}

/* 搜索结果是封面网格,不是「一行字 + 右边一个孤零零的按钮」 */

/* 只有搜索中才需要给 el-loading 的遮罩留盒子;平时留着就是一块空白板 */
/* 触屏没有 hover,而且不能只按宽度兜底 —— iPad 竖屏 768px、手机横屏 844px
 * 都 > 640px,只靠 max-width 那条的话「添加」按钮在这些设备上永远看不见。 */
@media (hover: none) {
  .card-art .add-btn {
    opacity: 1;
  }
}

.song-info {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  overflow-wrap: anywhere;
}

.song-info strong,
.requester-text strong {
  font-size: 15px;
  font-weight: 600;
  color: var(--ink-strong);
  letter-spacing: -0.01em;
}

.song-info span,
.requester-text small {
  font-size: 13.5px;
  color: var(--ink-muted);
}

.pill {
  padding: 2px 9px;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.5;
  white-space: nowrap;
  border-radius: var(--jb-r-pill);
}

.pill-mine {
  color: var(--jb-accent);
  background: var(--jb-accent-soft);
}

.pill-quiet {
  color: var(--ink-muted);
  background: var(--surface-sunken);
}

.queue-move,
.queue-enter-active,
.queue-leave-active {
  transition:
    transform 0.28s cubic-bezier(0.16, 1, 0.3, 1),
    opacity 0.28s ease;
}

.queue-enter-from,
.queue-leave-to {
  opacity: 0;
  transform: translateY(-6px);
}

.queue-leave-active {
  position: absolute;
}

/* ---------- 点歌记录(仅管理员) ---------- */
.records-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  margin-bottom: 14px;

  .el-input {
    max-width: 320px;
  }
}

.record-heading,
.record-row {
  position: relative;
  display: grid;
  grid-template-columns:
    minmax(118px, 1.2fr) minmax(150px, 2.4fr) minmax(128px, 1.3fr)
    80px;
  gap: 16px;
  align-items: center;
  padding: 10px;
  border-radius: var(--jb-r-ctl);
}

.record-heading {
  font-size: 13px;
  color: var(--ink-muted);
}

.record-row::after {
  position: absolute;
  right: 10px;
  bottom: 0;
  left: 52px;
  height: 1px;
  content: "";
  background: var(--line);
}

.record-row:last-child::after,
.record-row:hover::after,
.record-mine::after {
  display: none;
}

.record-row:hover {
  background: var(--surface-sunken);
}

.record-mine {
  background: var(--jb-tint);
}

.record-row > * {
  min-width: 0;
  overflow-wrap: anywhere;
}

.requester {
  display: flex;
  gap: 10px;
  align-items: center;
}

.monogram {
  display: grid;
  flex-shrink: 0;
  place-items: center;
  width: 32px;
  height: 32px;
  font-size: 14px;
  font-weight: 600;
  color: var(--ink-muted);
  background: var(--surface-sunken);
  border-radius: var(--jb-r-pill);
}

.record-mine .monogram {
  color: var(--jb-pill-ink);
  background: var(--jb-pill-bg);
}

.requester-text {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.record-row time {
  font-size: 13.5px;
  font-variant-numeric: tabular-nums;
  color: var(--ink-muted);
}

.status-pill {
  justify-self: start;
  padding: 3px 10px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-muted);
  white-space: nowrap;
  background: var(--surface-sunken);
  border-radius: var(--jb-r-pill);
}

.status-pill.tone-live {
  color: var(--jb-accent);
  background: var(--jb-accent-soft);
}

.status-pill.tone-wait {
  color: var(--ink-body);
  background: var(--surface-inset);
}

.status-pill.tone-bad {
  color: var(--jb-danger-ink);
  background: color-mix(in srgb, var(--danger) 12%, transparent);
}

/* ---------- Element Plus 强调色 ---------- */
.music-workbench :deep(.el-button) {
  border-radius: var(--jb-r-ctl);
}

.music-workbench :deep(.el-button--primary) {
  --el-button-bg-color: var(--jb-pill-bg);
  --el-button-border-color: var(--jb-pill-bg);
  --el-button-text-color: var(--jb-pill-ink);
  --el-button-hover-bg-color: color-mix(
    in srgb,
    var(--jb-pill-bg) 86%,
    var(--jb-hover-mix)
  );
  --el-button-hover-border-color: var(--el-button-hover-bg-color);
  --el-button-hover-text-color: var(--jb-pill-ink);
  --el-button-active-bg-color: var(--el-button-hover-bg-color);
  --el-button-active-border-color: var(--el-button-hover-bg-color);
}

.music-workbench :deep(.el-switch.is-checked .el-switch__core) {
  background-color: var(--jb-accent);
  border-color: var(--jb-accent);
}

@media (prefers-reduced-motion: reduce) {
  .eq-live i {
    animation: none;
  }

  .stage-bar,
  .queue-move,
  .queue-enter-active,
  .queue-leave-active {
    transition: none;
  }
}

@media (max-width: 1000px) {
  .music-columns {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 640px) {
  .music-workbench {
    padding: 0 4px;
  }

  .stage {
    flex-wrap: wrap;
    gap: 18px;
    padding: 22px 18px;
  }

  .stage-title {
    font-size: 24px;
  }

  .stage-artist {
    margin-bottom: 16px;
    font-size: 15px;
  }

  .stage-text {
    flex-basis: calc(100% - 138px);
  }

  .stage-lyrics {
    order: 0;
  }

  .equalizer {
    display: none;
  }

  .panel {
    padding: 18px 16px;
  }

  .panel-head h3 {
    font-size: 18px;
  }

  .search-bar {
    flex-wrap: wrap;

    .el-input {
      flex: 1;
      min-width: 160px;
    }
  }

  .queue-row {
    flex-wrap: wrap;
    row-gap: 6px;
    padding: 10px 8px;
  }

  .queue-row::after {
    left: 66px;
  }

  .song-grid {
    grid-template-columns: repeat(auto-fill, minmax(104px, 1fr));
    gap: 18px 12px;
  }

  .card-art .add-btn {
    opacity: 1;
  }

  .queue-row .song-info {
    flex-basis: calc(100% - 92px);
  }

  .queue-meta {
    flex-basis: 100%;
    flex-direction: row;
    gap: 8px;
    align-items: center;
    justify-content: flex-end;
    max-width: none;
  }

  .records-toolbar {
    flex-direction: column;
    gap: 8px;
    align-items: stretch;
  }

  .records-toolbar .el-input {
    max-width: 100%;
  }

  .record-heading {
    display: none;
  }

  .record-row {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr);
    gap: 10px 12px;
  }

  .record-row::after {
    left: 10px;
  }

  .record-row time {
    grid-column: 1 / -1;
  }
}

/* ── 第二步：版面重排 ───────────────────────────────────────────────
   指挥条 / 舞台三栏 / 管理员覆盖层。旧的 .jb-bar + 搜索浮层 + 三栏面板
   已随模板一起移除。 */

/* 刷新 / 记录都是对队列的操作,所以住在队列那一栏的表头右端。
   原先它们在一条横跨整页的指挥条上 —— 那条指挥条整个取消了,
   这一版的立意是**框外没有元素**,每个控件都待在它所操作的那块面板里。 */
.list-actions {
  display: flex;
  flex: none;
  gap: 6px;
  align-items: center;
  margin-left: auto;
}

.jb-notice {
  margin: 0;
  padding: 9px 16px;
  font-size: 13.5px;
  line-height: 1.5;
  border: 1px solid var(--line);
  border-top: 0;
  border-bottom: 0;
}

.jb-notice.tone-bad {
  color: var(--jb-danger-ink);
  background: color-mix(in srgb, var(--danger) 8%, transparent);
}

.jb-notice.tone-warn {
  color: var(--ink-strong);
  background: color-mix(in srgb, var(--warning, #c9860a) 10%, transparent);
}

.stage {
  display: grid;
  /* 中栏按歌词行宽封顶,富余宽度交给队列列 ——
     短句本来就撑不满,不封顶只会在歌词右边晾出一大段空白。(见 --jb-grid) */
  grid-template-columns: var(--jb-grid);
  gap: 26px;
  align-items: stretch;
  padding: 20px;
  /* 必须是确定高度：只写 min-height 的话网格行会被整列歌词 / 队列撑开，
     里面 flex:1 的滚动容器就永远不滚。
     值由 JS 实测写入；CSS 这条只是首帧与实测失败时的兜底。 */
  height: var(--jb-stage-h, clamp(470px, 72vh, 900px));
  margin-bottom: 20px;
  /* 四角都圆:上面那条指挥条取消后,舞台自己就是完整的一块面板了。
     (原来是上方切平、与指挥条拼成一块。) */
  border-radius: var(--jb-r-panel);
}

/* 没歌词：中栏让给「接下来」，右栏专放「我的」，两列摆开。
   标记打在 .music-workbench 上（历史原因：它曾经要同时喂给同级的指挥条，
   而自定义属性只往**后代**流）。指挥条已取消，但留在这里没有坏处，
   而且下次再有同级元素要读这套栏宽时就是现成的。
   用显式类而不是 :has()：内网办公机的 Chrome 版本不一定够新，
   版面这种地方不赌浏览器支持。 */
.music-workbench.is-split {
  --jb-grid: 340px minmax(0, 1fr) minmax(0, 1fr);
}

/* ⚠️ 点名三栏,不要写成 .stage > div：那条(类+元素,特异性 0,1,1)会压过
   .stage-ambient 自己的 position:absolute(0,1,0),氛围层就变成网格项、
   占掉第一格,整个三栏挤位。 */
.stage-now,
.stage-mid,
.stage-side {
  position: relative;
  min-width: 0;
  min-height: 0;
}

/* 中栏是一摞:提示条(偶尔) / 搜索条 / 歌词或搜索结果。 */
.stage-mid {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

/* 提示条在框内,所以要自己的圆角和边框 —— .jb-notice 的基础样式是给
   原来那条横跨整页的位置写的(左右描边、上下不描边)。 */
.stage-alert {
  flex: none;
  padding: 9px 14px;
  border: 1px solid var(--line);
  border-radius: var(--jb-r-ctl);
}

.stage-now {
  display: flex;
  flex-direction: column;
  justify-content: center;
  overflow: hidden;
}

/* 封面跟着左栏长,同时按列高封顶 —— 矮窗口下不许把歌名和进度挤出去 */
.stage-now :deep(.cover-lg) {
  /* 被封面点亮的底色上，实物感靠自己的边，不靠把影子加粗 */
  outline: 1px solid rgb(255 255 255 / 22%);
  outline-offset: -1px;
  width: auto;
  height: auto;
  max-width: 100%;
  max-height: 46%;
  aspect-ratio: 1;
}

.stage-album {
  margin: 2px 0 0;
  color: var(--ink-muted);
  font-size: 13.5px;
}

.stage-mid,
.stage-side {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.mid-pane {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 0;
}

.stage-idle-hint {
  margin: auto;
  color: var(--ink-muted);
  font-size: 15px;
}

/* ── 列表（接下来 / 我的）──────────────────────────────────────── */

.list-head {
  display: flex;
  flex: 0 0 auto;
  gap: 10px;
  align-items: center;
  min-height: 32px;
  margin-bottom: 6px;
}

/* 队列栏的表头对齐中栏的搜索条(46px 高 + 14px 间距),
   这样三栏的内容是从同一条线开始的。中栏里那个 .list-head(无歌词时的
   「接下来」)不适用 —— 它在搜索条**下面**,再撑高只会多出一截空档。 */
.stage-side > .list-head {
  min-height: 46px;
  margin-bottom: 14px;
}

.list-title {
  flex: 1 1 auto;
  color: var(--ink-strong);
  font-weight: 600;
  font-size: 13px;
}

/* 分段控件按内容宽，不撑满：撑满会把问号顶到紧贴药丸右缘。 */
.list-tabs {
  display: flex;
  flex: 0 1 auto;
  gap: 2px;
  min-width: 0;
  padding: 3px;
  background: var(--surface-inset, var(--jb-accent-soft));
  border-radius: var(--jb-r-pill);
}

.list-tabs button {
  flex: 0 1 auto;
  padding: 5px 14px;
  color: var(--ink-muted);
  font: inherit;
  /* 13.5 是 CLAUDE.md 定的正文下限。页签文字是要读的内容，不是装饰标签。 */
  font-size: 13.5px;
  white-space: nowrap;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: var(--jb-r-pill);
}

.list-tabs button[aria-pressed="true"] {
  color: var(--ink-strong);
  font-weight: 500;
  background: var(--surface-panel);
}

.list-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-x: hidden;
  overflow-y: auto;
  /* 细滚动条：系统默认那条又宽又方，在这套版面里很扎眼 */
  scrollbar-width: thin;
  scrollbar-color: var(--jb-scroll) transparent;
}

.list-body::-webkit-scrollbar {
  width: 10px;
}

.list-body::-webkit-scrollbar-track {
  background: transparent;
}

.list-body::-webkit-scrollbar-thumb {
  background: var(--jb-scroll);
  background-clip: content-box;
  border: 3px solid transparent;
  border-radius: 99px;
}

.list-foot {
  display: flex;
  flex: 0 0 auto;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  padding-top: 12px;
  margin-top: 10px;
}

/* 舞台里的空态不要卡片。门户 EmptyState 自带 surface-panel 白底 + 描边,
   落在被封面染色的舞台上就是一块白纸(2026-09-23 反馈)。这里只留两行字,
   颜色让底下的氛围色透上来。管理员覆盖层不在 .stage 里,不受影响。 */
.stage :deep(.portal-empty) {
  padding: 32px 16px;
  background: transparent;
  border: 0;
}

/* 「我的」/ 垫场列表保存中:不用 el-loading 的白遮罩,只把列表压淡一点。
   延迟 250ms 才开始淡 —— 删一首歌通常两百毫秒内就回来,快的那次什么都不该动;
   复原不带延迟(基础规则上没有 delay),回来了就立刻清楚。 */
.order-wrap {
  transition: opacity 0.18s ease;
}

.order-wrap.is-saving {
  opacity: 0.55;
  transition-delay: 0.25s;
}

/* ── 搜索结果：接管中栏，行式列表 ──────────────────────────────── */

.res-head {
  display: flex;
  flex: 0 0 auto;
  gap: 10px;
  align-items: baseline;
  min-height: 32px;
  margin-bottom: 4px;
}

.res-count {
  color: var(--ink-strong);
  font-weight: 600;
  font-size: 13px;
}

.res-close {
  margin-left: auto;
  flex: none;
}

.res-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-x: hidden;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: var(--jb-scroll) transparent;
}

/* 搜索骨架屏 —— 代替 el-loading。
   ⚠️ 别改回 v-loading：它的遮罩是 rgba(255,255,255,.9)，盖在这块暖色舞台上
   就是一张硬白纸，用户看到的是「先闪一下白再变好」(2026-09-21 现场反馈)。
   骨架按 .res-row 的真实网格画，所以真结果落地时不发生位移。 */
.res-skel {
  pointer-events: none;
}

.sk-text {
  display: flex;
  flex-direction: column;
  min-width: 0;
  gap: 7px;
}

.sk {
  display: block;
  background: linear-gradient(
      90deg,
      var(--jb-skel) 25%,
      var(--jb-skel-hi) 50%,
      var(--jb-skel) 75%
    )
    0 0 / 220% 100%;
  border-radius: var(--jb-r-pill);
  animation: jb-skel 1.5s ease-in-out infinite;
}

.sk-art {
  width: 44px;
  height: 44px;
  border-radius: var(--jb-r-ctl);
}

.sk-title {
  height: 13px;
}

.sk-sub {
  height: 11px;
}

.sk-dur {
  width: 34px;
  height: 11px;
}

.sk-add {
  width: 26px;
  height: 26px;
  margin-inline: 3px;
}

@keyframes jb-skel {
  to {
    background-position: -220% 0;
  }
}

@media (prefers-reduced-motion: reduce) {
  .sk {
    animation: none;
  }
}

/* 重新搜索时旧结果不清空、只压暗：清空会让列表高度塌掉再弹回来。 */
.res-body.is-stale {
  opacity: 0.45;
  pointer-events: none;
  transition: opacity 0.18s ease;
}

.res-row {
  display: grid;
  grid-template-columns: 44px minmax(0, 1fr) auto 32px;
  gap: 12px;
  align-items: center;
  padding: 8px;
  border-radius: var(--jb-r-ctl);
}

.res-row + .res-row {
  box-shadow: inset 0 1px 0 var(--line);
}

.res-row.is-off {
  opacity: 0.55;
}

.res-row .song-info strong {
  font-size: 15px;
}

.res-state,
.res-dur {
  flex: none;
  color: var(--ink-muted);
  font-size: 13px;
  white-space: nowrap;
}

/* 加号常驻，不再悬停才出现：静止态下页面必须看起来是可操作的。 */
.res-add {
  flex: none;
}

.res-foot {
  display: flex;
  flex: 0 0 auto;
  gap: 12px;
  align-items: center;
  justify-content: center;
  padding-top: 10px;
}

/* ── 管理员覆盖层 ──────────────────────────────────────────────── */

.admin-sheet {
  position: fixed;
  inset: 0;
  z-index: 2000;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgb(10 14 20 / 42%);
}

.admin-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
  width: min(1040px, 100%);
  max-height: min(84vh, 760px);
  padding: 20px;
  background: var(--surface-panel);
  border-radius: var(--jb-card);
}

.admin-head {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}

.admin-panel {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
  overflow-y: auto;
}

@media (width <= 1100px) {
  /* ⚠️ 必须同时点名 .is-split：它是 (0,2,0),只写 .music-workbench (0,1,0) 压不过。 */
  .music-workbench,
  .music-workbench.is-split {
    --jb-grid: 250px minmax(0, 1fr);
  }

  .stage {
    height: auto;
  }

  .stage-now {
    overflow: visible;
  }

  .stage-side {
    grid-column: 1 / -1;
    padding-top: 22px;
  }

  .list-body,
  .res-body {
    max-height: 320px;
  }
}

@media (width <= 760px) {
  .music-workbench,
  .music-workbench.is-split {
    --jb-grid: 1fr;
  }

  .stage {
    padding: 16px;
    height: auto;
  }

  .stage-mid {
    grid-column: 1 / -1;
  }
}
</style>
