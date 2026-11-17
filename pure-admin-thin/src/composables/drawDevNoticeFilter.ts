/**
 * 顶栏铃铛里「出图完成」通知的压制规则(纯函数,供 useNotices 用,可脱离 DOM 单测)。
 *
 * 有人正看着套图直出页时,页面自己会弹完成提示并把通知标已读,铃铛就不再重复提醒。
 * 但「套图直出」和「套图直出 测试版」两个 tab 只各列自己那条流程的任务,所以**只能压掉
 * 正在看的那条流程**的通知,另一条照常进铃铛 —— 否则停在测试版时,正式版任务完成了
 * 既没有页面提示、也没有铃铛,切回正式版还会被页面自动标已读,这条通知就永远看不到了。
 */
export type DrawDevNoticeEngine = "legacy" | "vnext";

/** 没带 engine 的通知(老后端)一律算正式版 */
export function drawDevNoticeEngine(notice: {
  engine?: string | null;
}): DrawDevNoticeEngine {
  return notice.engine === "vnext" ? "vnext" : "legacy";
}

export function visibleDrawDevNotices<T extends { engine?: string | null }>(
  notices: T[],
  unread: { total: number; vnext: number },
  focusedEngines: ReadonlySet<string>
): { items: T[]; unread: number } {
  const vnextUnread = Math.max(0, Number(unread.vnext) || 0);
  const legacyUnread = Math.max(0, (Number(unread.total) || 0) - vnextUnread);
  return {
    items: notices.filter(
      notice => !focusedEngines.has(drawDevNoticeEngine(notice))
    ),
    unread:
      (focusedEngines.has("legacy") ? 0 : legacyUnread) +
      (focusedEngines.has("vnext") ? 0 : vnextUnread)
  };
}
