/**
 * 门户原生页面里原本用 <IconifyIconOnline>(在线 iconify API)的 Phosphor(ph)/ Remix(ri)图标,
 * 在此离线注册,改用 <IconifyIconOffline icon="ph/xxx">,不再依赖外网。
 *
 * 范围:全仓库扫描 src/views/** 实际用到的在线图标(2026-06)。新增/删用图标时同步增减这里。
 * 名字全集来源于 @iconify/json(已校验存在);token 写斜杠形式。
 */
import { getSvgInfo } from "@pureadmin/utils";
import { addIcon } from "@iconify/vue/dist/offline";

// Phosphor
import PhArrowLeft from "~icons/ph/arrow-left?raw";
import PhCalculator from "~icons/ph/calculator?raw";
import PhCaretUp from "~icons/ph/caret-up?raw";
import PhFlowArrow from "~icons/ph/flow-arrow?raw";
import PhPencilSimpleLine from "~icons/ph/pencil-simple-line?raw";
import PhSparkle from "~icons/ph/sparkle?raw";
import RiBarChartLine from "~icons/ri/bar-chart-line?raw";
import RiExternalLinkLine from "~icons/ri/external-link-line?raw";
import RiLockLine from "~icons/ri/lock-line?raw";
import RiOrganizationChart from "~icons/ri/organization-chart?raw";
import RiUserStarLine from "~icons/ri/user-star-line?raw";
import PhArrowSquareOut from "~icons/ph/arrow-square-out?raw";
import PhArrowSquareOutBold from "~icons/ph/arrow-square-out-bold?raw";
import PhArrowRight from "~icons/ph/arrow-right?raw";
import PhArrowUp from "~icons/ph/arrow-up?raw";
import PhArrowDown from "~icons/ph/arrow-down?raw";
import PhArrowLeftBold from "~icons/ph/arrow-left-bold?raw";
import PhArrowCounterClockwise from "~icons/ph/arrow-counter-clockwise?raw";
import PhArrowClockwise from "~icons/ph/arrow-clockwise?raw";
import PhBrowser from "~icons/ph/browser?raw";
import PhMagnifyingGlass from "~icons/ph/magnifying-glass?raw";
import PhMagnifyingGlassMinus from "~icons/ph/magnifying-glass-minus?raw";
import PhCircle from "~icons/ph/circle?raw";
import PhCheck from "~icons/ph/check?raw";
import PhCheckSquare from "~icons/ph/check-square?raw";
import PhCheckCircle from "~icons/ph/check-circle?raw";
import PhX from "~icons/ph/x?raw";
import PhTray from "~icons/ph/tray?raw";
import PhWarning from "~icons/ph/warning?raw";
import PhMinus from "~icons/ph/minus?raw";
import PhCopy from "~icons/ph/copy?raw";
import PhUploadSimple from "~icons/ph/upload-simple?raw";
import PhDownloadSimple from "~icons/ph/download-simple?raw";
import PhHourglassMedium from "~icons/ph/hourglass-medium?raw";
import PhFileSearch from "~icons/ph/file-search?raw";
import PhSealCheck from "~icons/ph/seal-check?raw";
import PhCaretDown from "~icons/ph/caret-down?raw";
import PhCaretRight from "~icons/ph/caret-right?raw";
import PhChartLineUp from "~icons/ph/chart-line-up?raw";
import PhChartLineDown from "~icons/ph/chart-line-down?raw";
import PhEnvelopeSimple from "~icons/ph/envelope-simple?raw";
import PhUserCircleMinus from "~icons/ph/user-circle-minus?raw";
import PhEyeSlash from "~icons/ph/eye-slash?raw";
import PhEye from "~icons/ph/eye?raw";
import PhLink from "~icons/ph/link?raw";
import PhDiceFive from "~icons/ph/dice-five?raw";
import PhImageSquareDuotone from "~icons/ph/image-square-duotone?raw";
import PhInfo from "~icons/ph/info?raw";
// 文档中心 — 文档类型徽章 + 操作图标
import PhFileDoc from "~icons/ph/file-doc?raw";
import PhTable from "~icons/ph/table?raw";
import PhSlidersHorizontal from "~icons/ph/sliders-horizontal?raw";
import PhGridNine from "~icons/ph/grid-nine?raw";
import PhBookOpen from "~icons/ph/book-open?raw";
import PhFile from "~icons/ph/file?raw";
import PhTreeStructure from "~icons/ph/tree-structure?raw";
import PhPresentation from "~icons/ph/presentation?raw";
// 数字孪生看板(/warehouse-admin/digital-twin)的四个工位与菜单图标
import PhCube from "~icons/ph/cube?raw";
import PhTruck from "~icons/ph/truck?raw";
import PhPackage from "~icons/ph/package?raw";
import PhShippingContainer from "~icons/ph/shipping-container?raw";
import PhStack from "~icons/ph/stack?raw";
import PhFolderOpen from "~icons/ph/folder-open?raw";
import PhPlus from "~icons/ph/plus?raw";
import PhPencilSimple from "~icons/ph/pencil-simple?raw";
import PhTrash from "~icons/ph/trash?raw";
import PhGear from "~icons/ph/gear?raw";
import PhCornersIn from "~icons/ph/corners-in?raw";
import PhCornersOut from "~icons/ph/corners-out?raw";
// Remix(批量导入按钮)
import RiUpload2Line from "~icons/ri/upload-2-line?raw";
import RiDownload2Line from "~icons/ri/download-2-line?raw";
import RiFileUploadLine from "~icons/ri/file-upload-line?raw";
import RiCheckLine from "~icons/ri/check-line?raw";
import RiTruckLine from "~icons/ri/truck-line?raw";

const icons: [string, string][] = [
  ["ph/arrow-square-out", PhArrowSquareOut],
  ["ph/arrow-square-out-bold", PhArrowSquareOutBold],
  ["ph/arrow-right", PhArrowRight],
  ["ph/arrow-up", PhArrowUp],
  ["ph/arrow-down", PhArrowDown],
  ["ph/arrow-left-bold", PhArrowLeftBold],
  ["ph/arrow-counter-clockwise", PhArrowCounterClockwise],
  ["ph/arrow-clockwise", PhArrowClockwise],
  ["ph/browser", PhBrowser],
  ["ph/magnifying-glass", PhMagnifyingGlass],
  ["ph/magnifying-glass-minus", PhMagnifyingGlassMinus],
  ["ph/circle", PhCircle],
  ["ph/check", PhCheck],
  ["ph/check-square", PhCheckSquare],
  ["ph/check-circle", PhCheckCircle],
  ["ph/x", PhX],
  ["ph/tray", PhTray],
  ["ph/minus", PhMinus],
  ["ph/copy", PhCopy],
  ["ph/upload-simple", PhUploadSimple],
  ["ph/download-simple", PhDownloadSimple],
  ["ph/hourglass-medium", PhHourglassMedium],
  ["ph/file-search", PhFileSearch],
  ["ph/seal-check", PhSealCheck],
  ["ph/caret-down", PhCaretDown],
  ["ph/caret-right", PhCaretRight],
  ["ph/chart-line-up", PhChartLineUp],
  ["ph/chart-line-down", PhChartLineDown],
  ["ph/envelope-simple", PhEnvelopeSimple],
  ["ph/user-circle-minus", PhUserCircleMinus],
  ["ph/eye-slash", PhEyeSlash],
  ["ph/eye", PhEye],
  ["ph/link", PhLink],
  ["ph/dice-five", PhDiceFive],
  ["ph/image-square-duotone", PhImageSquareDuotone],
  ["ph/info", PhInfo],
  ["ph/file-doc", PhFileDoc],
  ["ph/table", PhTable],
  ["ph/sliders-horizontal", PhSlidersHorizontal],
  ["ph/grid-nine", PhGridNine],
  ["ph/book-open", PhBookOpen],
  ["ph/file", PhFile],
  ["ph/tree-structure", PhTreeStructure],
  ["ph/presentation", PhPresentation],
  ["ph/cube", PhCube],
  ["ph/truck", PhTruck],
  ["ph/package", PhPackage],
  ["ph/shipping-container", PhShippingContainer],
  ["ph/stack", PhStack],
  ["ph/folder-open", PhFolderOpen],
  ["ph/plus", PhPlus],
  ["ph/pencil-simple", PhPencilSimple],
  ["ph/trash", PhTrash],
  ["ph/gear", PhGear],
  ["ph/corners-in", PhCornersIn],
  ["ph/corners-out", PhCornersOut],
  ["ri/upload-2-line", RiUpload2Line],
  ["ri/download-2-line", RiDownload2Line],
  ["ri/file-upload-line", RiFileUploadLine],
  ["ri/check-line", RiCheckLine],
  ["ri/truck-line", RiTruckLine],
  ["ph/warning", PhWarning],
  ["ph/arrow-left", PhArrowLeft],
  ["ph/calculator", PhCalculator],
  ["ph/caret-up", PhCaretUp],
  ["ph/flow-arrow", PhFlowArrow],
  ["ph/pencil-simple-line", PhPencilSimpleLine],
  ["ph/sparkle", PhSparkle],
  ["ri/bar-chart-line", RiBarChartLine],
  ["ri/external-link-line", RiExternalLinkLine],
  ["ri/lock-line", RiLockLine],
  ["ri/organization-chart", RiOrganizationChart],
  ["ri/user-star-line", RiUserStarLine]
];

icons.forEach(([name, raw]) => addIcon(name, getSvgInfo(raw)));

/** 本文件注册过的图标名。**必须导出** —— EntityIcon 只渲染
 *  `PICKER_ICONS ∪ OFFLINE_ICON_NAMES` 白名单里的 token,addIcon 注册过但没进白名单的
 *  会被判成"未注册"而回退首字母。2026-09 实测:云仓质检/入库上架等菜单在侧栏有图标
 *  (侧栏走 useRenderIcon,只认 addIcon),在菜单权限页却显示「云」「入」,就是漏在这里。*/
export const PH_ICON_NAMES = icons.map(i => i[0]);
