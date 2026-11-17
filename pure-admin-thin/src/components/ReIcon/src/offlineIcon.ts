// 这里存放本地图标，在 src/layout/index.vue 文件中加载，避免在首启动加载
import { getSvgInfo } from "@pureadmin/utils";
import { addIcon } from "@iconify/vue/dist/offline";
// 图标选择器(IconField)可选图标:同样走 offline addIcon 注册,随本文件在 layout 启动时一并加载
import "./pickerIcons";
// 原本走在线 API 的门户页面 ph/ri 图标,离线注册(改用 IconifyIconOffline)
import { PH_ICON_NAMES } from "./phIcons";

// https://icon-sets.iconify.design/ep/?keyword=ep
import EpHomeFilled from "~icons/ep/home-filled?raw";
import EpDataAnalysis from "~icons/ep/data-analysis?raw";
import EpClose from "~icons/ep/close?raw";
import EpPlus from "~icons/ep/plus?raw";
import EpArrowRight from "~icons/ep/arrow-right?raw";

// https://icon-sets.iconify.design/ri/?keyword=ri
import RiSearchLine from "~icons/ri/search-line?raw";
import RiInformationLine from "~icons/ri/information-line?raw";
import RiFeedbackLine from "~icons/ri/feedback-line?raw";

const icons = [
  // Element Plus Icon: https://github.com/element-plus/element-plus-icons
  ["ep/home-filled", EpHomeFilled],
  ["ep/data-analysis", EpDataAnalysis],
  ["ep/close", EpClose],
  ["ep/plus", EpPlus],
  ["ep/arrow-right", EpArrowRight],
  // Remix Icon: https://github.com/Remix-Design/RemixIcon
  ["ri/search-line", RiSearchLine],
  ["ri/information-line", RiInformationLine],
  ["ri/feedback-line", RiFeedbackLine]
];

// 本地菜单图标，后端在路由的 icon 中返回对应的图标字符串并且前端在此处使用 addIcon 添加即可渲染菜单图标
icons.forEach(([name, icon]) => {
  addIcon(name as string, getSvgInfo(icon as string));
});

// 本文件注册过的图标名(斜杠形式),供 EntityIcon 判断某 token 能否离线渲染
// 并上 phIcons 注册的那批:两边都是 addIcon 过的,凭什么只认一半 ——
// 漏掉的后果是 EntityIcon 把它们当未注册、回退首字母(见 phIcons.ts 的 PH_ICON_NAMES 注释)。
export const OFFLINE_ICON_NAMES = [
  ...icons.map(i => i[0] as string),
  ...PH_ICON_NAMES
];
