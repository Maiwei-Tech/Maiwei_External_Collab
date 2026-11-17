import { shallowRef, type Ref } from "vue";

const CHANNEL_NAME = "mw-drawdev-presence-v1";
const STORAGE_KEY = "mw:drawdev:presence";
const HEARTBEAT_MS = 4_000;
const PRESENCE_TTL_MS = 12_000;

/** legacy =「套图直出」,vnext =「套图直出 测试版」 */
export type DrawDevPresenceEngine = "legacy" | "vnext";

type PresenceMessage = {
  tabId: string;
  active: boolean;
  at: number;
  /** 正在看哪条流程。发版前打开的旧页面不带这个字段 —— 那时只有正式版,按 legacy 算。 */
  engines?: DrawDevPresenceEngine[];
};

const tabId =
  typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
const peerHeartbeats = new Map<
  string,
  { at: number; engines: DrawDevPresenceEngine[] }
>();
/**
 * 这个浏览器里(本标签 + 其它标签)有人正盯着的流程。铃铛只压这些流程的出图通知 ——
 * 两个套图直出 tab 各列各的任务,压错了会把另一个 tab 的完成通知吞掉。
 */
const drawDevFocusedEngines = shallowRef<ReadonlySet<DrawDevPresenceEngine>>(
  new Set()
);

let channel: BroadcastChannel | null = null;
let observerStarted = false;
const registrations = new Map<DrawDevPresenceEngine, number>();
let localFocused = false;

function parseMessage(value: unknown): PresenceMessage | null {
  if (!value || typeof value !== "object") return null;
  const msg = value as Partial<PresenceMessage>;
  if (
    !msg.tabId ||
    typeof msg.at !== "number" ||
    typeof msg.active !== "boolean"
  ) {
    return null;
  }
  return msg as PresenceMessage;
}

function messageEngines(message: PresenceMessage): DrawDevPresenceEngine[] {
  if (!Array.isArray(message.engines)) return ["legacy"];
  return message.engines.filter(
    (engine): engine is DrawDevPresenceEngine =>
      engine === "legacy" || engine === "vnext"
  );
}

function localEngines(): DrawDevPresenceEngine[] {
  return [...registrations.keys()];
}

function receive(value: unknown) {
  const message = parseMessage(value);
  if (!message || message.tabId === tabId) return;
  if (message.active) {
    peerHeartbeats.set(message.tabId, {
      at: message.at,
      engines: messageEngines(message)
    });
  } else {
    peerHeartbeats.delete(message.tabId);
  }
  recompute();
}

function recompute(now = Date.now()) {
  const engines = new Set<DrawDevPresenceEngine>(
    localFocused ? localEngines() : []
  );
  for (const [peerId, peer] of peerHeartbeats) {
    if (now - peer.at > PRESENCE_TTL_MS) peerHeartbeats.delete(peerId);
    else peer.engines.forEach(engine => engines.add(engine));
  }
  // 成员没变就不换引用,免得每次心跳都触发铃铛的 watch。
  const current = drawDevFocusedEngines.value;
  if (
    engines.size !== current.size ||
    [...engines].some(engine => !current.has(engine))
  ) {
    drawDevFocusedEngines.value = engines;
  }
}

function post(active: boolean) {
  const message: PresenceMessage = {
    tabId,
    active,
    at: Date.now(),
    engines: localEngines()
  };
  channel?.postMessage(message);
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(message));
  } catch {
    /* BroadcastChannel remains the primary path. */
  }
}

function refreshLocalPresence() {
  localFocused = Boolean(
    registrations.size > 0 &&
      typeof document !== "undefined" &&
      document.visibilityState === "visible" &&
      document.hasFocus()
  );
  post(localFocused);
  recompute();
}

function onStorage(event: StorageEvent) {
  if (event.key !== STORAGE_KEY || !event.newValue) return;
  try {
    receive(JSON.parse(event.newValue));
  } catch {
    /* Ignore malformed cross-tab state. */
  }
}

export function ensureDrawDevPresenceObserver(): Ref<
  ReadonlySet<DrawDevPresenceEngine>
> {
  if (observerStarted || typeof window === "undefined") {
    return drawDevFocusedEngines;
  }
  observerStarted = true;
  if (typeof BroadcastChannel !== "undefined") {
    channel = new BroadcastChannel(CHANNEL_NAME);
    channel.addEventListener("message", event => receive(event.data));
  }
  window.addEventListener("storage", onStorage);
  // 心跳跟页面同寿命,不需要清,所以不留句柄。
  setInterval(() => {
    if (registrations.size > 0) refreshLocalPresence();
    else recompute();
  }, HEARTBEAT_MS);
  return drawDevFocusedEngines;
}

export function registerFocusedDrawDevPage(
  engine: DrawDevPresenceEngine = "legacy"
): () => void {
  ensureDrawDevPresenceObserver();
  registrations.set(engine, (registrations.get(engine) || 0) + 1);
  const update = () => refreshLocalPresence();
  window.addEventListener("focus", update);
  window.addEventListener("blur", update);
  document.addEventListener("visibilitychange", update);
  refreshLocalPresence();

  return () => {
    const left = (registrations.get(engine) || 0) - 1;
    if (left > 0) registrations.set(engine, left);
    else registrations.delete(engine);
    window.removeEventListener("focus", update);
    window.removeEventListener("blur", update);
    document.removeEventListener("visibilitychange", update);
    refreshLocalPresence();
  };
}

export function isCurrentDrawDevPageFocused(): boolean {
  return localFocused;
}

export { drawDevFocusedEngines };
