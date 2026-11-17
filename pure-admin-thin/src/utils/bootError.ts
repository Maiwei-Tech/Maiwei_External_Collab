/**
 * 启动失败兜底屏 —— 让「永久转圈」变成一句人话 + 一个重试按钮。
 *
 * index.html 里 `#app` 内联了一个 loading 转圈,只有 Vue 成功 mount 才会被换掉。
 * 而 main.ts 的启动链是 `getPlatformConfig(app).then(... app.mount())`,
 * 只要这条链上任何一步失败(最常见的是发版重启那几十秒里 platform-config.json
 * 请求打空),mount 就永远不会执行 —— 转圈会一直转下去,不报错也不刷新。
 *
 * 这里不做重试逻辑、不做倒计时,就是把转圈换成「说清楚 + 可以点」。
 *
 * 注意样式全部写成带兜底值的 inline style(`var(--x, #hex)`):
 * 这个屏出现的时候,恰恰有可能连主样式表都没加载成功,不能假设 tokens 一定在。
 */

/** 技术细节要塞进 HTML,先转义 —— 报错原文里带尖括号并不罕见。 */
export function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/** 重试按钮的 id —— 渲染完要按它把点击事件挂上去。 */
export const BOOT_ERROR_RETRY_ID = "boot-error-retry";

/** 拼兜底屏的 HTML。纯函数,方便单测。 */
export function buildBootErrorHtml(detail: string): string {
  return `
    <div style="
      max-width: 420px;
      padding: 24px;
      text-align: center;
      font-family: var(--font-sans, system-ui, -apple-system, 'Segoe UI', sans-serif);
      color: var(--ink-body, #3f3f46);
    ">
      <div style="
        font-size: 17px;
        font-weight: 600;
        color: var(--ink-strong, #18181b);
        margin-bottom: 10px;
      ">页面没能启动</div>
      <div style="font-size: 14px; line-height: 1.6;">
        加载配置失败,通常是后端正在发版重启,等几秒重试即可。
      </div>
      <button id="${BOOT_ERROR_RETRY_ID}" type="button" style="
        margin-top: 20px;
        height: 36px;
        padding: 0 20px;
        font-size: 14px;
        font-family: inherit;
        color: #fff;
        background: var(--brand-600, #024eba);
        border: none;
        border-radius: 8px;
        cursor: pointer;
      ">重新加载</button>
      ${
        detail
          ? `<div style="
              margin-top: 16px;
              font-size: 12px;
              font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
              color: var(--ink-muted, #71717a);
              word-break: break-all;
            ">${escapeHtml(detail)}</div>`
          : ""
      }
    </div>
  `;
}

/** 把报错对象压成一行可展示的文字。 */
export function describeBootError(error: unknown): string {
  if (typeof error === "string") return error;
  if (error instanceof Error) return error.message;
  try {
    return String(error);
  } catch {
    return "";
  }
}

/** 渲染兜底屏并挂上重试。container 拿不到就直接放弃(总比再抛一个错好)。 */
export function renderBootError(
  error: unknown,
  container: HTMLElement | null = document.querySelector("#app"),
  onRetry: () => void = () => location.reload()
) {
  if (!container) return;
  container.innerHTML = buildBootErrorHtml(describeBootError(error));
  container
    .querySelector(`#${BOOT_ERROR_RETRY_ID}`)
    ?.addEventListener("click", onRetry);
}
