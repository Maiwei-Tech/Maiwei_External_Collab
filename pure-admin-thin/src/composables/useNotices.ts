/**
 * Global notice center for the top-bar bell and message popup.
 * One summary request refreshes todo alerts, station messages, unread count,
 * and the next popup message. Shipping approval notifications are appended
 * when the user has access to that module.
 */
import { computed, ref, watch } from "vue";
import type { TodoNotification } from "@/api/todo";
import {
  getNoticeSummary,
  markMessageRead,
  type AiGenerationNotification,
  type MyMessage
} from "@/api/message";
import type { ShippingApprovalNotification } from "@/api/shipping";
import type { ListItem } from "@/layout/components/lay-notice/data";
import { getToken } from "@/utils/auth";
import { ensureDrawDevPresenceObserver } from "@/composables/useDrawDevPresence";
import { visibleDrawDevNotices } from "@/composables/drawDevNoticeFilter";

const todoItems = ref<ListItem[]>([]);
const messageItems = ref<ListItem[]>([]);
const aiGenerationItems = ref<ListItem[]>([]);
const messageUnread = ref(0);
const aiGenerationUnread = ref(0);
const popupMessage = ref<MyMessage | null>(null);
let messageRaw: MyMessage[] = [];
let aiGenerationRaw: AiGenerationNotification[] = [];
let aiGenerationUnreadRaw = { total: 0, vnext: 0 };
const lastError = ref<string>("");
let timer: ReturnType<typeof setInterval> | null = null;
let started = false;
// 有人正看着哪个套图直出 tab,就只压那条流程的出图通知(规则见 drawDevNoticeFilter)。
const drawDevFocusedEngines = ensureDrawDevPresenceObserver();
watch(drawDevFocusedEngines, (engines, previous) => {
  applyAiGenerationNotices();
  // 有流程不再被盯着时重拉一次:那段时间页面可能已经把其中一些标了已读。
  if (started && [...(previous || [])].some(engine => !engines.has(engine))) {
    void refresh();
  }
});

function applyAiGenerationNotices() {
  const visible = visibleDrawDevNotices(
    aiGenerationRaw,
    aiGenerationUnreadRaw,
    drawDevFocusedEngines.value
  );
  aiGenerationItems.value = visible.items.map(aiGenerationToItem);
  aiGenerationUnread.value = visible.unread;
}

function fmtDateTime(iso: string) {
  const d = new Date(iso);
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false
  }).format(d);
}

function describe(n: TodoNotification): string {
  if (n.is_overdue) {
    const m = -n.minutes_until_due;
    if (m < 60) return `已逾期 ${m} 分钟`;
    if (m < 60 * 24) return `已逾期 ${Math.round(m / 60)} 小时`;
    return `已逾期 ${Math.round(m / (60 * 24))} 天`;
  }
  if (n.minutes_until_due < 60) return `${n.minutes_until_due} 分钟内到期`;
  return `${Math.round(n.minutes_until_due / 60)} 小时内到期`;
}

function currentPath() {
  return location.hash.startsWith("#/")
    ? location.hash.slice(1)
    : location.pathname;
}

function shouldSkip(): boolean {
  if (!getToken()) return true;
  if (currentPath().startsWith("/exam/")) return true;
  return (
    typeof document !== "undefined" && document.visibilityState === "hidden"
  );
}

function todoToItem(n: TodoNotification): ListItem {
  return {
    avatar: "",
    title: n.title,
    datetime: fmtDateTime(n.due_at),
    type: "1",
    description: describe(n),
    status: n.is_overdue ? "danger" : "warning",
    extra:
      n.priority === "high" ? "高优先" : n.priority === "low" ? "低优先" : ""
  };
}

function shippingToItem(n: ShippingApprovalNotification): ListItem {
  return {
    avatar: "",
    title: n.code ? `发货审批 ${n.code}` : n.title,
    datetime: n.createdAt ? fmtDateTime(n.createdAt) : "",
    type: "shipping-approval",
    description: [n.currentNode, n.description].filter(Boolean).join(" · "),
    status: "warning",
    extra: "待审批",
    payload: n
  };
}

function aiGenerationToItem(n: AiGenerationNotification): ListItem {
  const succeeded = n.status === "succeeded";
  const partial = succeeded && n.outcome === "partial";
  return {
    avatar: "",
    title:
      (n.title || "套图直出任务") + (n.engine === "vnext" ? " · 测试版" : ""),
    datetime: n.finished_at ? fmtDateTime(n.finished_at) : "",
    type: "ai-generation",
    description: succeeded
      ? partial
        ? `部分成功，已保留 ${n.images_ok}/${n.images_total} 张`
        : `生成完成，共 ${n.images_ok}/${n.images_total} 张`
      : n.error_message || "生成失败，请重新发起",
    status: succeeded ? (partial ? "warning" : "success") : "danger",
    extra: succeeded ? (partial ? "部分成功" : "已完成") : "失败",
    payload: n
  };
}

function applyMessages(list: MyMessage[], unread: number) {
  messageRaw = list;
  messageUnread.value = unread;
  messageItems.value = list.map<ListItem>(m => ({
    avatar: "",
    title: m.title,
    datetime: m.created_at ? fmtDateTime(m.created_at) : "",
    type: "2",
    description:
      (m.content || "").split(/\r?\n/).find(Boolean)?.slice(0, 60) || "",
    status: m.is_read ? "info" : "danger",
    extra: m.is_read ? "已读" : "未读",
    payload: m
  }));
}

async function refresh() {
  if (shouldSkip()) return;
  const nextItems: ListItem[] = [];
  try {
    const res: any = await getNoticeSummary();
    const data = res.data ?? res;
    nextItems.push(
      ...((data.todos || []) as TodoNotification[]).map(todoToItem)
    );
    nextItems.push(
      ...(
        (data.shipping_notifications || []) as ShippingApprovalNotification[]
      ).map(shippingToItem)
    );
    applyMessages(
      (data.messages || []) as MyMessage[],
      Number(data.message_unread || 0)
    );
    aiGenerationRaw = (data.ai_generation_notifications ||
      []) as AiGenerationNotification[];
    aiGenerationUnreadRaw = {
      total: Number(data.ai_generation_unread || 0),
      vnext: Number(data.ai_generation_unread_vnext || 0)
    };
    applyAiGenerationNotices();
    popupMessage.value = (data.popup_message || null) as MyMessage | null;
    lastError.value = "";
  } catch (e: any) {
    lastError.value = e?.message || String(e);
  }

  todoItems.value = nextItems;
}

async function refreshMessages() {
  await refresh();
}

async function markAllMessagesRead() {
  const ids = messageRaw.filter(m => !m.is_read).map(m => m.id);
  for (const id of ids) {
    try {
      await markMessageRead(id);
    } catch {
      /* ignore single-message failures */
    }
  }
  await refresh();
}

function refreshWhenVisible() {
  if (document.visibilityState === "visible") refresh();
}

function ensurePolling() {
  if (started) return;
  started = true;
  refresh();
  timer = setInterval(refresh, 60_000);
  if (typeof document !== "undefined") {
    document.addEventListener("visibilitychange", refreshWhenVisible);
  }
}

export function useNotices() {
  ensurePolling();
  const totalUnread = computed(
    () =>
      todoItems.value.length + messageUnread.value + aiGenerationUnread.value
  );
  return {
    todoItems,
    messageItems,
    aiGenerationItems,
    messageUnread,
    aiGenerationUnread,
    popupMessage,
    totalUnread,
    refresh,
    refreshMessages,
    markAllMessagesRead,
    lastError
  };
}

export function disposeNotices() {
  if (timer) clearInterval(timer);
  timer = null;
  if (typeof document !== "undefined") {
    document.removeEventListener("visibilitychange", refreshWhenVisible);
  }
  started = false;
}
