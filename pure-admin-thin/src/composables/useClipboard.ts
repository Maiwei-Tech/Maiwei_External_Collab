/**
 * useClipboard — 统一文本复制 composable。
 *
 * 为什么需要这个:
 *   navigator.clipboard.writeText() 只在 secure context(HTTPS / localhost / 127.0.0.1)
 *   允许调用,**内网 HTTP**(如 http://192.168.x.x:8848)被浏览器静默拒绝。
 *   本项目内网部署没 HTTPS,直接用 navigator.clipboard 100% 失败。
 *
 * 解决方案:
 *   委托给 @pureadmin/utils 的 copyTextToClipboard — 它内部做了
 *   navigator.clipboard → document.execCommand('copy') 的自动 fallback,
 *   返回 boolean(同步),内网 HTTP 上也能复制。
 *
 *   directives/copy/index.ts (v-copy 指令) 就是这么用的,模式已经被验证。
 *
 * 顺便附加 toast 防重叠:
 *   用户连点 COPY EN + COPY CN,Element Plus 默认会叠两个 toast。
 *   这里对**同样**文案做 1.5 秒内去重(不同 successMsg 仍正常显示)。
 */
import { copyTextToClipboard } from "@pureadmin/utils";
import { ElMessage } from "element-plus";

// 模块级状态 — 跨组件实例共享防抖窗口
let lastToastAt = 0;
let lastToastKey = "";
const TOAST_DEDUPE_MS = 1500;

function toast(message: string, type: "success" | "error") {
  const key = type + ":" + message;
  const now = Date.now();
  if (key === lastToastKey && now - lastToastAt < TOAST_DEDUPE_MS) return;
  lastToastKey = key;
  lastToastAt = now;
  ElMessage[type](message);
}

/**
 * 用法:
 *   const { copy } = useClipboard();
 *   copy(text, "已复制英文 prompt");
 *
 * 返回 true=成功 / false=失败。函数本身是**同步**的,不要 await。
 */
export function useClipboard() {
  function copy(
    text: string,
    successMsg = "已复制",
    errorMsg = "复制失败,请手动选中"
  ): boolean {
    if (!text) return false;
    const ok = copyTextToClipboard(text);
    if (ok) {
      toast(successMsg, "success");
    } else {
      toast(errorMsg, "error");
    }
    return ok;
  }
  return { copy };
}
