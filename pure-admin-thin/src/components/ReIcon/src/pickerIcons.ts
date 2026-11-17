/**
 * 图标选择器可选图标。
 *
 * 从项目已经在用的 Remix(ri)图标集里离线挑一批,供「管理员添加工具/看板」「用户添加书签」
 * 在 <IconField> 里挑选。离线渲染要求:只有这里用 addIcon 注册过的 token 才能被
 * <IconifyIconOffline icon="ri/xxx"> 渲染出来(见 memory「离线图标用斜杠不能用冒号」)。
 *
 * 想加图标:① 加一行 `import RiXxx from "~icons/ri/xxx?raw";`
 *           ② 把 `["ri/xxx", RiXxx]` 加进对应分组的 items 里(token 用斜杠形式)。
 * 该文件在 src/layout/index.vue 经 offlineIcon.ts 间接加载,启动时一次性注册。
 */
import { getSvgInfo } from "@pureadmin/utils";
import { addIcon } from "@iconify/vue/dist/offline";

// Element Plus(ep):侧栏菜单一直用的就是这一套。后端把它们下发成 `ep:xxx`,
// 之前一个都没离线注册 → 菜单图标全是空白(2026-09 修)。放进选择器是为了让管理员
// 给菜单配图标时能选到「和现在一模一样」的那些,而不是被迫换成另一套风格。
import EpAlarmClock from "~icons/ep/alarm-clock?raw";
import EpBox from "~icons/ep/box?raw";
import EpCalendar from "~icons/ep/calendar?raw";
import EpCircleCheck from "~icons/ep/circle-check?raw";
import EpCoin from "~icons/ep/coin?raw";
import EpConnection from "~icons/ep/connection?raw";
import EpDataBoard from "~icons/ep/data-board?raw";
import EpDataLine from "~icons/ep/data-line?raw";
import EpDocument from "~icons/ep/document?raw";
import EpFolderOpened from "~icons/ep/folder-opened?raw";
import EpFood from "~icons/ep/food?raw";
import EpGoods from "~icons/ep/goods?raw";
import EpGoodsFilled from "~icons/ep/goods-filled?raw";
import EpGrid from "~icons/ep/grid?raw";
import EpKey from "~icons/ep/key?raw";
import EpLink from "~icons/ep/link?raw";
import EpLock from "~icons/ep/lock?raw";
import EpMagicStick from "~icons/ep/magic-stick?raw";
import EpMenu from "~icons/ep/menu?raw";
import EpMessage from "~icons/ep/message?raw";
import EpNotebook from "~icons/ep/notebook?raw";
import EpOdometer from "~icons/ep/odometer?raw";
import EpPicture from "~icons/ep/picture?raw";
import EpPrinter from "~icons/ep/printer?raw";
import EpSetting from "~icons/ep/setting?raw";
import EpShoppingCartFull from "~icons/ep/shopping-cart-full?raw";
import EpShoppingTrolley from "~icons/ep/shopping-trolley?raw";
import EpSoldOut from "~icons/ep/sold-out?raw";
import EpStamp from "~icons/ep/stamp?raw";
import EpSuitcase from "~icons/ep/suitcase?raw";
import EpTrendCharts from "~icons/ep/trend-charts?raw";
import EpUser from "~icons/ep/user?raw";
import EpVan from "~icons/ep/van?raw";

// 常用
import RiHome4Line from "~icons/ri/home-4-line?raw";
import RiHome2Line from "~icons/ri/home-2-line?raw";
import RiApps2Line from "~icons/ri/apps-2-line?raw";
import RiAppsLine from "~icons/ri/apps-line?raw";
import RiDashboard3Line from "~icons/ri/dashboard-3-line?raw";
import RiDashboardLine from "~icons/ri/dashboard-line?raw";
import RiLayoutGridLine from "~icons/ri/layout-grid-line?raw";
import RiGridLine from "~icons/ri/grid-line?raw";
import RiBookmarkLine from "~icons/ri/bookmark-line?raw";
import RiStarLine from "~icons/ri/star-line?raw";
import RiLinksLine from "~icons/ri/links-line?raw";
import RiLink from "~icons/ri/link?raw";
import RiGlobalLine from "~icons/ri/global-line?raw";
import RiEarthLine from "~icons/ri/earth-line?raw";
import RiToolsLine from "~icons/ri/tools-line?raw";
import RiPushpin2Line from "~icons/ri/pushpin-2-line?raw";
import RiFireLine from "~icons/ri/fire-line?raw";
import RiFocus3Line from "~icons/ri/focus-3-line?raw";
// 数据 / 分析
import RiBarChart2Line from "~icons/ri/bar-chart-2-line?raw";
import RiBarChartBoxLine from "~icons/ri/bar-chart-box-line?raw";
import RiBarChartGroupedLine from "~icons/ri/bar-chart-grouped-line?raw";
import RiLineChartLine from "~icons/ri/line-chart-line?raw";
import RiPieChart2Line from "~icons/ri/pie-chart-2-line?raw";
import RiPieChartBoxLine from "~icons/ri/pie-chart-box-line?raw";
import RiDonutChartLine from "~icons/ri/donut-chart-line?raw";
import RiBubbleChartLine from "~icons/ri/bubble-chart-line?raw";
import RiDatabase2Line from "~icons/ri/database-2-line?raw";
import RiTableLine from "~icons/ri/table-line?raw";
import RiTable2 from "~icons/ri/table-2?raw";
import RiFundsLine from "~icons/ri/funds-line?raw";
import RiFundsBoxLine from "~icons/ri/funds-box-line?raw";
import RiCalculatorLine from "~icons/ri/calculator-line?raw";
import RiStockLine from "~icons/ri/stock-line?raw";
import RiIncreaseDecreaseLine from "~icons/ri/increase-decrease-line?raw";
import RiPulseLine from "~icons/ri/pulse-line?raw";
import RiPercentLine from "~icons/ri/percent-line?raw";
import RiFileChartLine from "~icons/ri/file-chart-line?raw";
// 电商 / 运营
import RiShoppingCart2Line from "~icons/ri/shopping-cart-2-line?raw";
import RiShoppingCartLine from "~icons/ri/shopping-cart-line?raw";
import RiShoppingBag3Line from "~icons/ri/shopping-bag-3-line?raw";
import RiShoppingBagLine from "~icons/ri/shopping-bag-line?raw";
import RiShoppingBasket2Line from "~icons/ri/shopping-basket-2-line?raw";
import RiPriceTag3Line from "~icons/ri/price-tag-3-line?raw";
import RiPriceTagLine from "~icons/ri/price-tag-line?raw";
import RiCoupon3Line from "~icons/ri/coupon-3-line?raw";
import RiStore2Line from "~icons/ri/store-2-line?raw";
import RiStore3Line from "~icons/ri/store-3-line?raw";
import RiTruckLine from "~icons/ri/truck-line?raw";
import RiBox3Line from "~icons/ri/box-3-line?raw";
import RiArchiveLine from "~icons/ri/archive-line?raw";
import RiInboxLine from "~icons/ri/inbox-line?raw";
import RiWallet3Line from "~icons/ri/wallet-3-line?raw";
import RiMoneyDollarCircleLine from "~icons/ri/money-dollar-circle-line?raw";
import RiMoneyCnyCircleLine from "~icons/ri/money-cny-circle-line?raw";
import RiBankCardLine from "~icons/ri/bank-card-line?raw";
import RiBankLine from "~icons/ri/bank-line?raw";
import RiCoinsLine from "~icons/ri/coins-line?raw";
import RiExchangeDollarLine from "~icons/ri/exchange-dollar-line?raw";
import RiBarcodeLine from "~icons/ri/barcode-line?raw";
import RiQrCodeLine from "~icons/ri/qr-code-line?raw";
// 沟通 / 协作
import RiMailLine from "~icons/ri/mail-line?raw";
import RiMailSendLine from "~icons/ri/mail-send-line?raw";
import RiMessage2Line from "~icons/ri/message-2-line?raw";
import RiMessage3Line from "~icons/ri/message-3-line?raw";
import RiChat3Line from "~icons/ri/chat-3-line?raw";
import RiDiscussLine from "~icons/ri/discuss-line?raw";
import RiNotification3Line from "~icons/ri/notification-3-line?raw";
import RiTeamLine from "~icons/ri/team-line?raw";
import RiUserLine from "~icons/ri/user-line?raw";
import RiUserAddLine from "~icons/ri/user-add-line?raw";
import RiGroupLine from "~icons/ri/group-line?raw";
import RiContactsLine from "~icons/ri/contacts-line?raw";
import RiCustomerService2Line from "~icons/ri/customer-service-2-line?raw";
import RiCalendarLine from "~icons/ri/calendar-line?raw";
import RiCalendarEventLine from "~icons/ri/calendar-event-line?raw";
import RiPhoneLine from "~icons/ri/phone-line?raw";
import RiSmartphoneLine from "~icons/ri/smartphone-line?raw";
import RiSendPlaneLine from "~icons/ri/send-plane-line?raw";
import RiShareLine from "~icons/ri/share-line?raw";
// 文件 / 文档
import RiFileList3Line from "~icons/ri/file-list-3-line?raw";
import RiFileList2Line from "~icons/ri/file-list-2-line?raw";
import RiFileTextLine from "~icons/ri/file-text-line?raw";
import RiFileCopyLine from "~icons/ri/file-copy-line?raw";
import RiFilePdfLine from "~icons/ri/file-pdf-line?raw";
import RiFileExcel2Line from "~icons/ri/file-excel-2-line?raw";
import RiFileWordLine from "~icons/ri/file-word-line?raw";
import RiFolder3Line from "~icons/ri/folder-3-line?raw";
import RiFolderOpenLine from "~icons/ri/folder-open-line?raw";
import RiClipboardLine from "~icons/ri/clipboard-line?raw";
import RiImage2Line from "~icons/ri/image-2-line?raw";
import RiGalleryLine from "~icons/ri/gallery-line?raw";
import RiCameraLine from "~icons/ri/camera-line?raw";
import RiPrinterLine from "~icons/ri/printer-line?raw";
import RiBook2Line from "~icons/ri/book-2-line?raw";
import RiBookOpenLine from "~icons/ri/book-open-line?raw";
import RiStickyNoteLine from "~icons/ri/sticky-note-line?raw";
import RiDraftLine from "~icons/ri/draft-line?raw";
import RiAttachmentLine from "~icons/ri/attachment-line?raw";
// 系统 / 开发
import RiSettings3Line from "~icons/ri/settings-3-line?raw";
import RiSettings4Line from "~icons/ri/settings-4-line?raw";
import RiEqualizerLine from "~icons/ri/equalizer-line?raw";
import RiCodeSSlashLine from "~icons/ri/code-s-slash-line?raw";
import RiCodeBoxLine from "~icons/ri/code-box-line?raw";
import RiTerminalBoxLine from "~icons/ri/terminal-box-line?raw";
import RiTerminalWindowLine from "~icons/ri/terminal-window-line?raw";
import RiBracesLine from "~icons/ri/braces-line?raw";
import RiBugLine from "~icons/ri/bug-line?raw";
import RiGitBranchLine from "~icons/ri/git-branch-line?raw";
import RiGitMergeLine from "~icons/ri/git-merge-line?raw";
import RiGithubLine from "~icons/ri/github-line?raw";
import RiCloudLine from "~icons/ri/cloud-line?raw";
import RiServerLine from "~icons/ri/server-line?raw";
import RiHardDrive2Line from "~icons/ri/hard-drive-2-line?raw";
import RiCpuLine from "~icons/ri/cpu-line?raw";
import RiDatabaseLine from "~icons/ri/database-line?raw";
import RiShieldCheckLine from "~icons/ri/shield-check-line?raw";
import RiShieldKeyholeLine from "~icons/ri/shield-keyhole-line?raw";
import RiLock2Line from "~icons/ri/lock-2-line?raw";
import RiLockPasswordLine from "~icons/ri/lock-password-line?raw";
import RiKey2Line from "~icons/ri/key-2-line?raw";
import RiRobot2Line from "~icons/ri/robot-2-line?raw";
import RiFunctionLine from "~icons/ri/function-line?raw";
import RiRefreshLine from "~icons/ri/refresh-line?raw";
import RiFilter3Line from "~icons/ri/filter-3-line?raw";
import RiPlugLine from "~icons/ri/plug-line?raw";
import RiWifiLine from "~icons/ri/wifi-line?raw";
// 设计 / 媒体
import RiPaletteLine from "~icons/ri/palette-line?raw";
import RiPaintBrushLine from "~icons/ri/paint-brush-line?raw";
import RiBrushLine from "~icons/ri/brush-line?raw";
import RiPencilRuler2Line from "~icons/ri/pencil-ruler-2-line?raw";
import RiRuler2Line from "~icons/ri/ruler-2-line?raw";
import RiMagicLine from "~icons/ri/magic-line?raw";
import RiSparkling2Line from "~icons/ri/sparkling-2-line?raw";
import RiContrast2Line from "~icons/ri/contrast-2-line?raw";
import RiDropLine from "~icons/ri/drop-line?raw";
import RiInkBottleLine from "~icons/ri/ink-bottle-line?raw";
import RiVideoLine from "~icons/ri/video-line?raw";
import RiMovieLine from "~icons/ri/movie-line?raw";
import RiFilmLine from "~icons/ri/film-line?raw";
import RiPlayCircleLine from "~icons/ri/play-circle-line?raw";
import RiMusic2Line from "~icons/ri/music-2-line?raw";
import RiMicLine from "~icons/ri/mic-line?raw";
import RiHeadphoneLine from "~icons/ri/headphone-line?raw";
import RiVolumeUpLine from "~icons/ri/volume-up-line?raw";
import RiCamera2Line from "~icons/ri/camera-2-line?raw";
import RiScissorsLine from "~icons/ri/scissors-line?raw";
// 其他
import RiRocket2Line from "~icons/ri/rocket-2-line?raw";
import RiLightbulbLine from "~icons/ri/lightbulb-line?raw";
import RiLightbulbFlashLine from "~icons/ri/lightbulb-flash-line?raw";
import RiTrophyLine from "~icons/ri/trophy-line?raw";
import RiMedalLine from "~icons/ri/medal-line?raw";
import RiAwardLine from "~icons/ri/award-line?raw";
import RiGiftLine from "~icons/ri/gift-line?raw";
import RiMapPinLine from "~icons/ri/map-pin-line?raw";
import RiMap2Line from "~icons/ri/map-2-line?raw";
import RiRoadMapLine from "~icons/ri/road-map-line?raw";
import RiCompass3Line from "~icons/ri/compass-3-line?raw";
import RiNavigationLine from "~icons/ri/navigation-line?raw";
import RiFlag2Line from "~icons/ri/flag-2-line?raw";
import RiHeart3Line from "~icons/ri/heart-3-line?raw";
import RiThumbUpLine from "~icons/ri/thumb-up-line?raw";
import RiEyeLine from "~icons/ri/eye-line?raw";
import RiTimeLine from "~icons/ri/time-line?raw";
import RiTimerLine from "~icons/ri/timer-line?raw";
import RiHistoryLine from "~icons/ri/history-line?raw";
import RiAlarmLine from "~icons/ri/alarm-line?raw";
import RiQuestionLine from "~icons/ri/question-line?raw";
import RiInformationLine from "~icons/ri/information-line?raw";
import RiErrorWarningLine from "~icons/ri/error-warning-line?raw";
import RiCheckboxCircleLine from "~icons/ri/checkbox-circle-line?raw";
import RiCheckDoubleLine from "~icons/ri/check-double-line?raw";
import RiTaskLine from "~icons/ri/task-line?raw";
import RiTodoLine from "~icons/ri/todo-line?raw";
import RiListCheck2 from "~icons/ri/list-check-2?raw";
import RiBriefcase4Line from "~icons/ri/briefcase-4-line?raw";
import RiBuilding4Line from "~icons/ri/building-4-line?raw";
import RiCommunityLine from "~icons/ri/community-line?raw";
import RiGovernmentLine from "~icons/ri/government-line?raw";
import RiHotelLine from "~icons/ri/hotel-line?raw";
import RiPresentationLine from "~icons/ri/presentation-line?raw";
import RiLeafLine from "~icons/ri/leaf-line?raw";
import RiPlantLine from "~icons/ri/plant-line?raw";
import RiSeedlingLine from "~icons/ri/seedling-line?raw";
import RiRecycleLine from "~icons/ri/recycle-line?raw";
import RiSunLine from "~icons/ri/sun-line?raw";
import RiMoonLine from "~icons/ri/moon-line?raw";
import RiFlashlightLine from "~icons/ri/flashlight-line?raw";

type IconItem = [string, string]; // [token(斜杠形式), raw svg]

const GROUPS: { label: string; items: IconItem[] }[] = [
  {
    label: "常用",
    items: [
      ["ri/home-4-line", RiHome4Line],
      ["ri/home-2-line", RiHome2Line],
      ["ri/apps-2-line", RiApps2Line],
      ["ri/apps-line", RiAppsLine],
      ["ri/dashboard-3-line", RiDashboard3Line],
      ["ri/dashboard-line", RiDashboardLine],
      ["ri/layout-grid-line", RiLayoutGridLine],
      ["ri/grid-line", RiGridLine],
      ["ri/bookmark-line", RiBookmarkLine],
      ["ri/star-line", RiStarLine],
      ["ri/links-line", RiLinksLine],
      ["ri/link", RiLink],
      ["ri/global-line", RiGlobalLine],
      ["ri/earth-line", RiEarthLine],
      ["ri/tools-line", RiToolsLine],
      ["ri/pushpin-2-line", RiPushpin2Line],
      ["ri/fire-line", RiFireLine],
      ["ri/focus-3-line", RiFocus3Line]
    ]
  },
  {
    label: "数据 · 分析",
    items: [
      ["ri/bar-chart-2-line", RiBarChart2Line],
      ["ri/bar-chart-box-line", RiBarChartBoxLine],
      ["ri/bar-chart-grouped-line", RiBarChartGroupedLine],
      ["ri/line-chart-line", RiLineChartLine],
      ["ri/pie-chart-2-line", RiPieChart2Line],
      ["ri/pie-chart-box-line", RiPieChartBoxLine],
      ["ri/donut-chart-line", RiDonutChartLine],
      ["ri/bubble-chart-line", RiBubbleChartLine],
      ["ri/database-2-line", RiDatabase2Line],
      ["ri/table-line", RiTableLine],
      ["ri/table-2", RiTable2],
      ["ri/funds-line", RiFundsLine],
      ["ri/funds-box-line", RiFundsBoxLine],
      ["ri/calculator-line", RiCalculatorLine],
      ["ri/stock-line", RiStockLine],
      ["ri/increase-decrease-line", RiIncreaseDecreaseLine],
      ["ri/pulse-line", RiPulseLine],
      ["ri/percent-line", RiPercentLine],
      ["ri/file-chart-line", RiFileChartLine]
    ]
  },
  {
    label: "电商 · 运营",
    items: [
      ["ri/shopping-cart-2-line", RiShoppingCart2Line],
      ["ri/shopping-cart-line", RiShoppingCartLine],
      ["ri/shopping-bag-3-line", RiShoppingBag3Line],
      ["ri/shopping-bag-line", RiShoppingBagLine],
      ["ri/shopping-basket-2-line", RiShoppingBasket2Line],
      ["ri/price-tag-3-line", RiPriceTag3Line],
      ["ri/price-tag-line", RiPriceTagLine],
      ["ri/coupon-3-line", RiCoupon3Line],
      ["ri/store-2-line", RiStore2Line],
      ["ri/store-3-line", RiStore3Line],
      ["ri/truck-line", RiTruckLine],
      ["ri/box-3-line", RiBox3Line],
      ["ri/archive-line", RiArchiveLine],
      ["ri/inbox-line", RiInboxLine],
      ["ri/wallet-3-line", RiWallet3Line],
      ["ri/money-dollar-circle-line", RiMoneyDollarCircleLine],
      ["ri/money-cny-circle-line", RiMoneyCnyCircleLine],
      ["ri/bank-card-line", RiBankCardLine],
      ["ri/bank-line", RiBankLine],
      ["ri/coins-line", RiCoinsLine],
      ["ri/exchange-dollar-line", RiExchangeDollarLine],
      ["ri/barcode-line", RiBarcodeLine],
      ["ri/qr-code-line", RiQrCodeLine]
    ]
  },
  {
    label: "沟通 · 协作",
    items: [
      ["ri/mail-line", RiMailLine],
      ["ri/mail-send-line", RiMailSendLine],
      ["ri/message-2-line", RiMessage2Line],
      ["ri/message-3-line", RiMessage3Line],
      ["ri/chat-3-line", RiChat3Line],
      ["ri/discuss-line", RiDiscussLine],
      ["ri/notification-3-line", RiNotification3Line],
      ["ri/team-line", RiTeamLine],
      ["ri/user-line", RiUserLine],
      ["ri/user-add-line", RiUserAddLine],
      ["ri/group-line", RiGroupLine],
      ["ri/contacts-line", RiContactsLine],
      ["ri/customer-service-2-line", RiCustomerService2Line],
      ["ri/calendar-line", RiCalendarLine],
      ["ri/calendar-event-line", RiCalendarEventLine],
      ["ri/phone-line", RiPhoneLine],
      ["ri/smartphone-line", RiSmartphoneLine],
      ["ri/send-plane-line", RiSendPlaneLine],
      ["ri/share-line", RiShareLine]
    ]
  },
  {
    label: "文件 · 文档",
    items: [
      ["ri/file-list-3-line", RiFileList3Line],
      ["ri/file-list-2-line", RiFileList2Line],
      ["ri/file-text-line", RiFileTextLine],
      ["ri/file-copy-line", RiFileCopyLine],
      ["ri/file-pdf-line", RiFilePdfLine],
      ["ri/file-excel-2-line", RiFileExcel2Line],
      ["ri/file-word-line", RiFileWordLine],
      ["ri/folder-3-line", RiFolder3Line],
      ["ri/folder-open-line", RiFolderOpenLine],
      ["ri/clipboard-line", RiClipboardLine],
      ["ri/image-2-line", RiImage2Line],
      ["ri/gallery-line", RiGalleryLine],
      ["ri/camera-line", RiCameraLine],
      ["ri/printer-line", RiPrinterLine],
      ["ri/book-2-line", RiBook2Line],
      ["ri/book-open-line", RiBookOpenLine],
      ["ri/sticky-note-line", RiStickyNoteLine],
      ["ri/draft-line", RiDraftLine],
      ["ri/attachment-line", RiAttachmentLine]
    ]
  },
  {
    label: "系统 · 开发",
    items: [
      ["ri/settings-3-line", RiSettings3Line],
      ["ri/settings-4-line", RiSettings4Line],
      ["ri/equalizer-line", RiEqualizerLine],
      ["ri/code-s-slash-line", RiCodeSSlashLine],
      ["ri/code-box-line", RiCodeBoxLine],
      ["ri/terminal-box-line", RiTerminalBoxLine],
      ["ri/terminal-window-line", RiTerminalWindowLine],
      ["ri/braces-line", RiBracesLine],
      ["ri/bug-line", RiBugLine],
      ["ri/git-branch-line", RiGitBranchLine],
      ["ri/git-merge-line", RiGitMergeLine],
      ["ri/github-line", RiGithubLine],
      ["ri/cloud-line", RiCloudLine],
      ["ri/server-line", RiServerLine],
      ["ri/hard-drive-2-line", RiHardDrive2Line],
      ["ri/cpu-line", RiCpuLine],
      ["ri/database-line", RiDatabaseLine],
      ["ri/shield-check-line", RiShieldCheckLine],
      ["ri/shield-keyhole-line", RiShieldKeyholeLine],
      ["ri/lock-2-line", RiLock2Line],
      ["ri/lock-password-line", RiLockPasswordLine],
      ["ri/key-2-line", RiKey2Line],
      ["ri/robot-2-line", RiRobot2Line],
      ["ri/function-line", RiFunctionLine],
      ["ri/refresh-line", RiRefreshLine],
      ["ri/filter-3-line", RiFilter3Line],
      ["ri/plug-line", RiPlugLine],
      ["ri/wifi-line", RiWifiLine]
    ]
  },
  {
    label: "设计 · 媒体",
    items: [
      ["ri/palette-line", RiPaletteLine],
      ["ri/paint-brush-line", RiPaintBrushLine],
      ["ri/brush-line", RiBrushLine],
      ["ri/pencil-ruler-2-line", RiPencilRuler2Line],
      ["ri/ruler-2-line", RiRuler2Line],
      ["ri/magic-line", RiMagicLine],
      ["ri/sparkling-2-line", RiSparkling2Line],
      ["ri/contrast-2-line", RiContrast2Line],
      ["ri/drop-line", RiDropLine],
      ["ri/ink-bottle-line", RiInkBottleLine],
      ["ri/video-line", RiVideoLine],
      ["ri/movie-line", RiMovieLine],
      ["ri/film-line", RiFilmLine],
      ["ri/play-circle-line", RiPlayCircleLine],
      ["ri/music-2-line", RiMusic2Line],
      ["ri/mic-line", RiMicLine],
      ["ri/headphone-line", RiHeadphoneLine],
      ["ri/volume-up-line", RiVolumeUpLine],
      ["ri/camera-2-line", RiCamera2Line],
      ["ri/scissors-line", RiScissorsLine]
    ]
  },
  {
    label: "其他",
    items: [
      ["ri/rocket-2-line", RiRocket2Line],
      ["ri/lightbulb-line", RiLightbulbLine],
      ["ri/lightbulb-flash-line", RiLightbulbFlashLine],
      ["ri/trophy-line", RiTrophyLine],
      ["ri/medal-line", RiMedalLine],
      ["ri/award-line", RiAwardLine],
      ["ri/gift-line", RiGiftLine],
      ["ri/map-pin-line", RiMapPinLine],
      ["ri/map-2-line", RiMap2Line],
      ["ri/road-map-line", RiRoadMapLine],
      ["ri/compass-3-line", RiCompass3Line],
      ["ri/navigation-line", RiNavigationLine],
      ["ri/flag-2-line", RiFlag2Line],
      ["ri/heart-3-line", RiHeart3Line],
      ["ri/thumb-up-line", RiThumbUpLine],
      ["ri/eye-line", RiEyeLine],
      ["ri/time-line", RiTimeLine],
      ["ri/timer-line", RiTimerLine],
      ["ri/history-line", RiHistoryLine],
      ["ri/alarm-line", RiAlarmLine],
      ["ri/question-line", RiQuestionLine],
      ["ri/information-line", RiInformationLine],
      ["ri/error-warning-line", RiErrorWarningLine],
      ["ri/checkbox-circle-line", RiCheckboxCircleLine],
      ["ri/check-double-line", RiCheckDoubleLine],
      ["ri/task-line", RiTaskLine],
      ["ri/todo-line", RiTodoLine],
      ["ri/list-check-2", RiListCheck2],
      ["ri/briefcase-4-line", RiBriefcase4Line],
      ["ri/building-4-line", RiBuilding4Line],
      ["ri/community-line", RiCommunityLine],
      ["ri/government-line", RiGovernmentLine],
      ["ri/hotel-line", RiHotelLine],
      ["ri/presentation-line", RiPresentationLine],
      ["ri/leaf-line", RiLeafLine],
      ["ri/plant-line", RiPlantLine],
      ["ri/seedling-line", RiSeedlingLine],
      ["ri/recycle-line", RiRecycleLine],
      ["ri/sun-line", RiSunLine],
      ["ri/moon-line", RiMoonLine],
      ["ri/flashlight-line", RiFlashlightLine]
    ]
  },
  {
    label: "菜单 · Element Plus",
    items: [
      ["ep/alarm-clock", EpAlarmClock],
      ["ep/box", EpBox],
      ["ep/calendar", EpCalendar],
      ["ep/circle-check", EpCircleCheck],
      ["ep/coin", EpCoin],
      ["ep/connection", EpConnection],
      ["ep/data-board", EpDataBoard],
      ["ep/data-line", EpDataLine],
      ["ep/document", EpDocument],
      ["ep/folder-opened", EpFolderOpened],
      ["ep/food", EpFood],
      ["ep/goods", EpGoods],
      ["ep/goods-filled", EpGoodsFilled],
      ["ep/grid", EpGrid],
      ["ep/key", EpKey],
      ["ep/link", EpLink],
      ["ep/lock", EpLock],
      ["ep/magic-stick", EpMagicStick],
      ["ep/menu", EpMenu],
      ["ep/message", EpMessage],
      ["ep/notebook", EpNotebook],
      ["ep/odometer", EpOdometer],
      ["ep/picture", EpPicture],
      ["ep/printer", EpPrinter],
      ["ep/setting", EpSetting],
      ["ep/shopping-cart-full", EpShoppingCartFull],
      ["ep/shopping-trolley", EpShoppingTrolley],
      ["ep/sold-out", EpSoldOut],
      ["ep/stamp", EpStamp],
      ["ep/suitcase", EpSuitcase],
      ["ep/trend-charts", EpTrendCharts],
      ["ep/user", EpUser],
      ["ep/van", EpVan]
    ]
  }
];

// 注册到 offline storage,供 <IconifyIconOffline> 离线渲染
GROUPS.forEach(g =>
  g.items.forEach(([name, raw]) => addIcon(name, getSvgInfo(raw)))
);

/** 给 <IconField> 渲染分组网格用:label + 该组的 token 列表(斜杠形式) */
export const PICKER_ICON_GROUPS = GROUPS.map(g => ({
  label: g.label,
  icons: g.items.map(i => i[0])
}));

/** 扁平的全部可选 token */
export const PICKER_ICONS = PICKER_ICON_GROUPS.flatMap(g => g.icons);
