import type { iconType } from "./types";
import { h, defineComponent, type Component } from "vue";
import { FontIcon, IconifyIconOffline } from "../index";
import {
  parseIcon,
  normalizeIconToken
} from "@/components/IconField/iconValue";

/**
 * 支持 `iconfont`、自定义 `svg` 以及 `iconify` 中所有的图标
 * @see 点击查看文档图标篇 {@link https://pure-admin.cn/pages/icon/}
 * @param icon 必传 图标
 * @param attrs 可选 iconType 属性
 * @returns Component
 */
export function useRenderIcon(icon: any, attrs?: iconType): Component {
  // emoji 自定义图标(`emoji:📊`):菜单 / 面包屑等用本 hook 渲染图标处直接出 emoji 字形。
  // 仅拦截 `emoji:` 前缀(本就渲染不出来的串),不影响任何既有 token / iconfont / svg 图标。
  if (typeof icon === "string" && icon.startsWith("emoji:")) {
    const ch = icon.slice(6);
    return defineComponent({
      name: "EmojiIcon",
      render() {
        return h(
          "span",
          {
            class: "emoji-icon",
            style: { fontStyle: "normal", lineHeight: 1 },
            ...attrs
          },
          ch
        );
      }
    });
  }
  // iconfont
  const ifReg = /^IF-/;
  // typeof icon === "function" 属于SVG
  if (ifReg.test(icon)) {
    // iconfont
    const name = icon.split(ifReg)[1];
    const iconName = name.slice(
      0,
      name.indexOf(" ") == -1 ? name.length : name.indexOf(" ")
    );
    const iconType = name.slice(name.indexOf(" ") + 1, name.length);
    return defineComponent({
      name: "FontIcon",
      render() {
        return h(FontIcon, {
          icon: iconName,
          iconType,
          ...attrs
        });
      }
    });
  } else if (typeof icon === "function" || typeof icon?.render === "function") {
    // svg
    return attrs ? h(icon, { ...attrs }) : icon;
  } else if (typeof icon === "object") {
    return defineComponent({
      name: "OfflineIcon",
      render() {
        return h(IconifyIconOffline, {
          icon: icon,
          ...attrs
        });
      }
    });
  } else {
    // 原本按「有没有 `:`」判断在线/离线,但内网连不到 iconify 在线 API:后端把菜单图标下发成
    // `ep:key`,于是侧栏/面包屑/标签页的 ep 图标长期是空白(开发机有外网才看得见,所以一直没被发现)。
    // 离线 storage 是**字面量 key**(addIcon("ep/key") 只认 "ep/key",见 @iconify/vue offline 版),
    // 所以统一把 token 归一成斜杠再走离线渲染 —— 图标需在 offlineIcon.ts / phIcons.ts /
    // pickerIcons.ts 用 addIcon 注册过,没注册的照旧回退成空,由 scripts/check-icons.mjs 兜底体检。
    // <IconField> 存出来的值可能带配色后缀(`ri/group-line?c=blue`)。离线仓库是**字面量 key**,
    // 注册的是 `ri/group-line`,拿整串去查必然落空 —— 2026-09 实测:管理员给「员工」配了
    // 带配色的图标,菜单权限页里有(EntityIcon 会 parseIcon),侧栏却是空白。
    // 这里只取图标本身:侧栏图标的颜色跟随菜单选中态,塞死一个颜色反而会破坏选中高亮。
    // parseIcon 对图片/emoji 返回空 token,此时回退原值,行为与改动前一致。
    const name = parseIcon(icon).token || normalizeIconToken(icon);
    return defineComponent({
      name: "Icon",
      render() {
        if (!name) return;
        return h(IconifyIconOffline, {
          icon: name,
          ...attrs
        });
      }
    });
  }
}
