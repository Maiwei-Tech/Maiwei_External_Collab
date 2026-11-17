<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import BoardDetail from "./BoardDetail.vue";
import { boardStatus } from "./board-status";
import {
  getLocationOverview,
  createStaging,
  renameStaging,
  deleteStaging,
  createShelf,
  renameShelf,
  deleteShelf,
  createBoard,
  renameBoard,
  deleteBoard,
  createLine,
  renameLine,
  deleteLine,
  fetchShelfLabelsPdf,
  fetchBoardLabelsPdf,
  searchReturnHandlerCandidates,
  addReturnHandler,
  removeReturnHandler,
  listPackOptions,
  createPackOption,
  renamePackOption,
  setPackOptionActive,
  type LocationOverview,
  type StagingLocation,
  type Board,
  type Shelf,
  type AssemblyLine,
  type ReturnHandlerCandidate,
  type PackOption
} from "@/api/warehouse-locations";

defineOptions({ name: "WarehouseAdminLocations" });

/**
 * 云仓设置(2026-09-23 由「云仓位置管理」改名,拍板 29)—— 由管理者统一定名 / 定名单的
 * 东西都在这一屏(最早是三种物理位置一屏,用户 2026-08-19)。
 * ⚠️ 只改了显示名:路由 path / name / 组件路径 / 菜单 key(warehouse_admin)都没动。
 *
 * 🔴 **三种位置不是一类东西**,页面上必须让人看得出区别,不能为了"统一"抹平:
 *
 *   暂存位  货收进来先放哪儿。名字**就是**标识,没有码,**不打标签**(现场从列表里选)。
 *   周转板  质检装货、组装取货的板。**循环复用** —— 板上货全入库后会被自动腾空、
 *           板号重新可用,所以件数是「当前这一轮」不是台账。空闲板可改名、删除。
 *           **2026-08-20 起能打条码标签**(板号本身就是码,走 Code128-B)。
 *   货架    正式库位。系统发 10 位纯数字条码(永不改)+ 可改别名,能打条码(走 C)。
 *           有入库记录就删不掉。
 *   组装拉线 组装人员开工时**必选**的那条线(2026-08-25)。前三种是"货在哪儿",
 *           这一种是"活在哪条线上做" —— 放同一屏是因为它们都是**由管理者统一定名、
 *           由现场按名字选**的东西,散着建就没人知道该去哪儿改。
 *           表归 048(组装),这里只是聚合和委托。
 *   退货员名录 谁是退货员(2026-08-28)。与前四种不同 —— 那些是"货/活在哪儿",
 *           这一种是"人"。放同一屏是因为它同样是**由管理者统一定名单**的东西:
 *           退货结论落定 / 填码时,全员收飞书卡,发卡就按这张名单发。
 *           表归 exception_center,这里只是聚合和委托。
 *   包材 / 特殊包装 / 特殊情况名录 质检录入屏那三个下拉的可选项(2026-09-15)。
 *           同样是"由管理者统一定名、由现场按名字选"的东西,所以归到这一屏。
 *           表归 qc(047),这里只是维护端。
 *   加急分工 每条加急单独安排负责人；不再维护固定群发名单。
 *
 * ⚠️ **暂存位 ≠ 库位**(设计文档 2026-08-12 明确写过):收货侧的位置不能拿去算库存。
 *    所以两段之间隔开、各自带说明,别做成一张合并表。
 */

const loading = ref(false);
const data = ref<LocationOverview | null>(null);

async function reload() {
  loading.value = true;
  try {
    data.value = await getLocationOverview();
  } catch (e: any) {
    ElMessage.error(e?.message || "加载失败");
  }
  // 名录不走 overview(表归质检、这里只是维护端,而且要 include_inactive),
  // 但**刷新按钮要一起刷** —— 它自己吞错误,overview 挂了也不影响它加载。
  //
  // 🔴 必须**在 loading 里面** —— 挪到 finally 之后的话,名录还在飞的那几百毫秒里
  //    三张名录卡会先闪一下「还没有包材」。那是**第三种状态**(还没查)被说成了
  //    「一条都没有」,正是这一屏反复强调的「空 ≠ 没查成」的反面。
  try {
    await reloadPackOptions();
  } finally {
    loading.value = false;
  }
}
onMounted(reload);

const staging = computed(() => data.value?.staging);
const boards = computed(() => data.value?.boards);
const selectedBoard = ref<Board | null>(null);
const shelves = computed(() => data.value?.shelves);
const lines = computed(() => data.value?.lines);
const returnHandlers = computed(() => data.value?.return_handlers);

/* ---------------------------------------------------------------- 新建
   内联输入,不用弹窗 —— 这是一个字段的小编辑(STYLE.md §7:别用 modal 代替
   可以内联完成的小编辑)。 */
const adding = reactive<Record<string, string | null>>({
  staging: null,
  board: null,
  shelf: null,
  line: null
});
const busy = ref(false);

function openAdd(kind: "staging" | "board" | "shelf" | "line") {
  adding[kind] = "";
}

async function submitAdd(kind: "staging" | "board" | "shelf" | "line") {
  const v = (adding[kind] || "").trim();
  if (!v) {
    adding[kind] = null;
    return;
  }
  busy.value = true;
  try {
    if (kind === "staging") await createStaging(v);
    else if (kind === "shelf") await createShelf(v);
    else if (kind === "line") await createLine(v);
    else await createBoard(v);
    adding[kind] = null;
    ElMessage.success("已添加");
    await reload();
  } catch (e: any) {
    ElMessage.error(e?.message || "添加失败");
  } finally {
    busy.value = false;
  }
}

/* ---------------------------------------------------------------- 改名 */
const editing = ref<string | null>(null); // "staging:3" / "shelf:7" / "line:2" / "board:1"
const editingName = ref("");

function startEdit(
  kind: "staging" | "shelf" | "line" | "board",
  row: StagingLocation | Shelf | AssemblyLine | Board
) {
  if (busy.value) return;
  if ("board_no" in row && (row.status !== "装载中" || row.unit_count > 0)) {
    ElMessage.warning("仅空闲板可改名，请先处理板内货物和当前流程");
    return;
  }
  editing.value = `${kind}:${row.id}`;
  editingName.value = "board_no" in row ? row.board_no : row.name;
}

function boardMutationError(e: any) {
  const status = e?.response?.status;
  const detail = e?.response?.data?.detail;
  return status >= 400 && status < 500
    ? typeof detail === "string"
      ? detail
      : "操作被拒绝，请检查板号并刷新列表"
    : "操作结果未确认，请刷新列表核对后再操作";
}

async function saveEdit(
  kind: "staging" | "shelf" | "line" | "board",
  id: number
) {
  if (busy.value) return;
  const v = editingName.value.trim();
  if (!v) return;
  busy.value = true;
  try {
    if (kind === "staging") await renameStaging(id, v);
    else if (kind === "line") await renameLine(id, v);
    else if (kind === "board") await renameBoard(id, v);
    else await renameShelf(id, v);
    editing.value = null;
    if (kind === "board") {
      selectedBoard.value = null;
      ElMessage.success({
        message: "板号已修改，请重新打印并更换板上旧标签",
        duration: 8000
      });
    } else ElMessage.success("已改名");
    await reload();
  } catch (e: any) {
    ElMessage.error(
      kind === "board" ? boardMutationError(e) : e?.message || "改名失败"
    );
  } finally {
    busy.value = false;
  }
}

/* ---------------------------------------------------------------- 删除 */
async function removeRow(
  kind: "staging" | "shelf" | "line" | "board",
  id: number
) {
  if (busy.value) return;
  busy.value = true;
  try {
    if (kind === "staging") await deleteStaging(id);
    else if (kind === "line") await deleteLine(id);
    else if (kind === "board") {
      await deleteBoard(id);
      pickedBoards.value = pickedBoards.value.filter(value => value !== id);
      selectedBoard.value = null;
      if (editing.value === `board:${id}`) editing.value = null;
    } else await deleteShelf(id);
    ElMessage.success(
      kind === "board" ? "周转板已删除，请移除旧标签；历史记录保留" : "已删除"
    );
    await reload();
  } catch (e: any) {
    ElMessage.error(
      kind === "board" ? boardMutationError(e) : e?.message || "删除失败"
    );
  } finally {
    busy.value = false;
  }
}

/* ---------------------------------------------------------------- 退货员名录
   人不是"位置",加人走选人下拉(照 exception-center.vue 的 searchAssignee 写)
   而不是文本输入,所以**自立**两个函数,不塞进上面 openAdd/submitAdd/removeRow
   的 kind union。 */
const addingHandler = ref(false);
const handlerCandidates = ref<ReturnHandlerCandidate[]>([]);
const handlerSearchLoading = ref(false);
const pickedCandidateId = ref<number | undefined>(undefined);
const handlerBusy = ref(false);

async function searchHandlerCandidates(q: string) {
  handlerSearchLoading.value = true;
  try {
    handlerCandidates.value = await searchReturnHandlerCandidates(q);
  } catch {
    handlerCandidates.value = [];
  } finally {
    handlerSearchLoading.value = false;
  }
}

function openAddHandler() {
  addingHandler.value = true;
  pickedCandidateId.value = undefined;
  handlerCandidates.value = [];
}

async function addHandler() {
  if (!pickedCandidateId.value) return;
  handlerBusy.value = true;
  try {
    const got = await addReturnHandler(pickedCandidateId.value);
    addingHandler.value = false;
    ElMessage.success("已添加");
    // 🔴 没绑飞书映射的人收不到退货通知(会被静默 skip)——加人这一刻就要提醒,
    // 不能指望管理员事后想起来查。
    if (got.feishu_ok === false) {
      ElMessage.warning(
        "该人员未绑定飞书，无法接收退货通知，请先在飞书映射中补充"
      );
    }
    // (2026-09-17 起退货处理页对所有登录用户下发同 path 的隐藏路由,深链不会再 404 ——
    //  原来这里那条「没有云仓异常菜单权限打不开处理页」的提醒随 portal_ok 一起删了。)
    await reload();
  } catch (e: any) {
    ElMessage.error(e?.message || "添加失败");
  } finally {
    handlerBusy.value = false;
  }
}

async function removeHandler(id: number) {
  handlerBusy.value = true;
  try {
    await removeReturnHandler(id);
    ElMessage.success("已删除");
    await reload();
  } catch (e: any) {
    ElMessage.error(e?.message || "删除失败");
  } finally {
    handlerBusy.value = false;
  }
}

/* ------------------------------ 包材 / 特殊包装 / 特殊情况名录(2026-09-15)
   质检录入屏「样品规格」里那三个多选下拉的可选项。

   🔴 **没有删除,只有停用。** 历史单元上存的是**名字快照** —— 停用和改名都不动
      老单子,但真删了「这名字当初是从哪来的」就查不回来了。所以按钮文案必须是
      「停用」,而且停用的行要留在列表里(灰着 + 给个「启用」),否则主管
      停错了没法改回来。

   ⚠️ 这三张卡**不走 overview**:表归质检(047),这边只是维护端;而且它要
      `include_inactive`,和现场那条只回启用项的读端点不是同一个形状。 */
type PackKind = PackOption["kind"];

const packOptions = ref<PackOption[]>([]);
const packError = ref("");
const packBusy = ref(false);

async function reloadPackOptions() {
  try {
    packOptions.value = await listPackOptions();
    packError.value = "";
  } catch (e: any) {
    // 「空」和「没查成」是两件事 —— 与上面五张卡同一条规矩,不能混成一句「暂无数据」
    packError.value = e?.message || "读取失败";
  }
}

/** 大类(两级联动的第一级)。顺序按后端给的排序,不重排 */
const materialCategories = computed(() => {
  const seen: string[] = [];
  for (const o of packOptions.value) {
    const cat = o.kind === "material" ? o.category || "未分类" : "";
    if (cat && !seen.includes(cat)) seen.push(cat);
  }
  return seen;
});

/** 筛大类。空 = 全部 */
const materialCategory = ref("");

/* 91 条规格平铺一屏没法看 —— 按大类分组 + 一个筛大类的下拉,列表自己滚。 */
const materialGroups = computed(() => {
  const groups: { category: string; rows: PackOption[] }[] = [];
  const index: Record<string, { category: string; rows: PackOption[] }> = {};
  for (const o of packOptions.value) {
    if (o.kind !== "material") continue;
    const cat = o.category || "未分类";
    if (materialCategory.value && cat !== materialCategory.value) continue;
    if (!index[cat]) {
      index[cat] = { category: cat, rows: [] };
      groups.push(index[cat]);
    }
    index[cat].rows.push(o);
  }
  return groups;
});

/** 筛完之后还剩几条(下拉旁边那个数) */
const materialCount = computed(() =>
  materialGroups.value.reduce((n, g) => n + g.rows.length, 0)
);

/** 空态判据要按**这一类**数,不能按 packOptions.length ——
    三类共用一份数据,只要另外两类有货,包材一条没有也会漏掉空态、
    渲染出一个空壳筛选框。 */
const hasMaterials = computed(() =>
  packOptions.value.some(o => o.kind === "material")
);

const specialPackings = computed(() =>
  packOptions.value.filter(o => o.kind === "special_packing")
);
const specialCases = computed(() =>
  packOptions.value.filter(o => o.kind === "special_case")
);

/* 新建 —— 同一时刻只开一张卡的输入框,所以存的是 kind 不是三个布尔 */
const addingPack = ref<PackKind | null>(null);
const packNewName = ref("");
const packNewCategory = ref("");

function openAddPack(kind: PackKind) {
  addingPack.value = kind;
  packNewName.value = "";
  // 包材默认落在当前筛着的那个大类上 —— 主管多半是筛开一类、在那一类里补规格
  packNewCategory.value = kind === "material" ? materialCategory.value : "";
}

async function submitAddPack() {
  const kind = addingPack.value;
  if (!kind) return;
  const name = packNewName.value.trim();
  if (!name) return;
  const cat = packNewCategory.value.trim();
  if (kind === "material" && !cat) {
    ElMessage.warning("请选择包材大类");
    return;
  }
  packBusy.value = true;
  try {
    // ⚠️ 同名项**停用过**的话后端不会新建,而是启用回来 —— 不是错误,照样刷新列表
    await createPackOption(kind, name, kind === "material" ? cat : undefined);
    addingPack.value = null;
    ElMessage.success("已添加");
    await reloadPackOptions();
  } catch (e: any) {
    ElMessage.error(e?.message || "添加失败");
  } finally {
    packBusy.value = false;
  }
}

/* 改名 —— 包材连大类一起改,不然填错了大类只能停用再建一条 */
const editingPack = ref<number | null>(null);
const editingPackName = ref("");
const editingPackCategory = ref("");

function startEditPack(row: PackOption) {
  editingPack.value = row.id;
  editingPackName.value = row.name;
  editingPackCategory.value = row.category || "";
}

async function saveEditPack(row: PackOption) {
  const name = editingPackName.value.trim();
  if (!name) return;
  packBusy.value = true;
  try {
    await renamePackOption(
      row.id,
      name,
      row.kind === "material" ? editingPackCategory.value.trim() : undefined
    );
    editingPack.value = null;
    ElMessage.success("已改名");
    await reloadPackOptions();
  } catch (e: any) {
    ElMessage.error(e?.message || "改名失败");
  } finally {
    packBusy.value = false;
  }
}

async function togglePackActive(row: PackOption) {
  packBusy.value = true;
  try {
    await setPackOptionActive(row.id, !row.active);
    ElMessage.success(row.active ? "已停用" : "已启用");
    await reloadPackOptions();
  } catch (e: any) {
    ElMessage.error(e?.message || "操作失败");
  } finally {
    packBusy.value = false;
  }
}

/* ---------------------------------------------------------------- 打印
   货架和周转板各有一个打印入口。**暂存位没有,那不是漏做** —— 它的标识就是
   人读的名字(`PH01`),现场从列表里选、不扫。

   板这条 2026-08-20 才有:08-19 定的是「板不需要码」,当天用户改了主意。 */
const SHELF_PAPER_KEY = "shelfLabelPaperMM"; // 与入库记录页共用一台机器、一种纸
const BOARD_PAPER_KEY = "boardLabelPaperMM"; // 板可能贴更大的贴纸,各存各的

function readPaper(key: string) {
  const p = reactive({ w: 80, h: 40 });
  try {
    const saved = JSON.parse(localStorage.getItem(key) || "");
    if (Array.isArray(saved) && saved.length === 2) {
      if (+saved[0] > 0) p.w = +saved[0];
      if (+saved[1] > 0) p.h = +saved[1];
    }
  } catch {
    /* 存过脏值就当没存 */
  }
  return p;
}

const paper = readPaper(SHELF_PAPER_KEY);
const boardPaper = readPaper(BOARD_PAPER_KEY);

const picked = ref<number[]>([]);
const pickedBoards = ref<number[]>([]);
const downloading = ref(false);
const downloadingBoards = ref(false);

const printText = computed(() =>
  picked.value.length ? `打印选中 ${picked.value.length} 张` : "打印全部标签"
);
const boardPrintText = computed(() =>
  pickedBoards.value.length
    ? `打印选中 ${pickedBoards.value.length} 张`
    : "打印全部标签"
);

/**
 * 打开标签 PDF —— fetch 拿到 blob,在**新标签页里打开**给人看,人自己按浏览器的打印。
 *
 * ## 这个按钮绕了三圈,别再绕回去(2026-08-25)
 *
 * 1. 最早**只是下载**,还在界面上写着「请用系统的 PDF 阅读器打开再打印」,
 *    理由是「用浏览器打会小一号(热敏机 203dpi × Chrome 600dpi 光栅化)」。
 *    🔴 **那个归因是错的** —— 真因是打印机驱动没装对,装对之后浏览器打印就正常。
 * 2. 然后改成**隐藏 iframe 直接弹打印对话框** —— 人根本看不到 PDF 长什么样,
 *    也选不了打印机 / 纸张。用户要的是「点开能看见」。
 * 3. 现在这版:**在新标签页打开 PDF**。
 *
 * 🔴 **新标签页必须先同步开出来,再去 fetch。**
 *    `window.open` 写在 `await` 后面的话,用户手势已经过期 → 被弹窗拦截器拦掉。
 *    所以先 `window.open("")` 占住一个空白页,blob 好了再改它的 location。
 * 🔴 **仍然不能把接口地址交给浏览器直接开** —— 新标签页不带 Authorization 头,
 *    端点挂着登录态依赖,裸开就是 Not authenticated(已踩过两次)。
 *    交给标签页的必须是 fetch 回来的 blob URL。
 * ⚠️ blob URL 不能立刻 revoke —— 那边还没加载完就撤,看到的是一片空白。
 *    跨标签页没有可靠的「那边好了」事件,用宽松延时兜底。
 */
async function openLabelsPdf(
  fetcher: (ids: number[], w: number, h: number) => Promise<Blob>,
  ids: number[],
  n: number,
  paperMM: { w: number; h: number },
  key: string,
  filename: string
) {
  // 🔴 必须在任何 await 之前 —— 见上面那条弹窗拦截器的说明
  const tab = window.open("", "_blank");
  try {
    const blob = await fetcher(ids, paperMM.w, paperMM.h);
    localStorage.setItem(key, JSON.stringify([paperMM.w, paperMM.h]));
    const url = URL.createObjectURL(blob);
    if (tab && !tab.closed) {
      tab.location.href = url;
      ElMessage.success({
        message: `${n} 张标签已在新标签页打开`,
        duration: 3000
      });
    } else {
      // 弹窗被拦 / 人手快关掉了 —— 别把人卡住,退回下载那条
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      ElMessage.warning("新标签页被浏览器拦截，已改为下载");
    }
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (e) {
    tab?.close(); // 生成失败就别留一个空白标签页在那儿
    throw e;
  }
}

async function printLabels() {
  const rows = shelves.value?.rows || [];
  if (!rows.length) return;
  const ids = picked.value.length ? picked.value : [];
  const n = ids.length || rows.length;
  downloading.value = true;
  try {
    await openLabelsPdf(
      fetchShelfLabelsPdf,
      ids,
      n,
      paper,
      SHELF_PAPER_KEY,
      `货架标签-${n}张.pdf`
    );
  } catch (e: any) {
    ElMessage.error(e?.message || "生成失败");
  } finally {
    downloading.value = false;
  }
}

async function printBoardLabels() {
  const rows = boards.value?.rows || [];
  if (!rows.length) return;
  const ids = pickedBoards.value.length ? pickedBoards.value : [];
  const n = ids.length || rows.length;
  downloadingBoards.value = true;
  try {
    await openLabelsPdf(
      fetchBoardLabelsPdf,
      ids,
      n,
      boardPaper,
      BOARD_PAPER_KEY,
      `周转板标签-${n}张.pdf`
    );
  } catch (e: any) {
    ElMessage.error(e?.message || "生成失败");
  } finally {
    downloadingBoards.value = false;
  }
}
</script>

<template>
  <div v-loading="loading" class="loc-page">
    <PageHeader
      title="云仓设置"
      subtitle="收货暂存位 · 质检周转板 · 库存货架 · 组装拉线 · 退货员名录 · 包材与特殊说明名录 · 加急分工"
    >
      <el-button text :loading="loading" @click="reload">刷新</el-button>
    </PageHeader>

    <div class="loc-grid">
      <!-- ======================================================= 暂存位 -->
      <section class="loc-panel">
        <header class="lp-head">
          <div>
            <h3 class="lp-title">收货暂存位</h3>
            <p class="lp-sub">收货后的暂存位置。以名称为标识，无需条码。</p>
          </div>
          <el-button
            v-if="adding.staging === null"
            text
            type="primary"
            @click="openAdd('staging')"
            >＋ 新建</el-button
          >
        </header>

        <div v-if="adding.staging !== null" class="lp-add">
          <el-input
            v-model="adding.staging"
            placeholder="位置名，如 A11"
            maxlength="64"
            autofocus
            @keyup.enter="submitAdd('staging')"
          />
          <el-button
            type="primary"
            :loading="busy"
            @click="submitAdd('staging')"
            >添加</el-button
          >
          <el-button text @click="adding.staging = null">取消</el-button>
        </div>

        <!-- 🔴 「空」和「没查成」是两件事。混成一句「暂无数据」会让人以为仓库里
             真的没有这些位置，然后去新建一个已经存在的。 -->
        <div v-if="staging && !staging.ok" class="lp-broken">
          <b>获取失败</b>（收货数据），不代表暂存位为空。
          <span class="lp-err">{{ staging.error }}</span>
        </div>
        <EmptyState
          v-else-if="staging && !staging.rows.length"
          icon="ph/grid-nine"
          title="暂无暂存位"
          description="收货登记时从此处选择，请先新建"
        />
        <ul v-else-if="staging" class="lp-list">
          <li v-for="row in staging.rows" :key="row.id" class="lp-row">
            <template v-if="editing === `staging:${row.id}`">
              <el-input
                v-model="editingName"
                maxlength="64"
                size="small"
                @keyup.enter="saveEdit('staging', row.id)"
              />
              <el-button
                size="small"
                :loading="busy"
                @click="saveEdit('staging', row.id)"
                >保存</el-button
              >
              <el-button size="small" text @click="editing = null"
                >取消</el-button
              >
            </template>
            <template v-else>
              <span class="lp-name">{{ row.name }}</span>
              <span class="lp-meta">{{
                row.in_use ? `${row.in_use} 个包裹` : "空"
              }}</span>
              <span class="lp-acts">
                <el-button text size="small" @click="startEdit('staging', row)"
                  >改名</el-button
                >
                <el-popconfirm
                  title="从可选名单中删除？历史记录不受影响。"
                  confirm-button-text="删除"
                  cancel-button-text="取消"
                  width="240"
                  @confirm="removeRow('staging', row.id)"
                >
                  <template #reference>
                    <el-button text size="small" class="danger">删除</el-button>
                  </template>
                </el-popconfirm>
              </span>
            </template>
          </li>
        </ul>
        <p class="lp-foot">
          改名与删除<b>仅影响之后的登记</b>：已登记包裹上的位置为当时的名称快照，不随之变更。
        </p>
      </section>

      <!-- ===================================================== 组装拉线 -->
      <section class="loc-panel">
        <header class="lp-head">
          <div>
            <h3 class="lp-title">组装拉线</h3>
            <p class="lp-sub">
              组装人员扫码打开组装单后，开工时从此处选择，<b>必选</b>。
            </p>
          </div>
          <el-button
            v-if="adding.line === null"
            text
            type="primary"
            @click="openAdd('line')"
            >＋ 新建</el-button
          >
        </header>

        <div v-if="adding.line !== null" class="lp-add">
          <el-input
            v-model="adding.line"
            placeholder="拉线名，如 一号线 / A2 线"
            maxlength="64"
            autofocus
            @keyup.enter="submitAdd('line')"
          />
          <el-button type="primary" :loading="busy" @click="submitAdd('line')"
            >添加</el-button
          >
          <el-button text @click="adding.line = null">取消</el-button>
        </div>

        <!-- 🔴 「空」和「没查成」是两件事，同上。 -->
        <div v-if="lines && !lines.ok" class="lp-broken">
          <b>获取失败</b>（组装数据），不代表拉线为空。
          <span class="lp-err">{{ lines.error }}</span>
        </div>
        <!-- 🔴 空态这句话要说清后果：名录一条都没有时，现场那个下拉会**回退成手填**
             （后端也对应地不校验）。不说的话，管理者不知道「不建」等于「回到从前」。 -->
        <EmptyState
          v-else-if="lines && !lines.rows.length"
          icon="ph/flow-arrow"
          title="暂无组装拉线"
          description="未新建时，开工仍为手动填写；新建后仅可从名单中选择"
        />
        <ul v-else-if="lines" class="lp-list">
          <li v-for="row in lines.rows" :key="row.id" class="lp-row">
            <template v-if="editing === `line:${row.id}`">
              <el-input
                v-model="editingName"
                maxlength="64"
                size="small"
                @keyup.enter="saveEdit('line', row.id)"
              />
              <el-button
                size="small"
                :loading="busy"
                @click="saveEdit('line', row.id)"
                >保存</el-button
              >
              <el-button size="small" text @click="editing = null"
                >取消</el-button
              >
            </template>
            <template v-else>
              <span class="lp-name">{{ row.name }}</span>
              <span class="lp-meta">{{
                row.in_use ? `${row.in_use} 块板在组装` : "空闲"
              }}</span>
              <span class="lp-acts">
                <el-button text size="small" @click="startEdit('line', row)"
                  >改名</el-button
                >
                <el-popconfirm
                  title="从可选名单中删除？历史组装记录不受影响。"
                  confirm-button-text="删除"
                  cancel-button-text="取消"
                  width="260"
                  @confirm="removeRow('line', row.id)"
                >
                  <template #reference>
                    <el-button text size="small" class="danger">删除</el-button>
                  </template>
                </el-popconfirm>
              </span>
            </template>
          </li>
        </ul>
        <p class="lp-foot">
          改名与删除<b>仅影响之后的记录</b>：组装记录上的线名为当时的快照，不随之变更。
          有板正在组装的拉线<b>不可删除</b>。
        </p>
      </section>

      <!-- ======================================================= 周转板 -->
      <section class="loc-panel">
        <header class="lp-head">
          <div>
            <h3 class="lp-title">质检周转板</h3>
            <p class="lp-sub">质检装货、组装取货。板号即条码。</p>
          </div>
          <el-button
            v-if="adding.board === null"
            text
            type="primary"
            @click="openAdd('board')"
            >＋ 新建</el-button
          >
        </header>

        <div v-if="adding.board !== null" class="lp-add">
          <el-input
            v-model="adding.board"
            placeholder="板号，如 A04"
            maxlength="64"
            autofocus
            @keyup.enter="submitAdd('board')"
          />
          <el-button type="primary" :loading="busy" @click="submitAdd('board')"
            >添加</el-button
          >
          <el-button text @click="adding.board = null">取消</el-button>
        </div>

        <div v-if="boards && !boards.ok" class="lp-broken">
          <b>获取失败</b>（质检数据），不代表周转板为空。
          <span class="lp-err">{{ boards.error }}</span>
        </div>
        <EmptyState
          v-else-if="boards && !boards.rows.length"
          icon="ph/grid-nine"
          title="暂无周转板"
          description="在「收板」页首件上板时自动创建"
        />
        <template v-else-if="boards">
          <div class="lp-print">
            <span class="pp-paper">
              纸张
              <el-input-number
                v-model="boardPaper.w"
                :min="20"
                :max="300"
                :controls="false"
                size="small"
                class="pp-num"
              />
              ×
              <el-input-number
                v-model="boardPaper.h"
                :min="20"
                :max="300"
                :controls="false"
                size="small"
                class="pp-num"
              />
              mm
            </span>
            <el-button
              type="primary"
              plain
              size="small"
              :loading="downloadingBoards"
              @click="printBoardLabels"
              >{{ boardPrintText }}</el-button
            >
          </div>
          <!-- 🔴 这句不能省(与货架那段同一个理由):有效的不是「换成 PDF」,
               是「用系统阅读器打印」—— 同一个 PDF 用 Chrome 打开再打印一样
               小一号(热敏机 203dpi,Chrome 按 600dpi 光栅化)。 -->
          <el-checkbox-group v-model="pickedBoards">
            <ul class="lp-list">
              <li
                v-for="row in boards.rows"
                :key="row.id"
                class="lp-row board-row"
              >
                <!-- 裸 `:value`、不给 label 也不给插槽 —— 板号就在紧邻那一列 -->
                <el-checkbox
                  :value="row.id"
                  :aria-label="`打印板 ${row.board_no} 标签`"
                />
                <div class="board-row-main">
                  <span class="lp-name mono">{{ row.board_no }}</span>
                  <template v-if="editing === `board:${row.id}`">
                    <el-input
                      v-model="editingName"
                      :aria-label="`周转板 ${row.board_no} 新板号`"
                      maxlength="64"
                      :disabled="busy"
                      @keyup.enter="saveEdit('board', row.id)"
                    />
                    <p class="board-edit-note">
                      板号就是条码，改名后需重打并更换旧标签。
                    </p>
                  </template>
                  <div v-else class="board-row-meta">
                    <StatusBadge
                      :tone="boardStatus(row.status, row.unit_count).tone"
                    >
                      {{ boardStatus(row.status, row.unit_count).label }}
                    </StatusBadge>
                    <span>{{ row.unit_count }} 条质检记录</span>
                  </div>
                </div>
                <div class="board-row-actions">
                  <template v-if="editing === `board:${row.id}`">
                    <el-button
                      class="studio-primary"
                      :loading="busy"
                      :disabled="
                        !editingName.trim() ||
                        editingName.trim() === row.board_no
                      "
                      @click="saveEdit('board', row.id)"
                      >保存板号</el-button
                    >
                    <el-button
                      class="studio-ghost"
                      :disabled="busy"
                      @click="editing = null"
                      >取消</el-button
                    >
                  </template>
                  <template v-else>
                    <el-button
                      text
                      class="board-view"
                      :aria-label="`查看周转板 ${row.board_no}`"
                      :disabled="busy"
                      @click="selectedBoard = row"
                      >查看</el-button
                    >
                    <el-button
                      text
                      class="board-view"
                      :aria-label="`改名周转板 ${row.board_no}`"
                      :disabled="busy"
                      @click="startEdit('board', row)"
                      >改名</el-button
                    >
                    <el-popconfirm
                      :title="`删除周转板「${row.board_no}」？仅删除空闲板名录，历史记录保留。删除后请移除旧标签。`"
                      confirm-button-text="删除周转板"
                      cancel-button-text="取消"
                      width="280"
                      @confirm="removeRow('board', row.id)"
                    >
                      <template #reference>
                        <el-button
                          text
                          class="board-view board-delete"
                          :aria-label="`删除周转板 ${row.board_no}`"
                          :disabled="busy"
                          >删除</el-button
                        >
                      </template>
                    </el-popconfirm>
                  </template>
                </div>
              </li>
            </ul>
          </el-checkbox-group>
        </template>
        <!-- 🔴 这条一定要写出来:板是循环复用的现场码,不是一份稳定台账。
             不说的话主管会把「A01 上有 3 件」当成常态，而它会在入库完成的
             那一刻被后台清空。 -->
        <p class="lp-foot">
          点击「查看」了解板内货物；上板、下板和封板在「收板」页办理。<b>空闲板可改名、删除</b>，有货或流程未完成时不可操作。<b>条码即板号</b>，改名后需重打标签，删除后请移除旧标签；历史记录保留原板号。周转板循环复用，全部入库后自动腾空；数量为当前一轮的质检记录条数，不是商品件数。
        </p>
      </section>

      <!-- ========================================================= 货架 -->
      <section class="loc-panel">
        <header class="lp-head">
          <div>
            <h3 class="lp-title">库存货架</h3>
            <p class="lp-sub">正式库位。条码由系统分配，名称仅为别名。</p>
          </div>
          <el-button
            v-if="adding.shelf === null"
            text
            type="primary"
            @click="openAdd('shelf')"
            >＋ 新建</el-button
          >
        </header>

        <div v-if="adding.shelf !== null" class="lp-add">
          <el-input
            v-model="adding.shelf"
            placeholder="货架名，如 B-12"
            maxlength="64"
            autofocus
            @keyup.enter="submitAdd('shelf')"
          />
          <el-button type="primary" :loading="busy" @click="submitAdd('shelf')"
            >添加</el-button
          >
          <el-button text @click="adding.shelf = null">取消</el-button>
        </div>

        <div v-if="shelves && !shelves.ok" class="lp-broken">
          <b>获取失败</b>（入库数据），不代表货架为空。
          <span class="lp-err">{{ shelves.error }}</span>
        </div>
        <EmptyState
          v-else-if="shelves && !shelves.rows.length"
          icon="ph/grid-nine"
          title="暂无货架"
          description="入库上架时扫描货架条码"
        />
        <template v-else-if="shelves">
          <div class="lp-print">
            <span class="pp-paper">
              纸张
              <el-input-number
                v-model="paper.w"
                :min="20"
                :max="300"
                :controls="false"
                size="small"
                class="pp-num"
              />
              ×
              <el-input-number
                v-model="paper.h"
                :min="20"
                :max="300"
                :controls="false"
                size="small"
                class="pp-num"
              />
              mm
            </span>
            <el-button
              type="primary"
              plain
              size="small"
              :loading="downloading"
              @click="printLabels"
              >{{ printText }}</el-button
            >
          </div>
          <!-- 🔴 这句不能省:有效的不是「换成 PDF」,是「用系统阅读器打印」——
               同一个 PDF 用 Chrome 打开再打印一样小一号(热敏机 203dpi,
               Chrome 按 600dpi 光栅化)。 -->
          <el-checkbox-group v-model="picked">
            <ul class="lp-list">
              <li v-for="row in shelves.rows" :key="row.id" class="lp-row">
                <template v-if="editing === `shelf:${row.id}`">
                  <el-input
                    v-model="editingName"
                    maxlength="64"
                    size="small"
                    @keyup.enter="saveEdit('shelf', row.id)"
                  />
                  <el-button
                    size="small"
                    :loading="busy"
                    @click="saveEdit('shelf', row.id)"
                    >保存</el-button
                  >
                  <el-button size="small" text @click="editing = null"
                    >取消</el-button
                  >
                </template>
                <template v-else>
                  <!-- 裸 `:value`、不给 label 也不给插槽 —— 名字就在紧邻那一列。
                       与入库记录页那个已经跑通的写法一致。 -->
                  <el-checkbox :value="row.id" />
                  <span class="lp-name">{{ row.name }}</span>
                  <span class="lp-meta mono">{{ row.code }}</span>
                  <span class="lp-acts">
                    <el-button
                      text
                      size="small"
                      @click="startEdit('shelf', row)"
                      >改名</el-button
                    >
                    <el-popconfirm
                      :title="
                        row.in_use
                          ? `该货架有 ${row.in_use} 笔入库记录，不可删除。`
                          : '删除该货架？'
                      "
                      confirm-button-text="删除"
                      cancel-button-text="取消"
                      width="240"
                      @confirm="removeRow('shelf', row.id)"
                    >
                      <template #reference>
                        <el-button text size="small" class="danger"
                          >删除</el-button
                        >
                      </template>
                    </el-popconfirm>
                  </span>
                </template>
              </li>
            </ul>
          </el-checkbox-group>
        </template>
        <p class="lp-foot">
          改名<b>无需重印标签</b>：条码不变，入库记录不受影响。货架上有入库记录时不可删除。
        </p>
      </section>

      <!-- ===================================================== 退货员名录 -->
      <section class="loc-panel">
        <header class="lp-head">
          <div>
            <h3 class="lp-title">退货员名录</h3>
            <p class="lp-sub">退货结论落定 / 填码时，按此名单发送飞书卡片。</p>
          </div>
          <el-button
            v-if="!addingHandler"
            text
            type="primary"
            @click="openAddHandler"
            >＋ 添加</el-button
          >
        </header>

        <div v-if="addingHandler" class="lp-add">
          <el-select
            v-model="pickedCandidateId"
            filterable
            remote
            clearable
            :remote-method="searchHandlerCandidates"
            :loading="handlerSearchLoading"
            placeholder="搜索姓名 / 手机号"
            class="w-180"
          >
            <el-option
              v-for="c in handlerCandidates"
              :key="c.user_id"
              :label="c.name"
              :value="c.user_id"
            />
          </el-select>
          <el-button type="primary" :loading="handlerBusy" @click="addHandler"
            >添加</el-button
          >
          <el-button text @click="addingHandler = false">取消</el-button>
        </div>

        <!-- 🔴 「空」和「没查成」是两件事，同上。 -->
        <div v-if="returnHandlers && !returnHandlers.ok" class="lp-broken">
          <b>获取失败</b>，不代表名录为空。
          <span class="lp-err">{{ returnHandlers.error }}</span>
        </div>
        <EmptyState
          v-else-if="returnHandlers && !returnHandlers.rows.length"
          icon="ph/grid-nine"
          title="暂无退货员"
          description="添加后，退货结论落定 / 填码时将向其发送飞书卡片"
        />
        <ul v-else-if="returnHandlers" class="lp-list">
          <li v-for="row in returnHandlers.rows" :key="row.id" class="lp-row">
            <span class="lp-name">{{ row.name }}</span>
            <span class="lp-acts">
              <el-popconfirm
                title="从退货员名单中删除？"
                confirm-button-text="删除"
                cancel-button-text="取消"
                width="220"
                @confirm="removeHandler(row.id)"
              >
                <template #reference>
                  <el-button text size="small" class="danger">删除</el-button>
                </template>
              </el-popconfirm>
            </span>
          </li>
        </ul>
        <p class="lp-foot">
          未绑定飞书映射的人员<b>无法接收通知</b>（静默跳过）。添加时如提示未绑定，请先在飞书映射中补充。
        </p>
      </section>

      <!-- ===================================================== 加急分工 -->
      <section class="loc-panel">
        <header class="lp-head">
          <div>
            <h3 class="lp-title">加急分工</h3>
            <p class="lp-sub">
              设置每条加急时选负责人；对方确认接手，忙不过来可以转交。暂不安排不群发。
            </p>
          </div>
        </header>
        <p class="lp-foot">
          采购加急在全流程追溯中设置；质检工作台“我的加急”可查看接手状态、安排和转交。原固定名单保留历史，不再用于新加急推送。
        </p>
      </section>

      <!-- ======================================================= 包材名录 -->
      <section class="loc-panel">
        <header class="lp-head">
          <div>
            <h3 class="lp-title">包材名录</h3>
            <p class="lp-sub">
              质检录入「样品规格」时从此处选择，精确到<b>具体规格</b>。可多选，每种分别填写用量。
            </p>
          </div>
          <el-button
            v-if="addingPack !== 'material'"
            text
            type="primary"
            @click="openAddPack('material')"
            >＋ 新建</el-button
          >
        </header>

        <div v-if="addingPack === 'material'" class="lp-add wrap">
          <!-- 大类可选已有、也可直接敲一个新的(allow-create)——
               八个大类是导初始数据时定的，以后要开新类不该还得找开发 -->
          <el-select
            v-model="packNewCategory"
            filterable
            allow-create
            default-first-option
            placeholder="大类"
            class="w-140"
          >
            <el-option
              v-for="c in materialCategories"
              :key="c"
              :label="c"
              :value="c"
            />
          </el-select>
          <el-input
            v-model="packNewName"
            placeholder="规格名，如 OPP袋 15（开口）*36+4"
            maxlength="255"
            @keyup.enter="submitAddPack"
          />
          <el-button type="primary" :loading="packBusy" @click="submitAddPack"
            >添加</el-button
          >
          <el-button text @click="addingPack = null">取消</el-button>
        </div>

        <!-- 🔴 「空」和「没查成」是两件事，同上面五张卡。 -->
        <div v-if="packError" class="lp-broken">
          <b>获取失败</b>，不代表名录为空。
          <span class="lp-err">{{ packError }}</span>
        </div>
        <EmptyState
          v-else-if="!hasMaterials"
          icon="ph/package"
          title="暂无包材"
          description="质检录入时从此处选择，请先新建"
        />
        <template v-else>
          <div class="lp-filter">
            <el-select
              v-model="materialCategory"
              clearable
              size="small"
              placeholder="全部大类"
              class="w-140"
            >
              <el-option
                v-for="c in materialCategories"
                :key="c"
                :label="c"
                :value="c"
              />
            </el-select>
            <span class="lp-count">{{ materialCount }} 种规格</span>
          </div>
          <!-- 90 多条规格平铺一屏没法看：按大类分组，列表自己滚 -->
          <div class="lp-scroll">
            <div v-for="g in materialGroups" :key="g.category" class="lp-group">
              <div class="lp-group-head">{{ g.category }}</div>
              <ul class="lp-list">
                <li
                  v-for="row in g.rows"
                  :key="row.id"
                  class="lp-row"
                  :class="{ off: !row.active }"
                >
                  <template v-if="editingPack === row.id">
                    <el-select
                      v-model="editingPackCategory"
                      filterable
                      allow-create
                      default-first-option
                      size="small"
                      class="w-110"
                    >
                      <el-option
                        v-for="c in materialCategories"
                        :key="c"
                        :label="c"
                        :value="c"
                      />
                    </el-select>
                    <el-input
                      v-model="editingPackName"
                      maxlength="255"
                      size="small"
                      @keyup.enter="saveEditPack(row)"
                    />
                    <el-button
                      size="small"
                      :loading="packBusy"
                      @click="saveEditPack(row)"
                      >保存</el-button
                    >
                    <el-button size="small" text @click="editingPack = null"
                      >取消</el-button
                    >
                  </template>
                  <template v-else>
                    <span class="lp-name">{{ row.name }}</span>
                    <span v-if="!row.active" class="tag tone-muted"
                      >已停用</span
                    >
                    <span class="lp-acts">
                      <el-button text size="small" @click="startEditPack(row)"
                        >改名</el-button
                      >
                      <el-button
                        v-if="!row.active"
                        text
                        size="small"
                        @click="togglePackActive(row)"
                        >启用</el-button
                      >
                      <el-popconfirm
                        v-else
                        title="停用后现场不可选择。历史单据保存的是名称快照，不受影响。"
                        confirm-button-text="停用"
                        cancel-button-text="取消"
                        width="280"
                        @confirm="togglePackActive(row)"
                      >
                        <template #reference>
                          <el-button text size="small" class="danger"
                            >停用</el-button
                          >
                        </template>
                      </el-popconfirm>
                    </span>
                  </template>
                </li>
              </ul>
            </div>
          </div>
        </template>
        <!-- 🔴 这句不能省：主管会以为「停用 = 把它从老单子上抹掉」。 -->
        <p class="lp-foot">
          <b>停用仅影响之后能否选择。</b
          >历史单据保存的是名称快照，改名或停用均不影响。名录不提供删除，误停用可再次「启用」。
        </p>
      </section>

      <!-- =================================================== 特殊包装名录 -->
      <section class="loc-panel">
        <header class="lp-head">
          <div>
            <h3 class="lp-title">特殊包装名录</h3>
            <p class="lp-sub">
              质检录入时多选，对应原手填的「特殊组装说明」，印于组装单。
            </p>
          </div>
          <el-button
            v-if="addingPack !== 'special_packing'"
            text
            type="primary"
            @click="openAddPack('special_packing')"
            >＋ 新建</el-button
          >
        </header>

        <div v-if="addingPack === 'special_packing'" class="lp-add">
          <el-input
            v-model="packNewName"
            placeholder="如 真空封边 · 两边"
            maxlength="255"
            @keyup.enter="submitAddPack"
          />
          <el-button type="primary" :loading="packBusy" @click="submitAddPack"
            >添加</el-button
          >
          <el-button text @click="addingPack = null">取消</el-button>
        </div>

        <div v-if="packError" class="lp-broken">
          <b>获取失败</b>，不代表名录为空。
          <span class="lp-err">{{ packError }}</span>
        </div>
        <EmptyState
          v-else-if="!specialPackings.length"
          icon="ph/stack"
          title="暂无特殊包装"
          description="质检录入时从此处选择，请先新建"
        />
        <ul v-else class="lp-list">
          <li
            v-for="row in specialPackings"
            :key="row.id"
            class="lp-row"
            :class="{ off: !row.active }"
          >
            <template v-if="editingPack === row.id">
              <el-input
                v-model="editingPackName"
                maxlength="255"
                size="small"
                @keyup.enter="saveEditPack(row)"
              />
              <el-button
                size="small"
                :loading="packBusy"
                @click="saveEditPack(row)"
                >保存</el-button
              >
              <el-button size="small" text @click="editingPack = null"
                >取消</el-button
              >
            </template>
            <template v-else>
              <span class="lp-name">{{ row.name }}</span>
              <span v-if="!row.active" class="tag tone-muted">已停用</span>
              <span class="lp-acts">
                <el-button text size="small" @click="startEditPack(row)"
                  >改名</el-button
                >
                <el-button
                  v-if="!row.active"
                  text
                  size="small"
                  @click="togglePackActive(row)"
                  >启用</el-button
                >
                <el-popconfirm
                  v-else
                  title="停用后现场不可选择。历史单据保存的是名称快照，不受影响。"
                  confirm-button-text="停用"
                  cancel-button-text="取消"
                  width="280"
                  @confirm="togglePackActive(row)"
                >
                  <template #reference>
                    <el-button text size="small" class="danger">停用</el-button>
                  </template>
                </el-popconfirm>
              </span>
            </template>
          </li>
        </ul>
        <p class="lp-foot">
          <b>停用仅影响之后能否选择。</b
          >历史单据保存的是名称快照，改名或停用均不影响。
        </p>
      </section>

      <!-- =================================================== 特殊情况名录 -->
      <section class="loc-panel">
        <header class="lp-head">
          <div>
            <h3 class="lp-title">特殊情况名录</h3>
            <p class="lp-sub">
              质检录入时多选，记录该批货物的<b>额外作业</b>，印于组装单。
            </p>
          </div>
          <el-button
            v-if="addingPack !== 'special_case'"
            text
            type="primary"
            @click="openAddPack('special_case')"
            >＋ 新建</el-button
          >
        </header>

        <div v-if="addingPack === 'special_case'" class="lp-add">
          <el-input
            v-model="packNewName"
            placeholder="如 衣服查货"
            maxlength="255"
            @keyup.enter="submitAddPack"
          />
          <el-button type="primary" :loading="packBusy" @click="submitAddPack"
            >添加</el-button
          >
          <el-button text @click="addingPack = null">取消</el-button>
        </div>

        <div v-if="packError" class="lp-broken">
          <b>获取失败</b>，不代表名录为空。
          <span class="lp-err">{{ packError }}</span>
        </div>
        <EmptyState
          v-else-if="!specialCases.length"
          icon="ph/warning"
          title="暂无特殊情况"
          description="质检录入时从此处选择，请先新建"
        />
        <ul v-else class="lp-list">
          <li
            v-for="row in specialCases"
            :key="row.id"
            class="lp-row"
            :class="{ off: !row.active }"
          >
            <template v-if="editingPack === row.id">
              <el-input
                v-model="editingPackName"
                maxlength="255"
                size="small"
                @keyup.enter="saveEditPack(row)"
              />
              <el-button
                size="small"
                :loading="packBusy"
                @click="saveEditPack(row)"
                >保存</el-button
              >
              <el-button size="small" text @click="editingPack = null"
                >取消</el-button
              >
            </template>
            <template v-else>
              <span class="lp-name">{{ row.name }}</span>
              <span v-if="!row.active" class="tag tone-muted">已停用</span>
              <span class="lp-acts">
                <el-button text size="small" @click="startEditPack(row)"
                  >改名</el-button
                >
                <el-button
                  v-if="!row.active"
                  text
                  size="small"
                  @click="togglePackActive(row)"
                  >启用</el-button
                >
                <el-popconfirm
                  v-else
                  title="停用后现场不可选择。历史单据保存的是名称快照，不受影响。"
                  confirm-button-text="停用"
                  cancel-button-text="取消"
                  width="280"
                  @confirm="togglePackActive(row)"
                >
                  <template #reference>
                    <el-button text size="small" class="danger">停用</el-button>
                  </template>
                </el-popconfirm>
              </span>
            </template>
          </li>
        </ul>
        <p class="lp-foot">
          <b>停用仅影响之后能否选择。</b
          >历史单据保存的是名称快照，改名或停用均不影响。
        </p>
      </section>
    </div>
    <BoardDetail
      :board-id="selectedBoard?.id ?? null"
      :board-no="selectedBoard?.board_no ?? ''"
      @close="selectedBoard = null"
    />
  </div>
</template>

<style scoped>
.loc-page {
  padding: 16px 20px 32px;
}

/* 桌面三栏、窄屏自然单列 —— 三种位置是并列关系,不该上下堆成一长条 */
.loc-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 16px;
  margin-top: 16px;
}

.loc-panel {
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 16px;
  padding: 16px 16px 12px;
  min-width: 0;
}

.lp-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.lp-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--ink-strong);
}

.lp-sub {
  margin: 4px 0 0;
  font-size: 13.5px;
  color: var(--ink-muted);
  line-height: 1.5;
}

.lp-add {
  display: flex;
  gap: 8px;
  margin-top: 12px;
}

.lp-list {
  margin: 12px 0 0;
  padding: 0;
  list-style: none;
}

/* hairline 列表,不做卡片墙(STYLE.md §3.3) */
.lp-row {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 40px;
  padding: 6px 4px;
  border-bottom: 1px solid var(--line);
}

.lp-row:last-child {
  border-bottom: none;
}

.lp-name {
  flex: 1 1 auto;
  min-width: 0;
  font-size: 14px;
  color: var(--ink-strong);
  overflow-wrap: anywhere;
}

.lp-meta {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  font-size: 13.5px;
  color: var(--ink-muted);
  white-space: nowrap;
}

.lp-acts {
  display: inline-flex;
  gap: 2px;
  white-space: nowrap;
}

.lp-acts.muted {
  font-size: 13px;
  color: var(--ink-muted);
}

.board-row {
  /* el-checkbox-group 的字号和行高均为 0，列表正文需同时恢复。 */
  display: grid;
  grid-template-columns: 24px minmax(0, 1fr);
  font-size: var(--text-reading);
  line-height: 1.6;
}

.board-row-actions {
  display: flex;
  grid-column: 2;
  flex-wrap: wrap;
  gap: 2px;
  justify-content: flex-end;
}

.board-edit-note {
  margin: 8px 0 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.board-row :deep(.el-input__inner) {
  font-size: var(--text-base);
}

.board-row-main {
  flex: 1;
  min-width: 0;
}

.board-row .lp-name {
  font-size: var(--text-reading);
}

.board-row-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.board-view {
  flex: none;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.board-view:hover,
.board-view:focus-visible {
  color: var(--ink-strong);
  background: var(--surface-sunken);
}

.board-delete:hover,
.board-delete:focus-visible {
  color: var(--danger-ink);
  background: var(--danger-bg);
}

.mono {
  font-family: var(--font-mono);
}

.danger {
  color: var(--danger);
}

.tag {
  padding: 1px 7px;
  font-size: 12.5px;
  border-radius: 6px;
  border: 1px solid var(--line);
}

.tone-warn {
  color: var(--warning);
  border-color: var(--warning);
}

.tone-muted {
  color: var(--ink-muted);
}

/* 「没查成」不是空态 —— 用 danger 让人一眼看出这块数据不可信 */
.lp-broken {
  margin-top: 12px;
  padding: 10px 12px;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--danger);
  background: var(--danger-bg, transparent);
  border: 1px solid var(--danger);
  border-radius: 10px;
}

.lp-err {
  display: block;
  margin-top: 4px;
  font-family: var(--font-mono);
  font-size: 12.5px;
  opacity: 0.8;
  overflow-wrap: anywhere;
}

.lp-print {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-top: 12px;
}

.pp-paper {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  font-size: 13.5px;
  color: var(--ink-body);
}

.pp-num {
  width: 62px;
}

/* 退货员名录的选人下拉 —— 宽度口径与 exception-center.vue 的 searchAssignee 一致 */
.w-180 {
  width: 180px;
}

/* ------------------------------------------------ 包材 / 特殊包装 / 特殊情况名录 */

/* 大类下拉:新建行和筛选行共用一个宽度,两处对得齐 */
.w-140 {
  width: 140px;
}

/* 行内改名时的大类下拉 —— 同一行还要塞下输入框和两个按钮,所以更窄 */
.w-110 {
  width: 110px;
}

/* 新建包材是「大类 + 规格名 + 两个按钮」四件,窄栏里必须能换行 */
.lp-add.wrap {
  flex-wrap: wrap;
}

.lp-filter {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-top: 12px;
}

.lp-count {
  font-size: 13.5px;
  color: var(--ink-muted);
}

/* 90 多条规格不能平铺一屏 —— 列表自己滚,卡片高度和旁边几张对得上 */
.lp-scroll {
  max-height: 360px;
  margin-top: 4px;
  overflow-y: auto;
}

.lp-group + .lp-group {
  margin-top: 10px;
}

/* 滚起来时大类要一直看得见,不然滚到中间不知道是哪一类 */
.lp-group-head {
  position: sticky;
  top: 0;
  z-index: 1;
  padding: 6px 4px 4px;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ink-muted);
  background: var(--surface-panel);
  border-bottom: 1px solid var(--line);
}

.lp-group .lp-list {
  margin-top: 0;
}

/* 停用的行灰掉但**留在列表里** —— 名录没有删除,停错了要能看见才点得回来 */
.lp-row.off .lp-name {
  color: var(--ink-muted);
}

.lp-hint,
.lp-foot {
  margin: 8px 0 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--ink-muted);
}

.lp-foot {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid var(--line);
}
</style>
