<script setup lang="ts">
/**
 * 云仓异常台 —— 「队列 + 决策票据」容器(设计 2026-09-17 §4)。
 *
 * 同一个页面服务两种人,后端按身份判 scope:
 *   · all  = 仓库操作台(warehouse_exception key)/ admin:全部异常单,可筛、可新建、可打标签
 *   · mine = 决策人(被指派的运营 / 采购,不需要任何 key):只有指派给我的单
 * 容器只管三件事:拉列表、选中哪一张、新建 / 打标签这两件要在点击手势里 window.open 的事。
 * 看证据、做决定、跟执行都在右边的票据(exception-ticket/ExceptionTicket.vue)里。
 *
 * 🔴 新建对话框与标签打印的代码被 exception-center.contract.test.ts 钉着(带 token 的上传、
 *    fetch+blob 的标签、与手机端逐字一致的词表、并单文案),搬动前先读那份守卫。
 */
import { computed, onMounted, ref, watch } from "vue";
import { usePublicImageDisplay } from "@/composables/usePublicImageDisplay";
import { useRoute } from "vue-router";
import { ElMessage } from "element-plus";
import { useUserStoreHook } from "@/store/modules/user";
import { getToken, formatToken } from "@/utils/auth";
import PageHeader from "@/components/portal/PageHeader.vue";
import { uploadWarehouseImage } from "@/api/purchase-warehouse";
import {
  createException,
  getException,
  listAssigneeOptions,
  listExceptions,
  type ExceptionBrief,
  type ExceptionDetail,
  type OwnerRole
} from "@/api/warehouse-exception";
import ExceptionQueue from "./exception-ticket/ExceptionQueue.vue";
import ExceptionTicket from "./exception-ticket/ExceptionTicket.vue";
import { segmentOf, segmentsFor } from "./exception-ticket/segments";

defineOptions({ name: "PurchaseWarehouseExceptionCenter" });

const props = withDefaults(
  defineProps<{
    embedded?: boolean;
    active?: boolean;
    exceptionId?: number;
  }>(),
  { embedded: false, active: true }
);
const emit = defineEmits<{ (e: "pending-changed"): void }>();

// 复核关闭仅管理员;口径与既有 exceptions.vue 一致
const isAdmin = computed(() =>
  (useUserStoreHook().roles ?? []).includes("admin")
);

// ---------- 列表 / 视图 ----------
const records = ref<ExceptionBrief[]>([]);
const loading = ref(false);
/** 后端判的视图。默认 mine(fail-closed):列表回来之前不摆「新建异常」「打标签」。 */
const scope = ref<"all" | "mine">("mine");
const segment = ref("待决策");
const fSku = ref("");
const fReporter = ref("");
const fOrderSn = ref("");
/** 待退货快捷筛选:命中时后端忽略其它筛选条件,直接回还有退货动作没执行完的单 */
const fPendingReturn = ref(false);

const title = computed(() =>
  scope.value === "all" ? "异常处理台" : "我的异常单"
);
const subtitle = computed(() =>
  scope.value === "all"
    ? "仓库报的全部异常单;决策人在右边做决定"
    : "只有指派给你的单;在右边看证据、做决定"
);

async function load() {
  loading.value = true;
  try {
    const res = await listExceptions({
      sku: fSku.value.trim() || undefined,
      order_sn: fOrderSn.value.trim() || undefined,
      reporter: fReporter.value.trim() || undefined,
      pending_return: fPendingReturn.value ? 1 : undefined
    });
    // 空就是空 —— 不回落假数据。旧异常页那套 fallbackRecords 会在真实异常为 0 时
    // 上屏一批以假乱真的记录(还带一条后端从未写过的 reworked),验收时对不上账。
    const body = ((res as any).data ?? res) as {
      scope?: "all" | "mine";
      records?: ExceptionBrief[];
    };
    records.value = body?.records ?? [];
    if (body?.scope) scope.value = body.scope;
  } catch {
    ElMessage.error("加载异常列表失败");
    records.value = [];
  } finally {
    loading.value = false;
  }
}

function rowsOf(segKey: string) {
  const seg = segmentsFor(scope.value).find(s => s.key === segKey);
  return seg ? records.value.filter(r => seg.statuses.includes(r.status)) : [];
}

// ---------- 选中 / 票据 ----------
const selectedId = ref<number | null>(null);
const detail = ref<ExceptionDetail | null>(null);
const detailLoading = ref(false);

function select(id: number) {
  if (selectedId.value === id && detail.value) return;
  selectedId.value = id;
  detail.value = null;
  void loadDetail(id);
}

async function loadDetail(id: number) {
  detailLoading.value = true;
  try {
    const res = await getException(id);
    if (selectedId.value !== id) return; // 等待期间已经点了别的
    detail.value = ((res as any).data ?? res) as ExceptionDetail;
  } catch (e: any) {
    if (selectedId.value !== id) return;
    detail.value = null;
    // 403 的文案后端已写成人话(「这张异常单不是指派给你的」),原样透出
    ElMessage.error(
      e?.response?.data?.detail || `异常 #${id} 不存在或无权查看`
    );
  } finally {
    if (selectedId.value === id) detailLoading.value = false;
  }
}

/** 没有选中、或选中的那张已不在列表里时,选当前段第一张;当前段空就跳到第一个有单的段。 */
function autoSelect() {
  if (selectedId.value && records.value.some(r => r.id === selectedId.value))
    return;
  let rows = rowsOf(segment.value);
  if (!rows.length) {
    const alt = segmentsFor(scope.value).find(s => rowsOf(s.key).length);
    if (!alt) {
      selectedId.value = null;
      detail.value = null;
      return;
    }
    segment.value = alt.key;
    rows = rowsOf(alt.key);
  }
  select(rows[0].id);
}

function onSegment(key: string) {
  segment.value = key;
  const rows = rowsOf(key);
  if (rows.some(r => r.id === selectedId.value)) return;
  if (rows.length) select(rows[0].id);
  else {
    selectedId.value = null;
    detail.value = null;
  }
}

async function onSearch(p: {
  sku: string;
  order_sn: string;
  reporter: string;
  pending_return: boolean;
}) {
  fSku.value = p.sku;
  fOrderSn.value = p.order_sn;
  fReporter.value = p.reporter;
  fPendingReturn.value = p.pending_return;
  await load();
  autoSelect();
}

/** 票据上做完一个动作:刷列表、刷票据;状态换段了队列跟着跳过去,别让选中的那行凭空消失。 */
async function refresh() {
  emit("pending-changed");
  await load();
  const id = selectedId.value;
  const rec = id ? records.value.find(r => r.id === id) : undefined;
  if (rec && id) {
    segment.value = segmentOf(scope.value, rec.status);
    await loadDetail(id);
  } else if (id && id === linkedId.value) {
    // 历史通知可单独打开未在本次列表中的单据，切回 Tab 不应换成另一单。
    await loadDetail(id);
  } else autoSelect();
}

/** 改指派给了别人:决策人视图下这张单从我的队列里消失,顺位选下一张。 */
async function onOwnerChanged() {
  emit("pending-changed");
  const id = selectedId.value;
  await load();
  if (id && records.value.some(r => r.id === id)) await loadDetail(id);
  else {
    selectedId.value = null;
    detail.value = null;
    autoSelect();
  }
}

// 深链:飞书通知里的「点此处理」带 ?id=,进页面直接把那张单摆在右边
const route = useRoute();
const linkedId = computed(() =>
  props.embedded ? props.exceptionId : Number(route.query.id) || undefined
);
let ready = false;

function openLinked(id: number) {
  const hit = records.value.find(r => r.id === id);
  if (hit) segment.value = segmentOf(scope.value, hit.status);
  select(id);
}

onMounted(async () => {
  await load();
  ready = true;
  const id = linkedId.value;
  if (id && id > 0) {
    openLinked(id); // 被筛选条件挡住 / 已关闭时仍然要能打开;不是我的会 403,票据区报错
  } else autoSelect();
});

watch(linkedId, id => {
  if (ready && id && id > 0) openLinked(id);
});
watch(
  () => props.active,
  active => {
    if (ready && active) void refresh();
  }
);

// ---------- 新建异常(仓库操作台) ----------
// 组装环节的异常本来就该由异常岗手工补录(组装工是临时工,规格 §3 定了不做数据录入);
// 质检和入库将来直接调 POST /exception-center,不走这个表单。
const createOpen = ref(false);
const creating = ref(false);
const SOURCE_LABELS: Record<string, string> = {
  assembly: "组装全检发现",
  qc: "质检抽检发现",
  stock_in: "入库复核差异"
};
/* 毛病类型词表 —— 上面一组必须与手机·质检工作台**逐字一致**。
   🔴 不只是好看:后端撞单合并靠 `exception_type` 字符串比对判断「是不是新毛病」
      (exception_center/service.py merge_or_create_exception),新毛病才累加
      quantity_exception。手机端报「质量不良」、电脑端只能选「破损不良」的话,
      同一批货的同一个毛病会被判成两种,件数凭空翻倍。
   下面一组是电脑端独有的细分,登记人愿意写得更细时用;分组标题把层级关系摆出来,
   免得有人以为「破损不良」和「质量不良」是并列的两回事。 */
const EXC_TYPE_GROUPS = [
  {
    label: "主类型（与手机·质检工作台一致）",
    types: ["少货", "多货", "质量不良", "错货"]
  },
  {
    label: "质量不良 · 细分",
    types: ["破损不良", "尺寸不符", "颜色不符", "有污渍"]
  }
];

const cSource = ref<"qc" | "assembly" | "stock_in">("assembly");
const cSku = ref("");
const cProductName = ref("");
const cOrderSn = ref("");
const cQty = ref(1);
const cType = ref("");
const cDetail = ref("");
const cPhotos = ref<string[]>([]);
const localProductImage = usePublicImageDisplay(() => cPhotos.value);
const photoUploading = ref(false);
/* 这台设备值不值得单摆一个「拍照」入口。
   桌面浏览器一律忽略 <input capture>(HTML Media Capture 规定无捕获设备时回落成
   普通文件选择),办公室台式机上「拍照」和「相册」会是两个一模一样的文件选择框 ——
   而这页的主场景就是台式机。粗指针 ≈ 触屏设备,与手机端 qc-workbench.html
   pickImage() 先弹「拍照 / 从相册选」是同一个意图,只是这里换成静态判断。 */
const canCapture =
  typeof window !== "undefined" &&
  typeof window.matchMedia === "function" &&
  window.matchMedia("(pointer: coarse)").matches;
const cOwnerRole = ref<OwnerRole>("qc");
const cOwnerId = ref<number | undefined>(undefined);
const cOwnerName = ref("");
const assignees = ref<{ user_id: number; name: string }[]>([]);
const assigneeLoading = ref(false);

// 组装异常默认退回质检员(D14);其余默认采购
function onSourceChange() {
  cOwnerRole.value = cSource.value === "assembly" ? "qc" : "purchase";
}

async function searchAssignee(q: string) {
  assigneeLoading.value = true;
  try {
    const res = await listAssigneeOptions(q);
    assignees.value = ((res as any).data ?? res)?.options ?? [];
  } catch {
    assignees.value = [];
  } finally {
    assigneeLoading.value = false;
  }
}

function onAssigneePick(id: number) {
  cOwnerId.value = id;
  cOwnerName.value = assignees.value.find(a => a.user_id === id)?.name ?? "";
}

function openCreate() {
  createOpen.value = true;
  cSource.value = "assembly";
  cSku.value = "";
  cProductName.value = "";
  cOrderSn.value = "";
  cQty.value = 1;
  cType.value = "";
  cDetail.value = "";
  cPhotos.value = [];
  cOwnerRole.value = "qc";
  cOwnerId.value = undefined;
  cOwnerName.value = "";
  searchAssignee("");
}

/* 客户端压缩:长边 ≤1920 / JPEG q0.8 —— 与 H5 各页(receiving / receive / qc /
   qc-workbench)同一口径。手机原图 5–12MB 直传,5G 上行要 10–20s;压到 ~300KB
   只要 0.3s。后端 /upload 还有一层服务端压缩兜底和 20MB 上限,但那是最后一道
   防线,不是省流量的手段。
   任何一步出问题都退回原文件 —— 宁可传大图,不能因为压缩失败传不上去。 */
function compressImage(file: File): Promise<Blob> {
  return new Promise(resolve => {
    if (!file.type?.startsWith("image/")) return resolve(file);
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      try {
        const MAX = 1920;
        let w = img.naturalWidth || img.width;
        let h = img.naturalHeight || img.height;
        if (!w || !h) return resolve(file);
        const k = Math.min(1, MAX / Math.max(w, h));
        w = Math.round(w * k);
        h = Math.round(h * k);
        const cv = document.createElement("canvas");
        cv.width = w;
        cv.height = h;
        cv.getContext("2d")?.drawImage(img, 0, 0, w, h);
        cv.toBlob(
          b => resolve(b && b.size < file.size ? b : file),
          "image/jpeg",
          0.8
        );
      } catch {
        resolve(file);
      }
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      resolve(file);
    };
    img.src = url;
  });
}

/** 照片走仓库模块已有的图床上传端点,不落本地。 */
async function onPickPhoto(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  // 连着选同一张也要能触发 change —— 先清 value,File 对象已经拿在手上了
  input.value = "";
  if (!file || photoUploading.value) return;
  photoUploading.value = true;
  try {
    /* 🔴 必须走 uploadWarehouseImage(axios) 而不是裸 fetch —— 上传端点挂
       OAuth2PasswordBearer,**只认 Authorization 头、不认 cookie**,而 Vue 这边
       没有任何 window.fetch 补丁(H5 靠 auth-helper.js 的 shim,这里没有)。
       原来那句 fetch(..., {credentials:"include"}) 对所有人 401,admin 也一样。
       utils/http 的请求拦截器会自动塞头,顺带处理 token 过期后的 refresh 队列。 */
    const blob = await compressImage(file);
    /* 后端按**扩展名**白名单校验(router.py `_ALLOWED_IMG_EXT`),压完是 JPEG,
       文件名也要跟着改成 .jpg。
       🔴 但只有**真的压出了新 JPEG** 才改名:compressImage 有好几条「原样退回
          原文件」的分支(不是 image/*、解码失败、压完反而更大),Windows 版
          Chrome 打不开 iPhone 的 .heic,走的正是这些分支。给退回来的原始字节
          安一个 .jpg 的名字,进图床后所有浏览器都渲染成裂图 —— 而 `_ALLOWED_IMG_EXT`
          本来就收 .heic/.heif,原名原 type 直接传就行。 */
    const compressed = blob !== file && blob.type === "image/jpeg";
    const named = compressed
      ? new File(
          [blob],
          (file.name || "photo").replace(/\.[^.]+$/, "") + ".jpg",
          { type: "image/jpeg" }
        )
      : file;
    const res = await uploadWarehouseImage(named);
    const d = ((res as any).data ?? res) as { url?: string };
    if (d?.url) cPhotos.value.push(d.url);
    else ElMessage.error("图片上传失败");
  } catch (err: any) {
    ElMessage.error(err?.response?.data?.detail || "图片上传失败");
  } finally {
    photoUploading.value = false;
  }
}

/** 登记结果的返回体 —— 后端 `POST /exception-center` 的契约。 */
type CreateOutcome = {
  id: number;
  existing?: boolean;
  notified?: boolean;
  quantity_merged?: boolean;
  owner_ignored?: boolean;
};

/** 把「后端**真的**做了什么」念出来。
 *
 * 🔴 不许照分支猜。撞单并进老单时有一整支(同类型重试 + 老单已有负责人)是
 *    **一条通知都不发、件数也不加、负责人也不换**的(后端
 *    `service.notify_after_merge` 末行 `return None`),而这里此前无条件写
 *    「已并入异常 #N，已通知负责人」—— 三件事全没发生,还是一条没人会去核对的
 *    绿色成功提示,登记人据此以为人已经通知到、件数已经记上(2026-09-08 复审)。
 *    措辞一律照 `notified` / `quantity_merged` / `owner_ignored` 三个布尔来。
 * 🔴 并单这条**常驻**(duration 0 + 可关闭):提交时为了绕开弹窗拦截器已经先
 *    `window.open` 占了标签页,焦点早切走了,3 秒自动消失的 toast 大概率没人看见 ——
 *    而「这次没建新单」恰恰是最需要被看见的一句。
 */
function announceCreated(d: CreateOutcome, qty: number) {
  if (!d?.existing) {
    ElMessage.success(d?.notified ? "异常已登记，已通知负责人" : "异常已登记");
    return;
  }
  const parts = [`已并入异常 #${d.id}（同一采购单 + SKU 已有未关闭的单）`];
  parts.push(d.notified ? "已通知负责人" : "负责人已在处理中，未重复通知");
  if (!d.quantity_merged)
    parts.push(`本次 ${qty} 件只记进说明，未计入异常总数`);
  if (d.owner_ignored) parts.push("负责人仍是原来那位，本次选的没有覆盖");
  ElMessage({
    type: "warning",
    message: parts.join("；"),
    duration: 0,
    showClose: true
  });
}

async function submitCreate() {
  if (!cSku.value.trim()) return ElMessage.warning("请填写 SKU");
  if (cQty.value < 1) return ElMessage.warning("异常数量必须大于 0");
  if (!cOwnerId.value) return ElMessage.warning("请指定负责人");
  /* 登记完当场打一张贴在异常货上 —— 与手机·质检工作台一致(次品从台面挪走之后
     就没别的标识了,让人再进详情点一次「打标签」等于默认没人打)。
     🔴 window.open 必须同步跑在点击手势里,写在下面的 await 之后会被弹窗拦截器
        静默拦掉;所以先占一个空白标签页。上面的校验分支都已经 return 过了,
        走到这里必然会发出请求,不会白占。 */
  const labelTab = window.open("", "_blank");
  creating.value = true;
  try {
    const res = await createException({
      source_type: cSource.value,
      sku: cSku.value.trim(),
      product_name: cProductName.value.trim() || undefined,
      order_sn: cOrderSn.value.trim() || undefined,
      quantity_exception: cQty.value,
      exception_type: cType.value || undefined,
      exception_detail: cDetail.value.trim() || undefined,
      photos: cPhotos.value,
      owner_role: cOwnerRole.value,
      owner_user_id: cOwnerId.value,
      owner_name: cOwnerName.value
    });
    /* 后端会撞单合并:同一 (采购单, SKU) 还有未关闭的异常单时不新建,而是并进那张。
       `id` 两条分支都是**最终那张单**的号,标签直接打它,不用再查一次。 */
    const d = ((res as any).data ?? res) as CreateOutcome;
    const qty = cQty.value;
    createOpen.value = false;
    await load();
    announceCreated(d, qty);
    if (d?.id) {
      // 刚登记的那张直接摆到右边,登记人能当场核对
      const hit = records.value.find(r => r.id === d.id);
      if (hit) segment.value = segmentOf(scope.value, hit.status);
      select(d.id);
      // 🔴 单已经落库了 —— 标签打不出来只能单独报,不能回头说「登记失败」
      try {
        await openLabelPdf(d.id, 1, labelTab);
      } catch (err: any) {
        ElMessage.warning(`异常已登记，但标签打印失败：${err?.message || ""}`);
      }
    } else if (labelTab && !labelTab.closed) {
      labelTab.close();
    }
  } catch (e: any) {
    if (labelTab && !labelTab.closed) labelTab.close();
    ElMessage.error(e?.response?.data?.detail || "登记失败");
  } finally {
    creating.value = false;
  }
}

// ---------- 补打异常标签(2026-09-02) ----------
// 标签会掉、次品会再分堆,所以除了报异常当场打,异常台也要能补打、能指定份数。
// 🔴 标签是快照:这单后来追加了新毛病 / 件数累加了,贴在货上那张纸不会跟着变 ——
//    补打就是把纸更新到当前状态的唯一手段。

/** 取标签 PDF 并把它开在 `tab` 里。
 *
 * 两个入口共用这一份:票据上的「打标签」和「登记异常」提交后的自动打标签。
 * 失败**往外抛**,由调用方决定怎么报 —— 补打失败就是「标签生成失败」,而登记后
 * 打印失败时单已经落库了,不能说成登记失败。
 *
 * 🔴 必须 fetch + blob,不能 `window.open(url)` 裸开 —— 端点挂着登录态依赖
 *    (OAuth2PasswordBearer,只认 Authorization 头、不认 cookie),裸导航拿不到
 *    token,直接开是 401,与 locations.vue fetchShelfLabelsPdf /
 *    fetchBoardLabelsPdf 同一个坑(2026-08-18 / 08-19 已经踩过两次)。
 * 🔴 `tab` 必须由调用方**在点击手势里同步** window.open 好再传进来:开在 await
 *    之后会被浏览器弹窗拦截器静默拦掉。
 */
async function openLabelPdf(id: number, copies: number, tab: Window | null) {
  try {
    const token = getToken();
    const headers: Record<string, string> = {};
    if (token?.accessToken)
      headers.Authorization = formatToken(token.accessToken);
    const resp = await fetch(
      `/api/purchase-warehouse/exception-center/${id}/label.pdf?copies=${copies}`,
      { headers }
    );
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const blob = await resp.blob();
    const href = URL.createObjectURL(blob);
    if (tab && !tab.closed) {
      tab.location.href = href;
    } else {
      // 弹窗被拦 / 手快关掉了 —— 别把人卡住,退回下载那条
      const a = document.createElement("a");
      a.href = href;
      a.download = `exception-${id}-label.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      ElMessage.warning("新标签页被浏览器拦截了，已改为下载");
    }
    setTimeout(() => URL.revokeObjectURL(href), 60000);
  } catch (e) {
    tab?.close();
    throw e;
  }
}

/** 票据上的「打标签」。份数由票据传来;这里只做夹整数 + 在点击手势里占标签页。 */
async function printLabel(copies: number) {
  const id = selectedId.value;
  if (!id) return;
  // el-input-number 没锁 :precision 时手输小数会拼出 copies=3.5,后端 int 校验 422 —— 先夹整数
  const n = Math.max(1, Math.min(Math.round(Number(copies) || 1), 20));
  /* 🔴 window.open 必须同步跑在点击手势里 —— 写在下面的 await 之后会被浏览器
     弹窗拦截器静默拦掉(locations.vue openLabelsPdf 同一条注释,2026-08-25
     已踩过)。先占一个空白标签页,fetch 拿到 blob 后再把它导航过去。 */
  const tab = window.open("", "_blank");
  try {
    await openLabelPdf(id, n, tab);
  } catch (e: any) {
    ElMessage.error(e?.message || "标签生成失败");
  }
}
</script>

<template>
  <div class="exc-page" :class="{ embedded: props.embedded }">
    <PageHeader v-if="!props.embedded" :title="title" :subtitle="subtitle">
      <el-button v-if="scope === 'all'" type="primary" @click="openCreate"
        >新建异常</el-button
      >
    </PageHeader>

    <div v-else-if="scope === 'all'" class="exc-embedded-actions">
      <el-button type="primary" @click="openCreate">新建异常</el-button>
    </div>

    <div class="exc-grid">
      <ExceptionQueue
        :records="records"
        :selected-id="selectedId"
        :scope="scope"
        :segment="segment"
        :loading="loading"
        @select="select"
        @update:segment="onSegment"
        @search="onSearch"
      />
      <ExceptionTicket
        :detail="detail"
        :loading="detailLoading"
        :scope="scope"
        :is-admin="isAdmin"
        @refresh="refresh"
        @owner-changed="onOwnerChanged"
        @print-label="printLabel"
      />
    </div>

    <!-- ============ 新建异常(仓库操作台) ============ -->
    <el-dialog
      v-model="createOpen"
      title="登记异常"
      :width="560"
      class="exc-create"
    >
      <div class="form">
        <div class="frow">
          <label>发现环节</label>
          <el-select v-model="cSource" class="w-180" @change="onSourceChange">
            <el-option
              v-for="(lbl, key) in SOURCE_LABELS"
              :key="key"
              :label="lbl"
              :value="key"
            />
          </el-select>
        </div>
        <div class="frow">
          <label>SKU</label>
          <el-input v-model="cSku" placeholder="必填" />
        </div>
        <div class="frow">
          <label>品名</label>
          <el-input v-model="cProductName" placeholder="选填" />
        </div>
        <div class="frow">
          <label>采购单</label>
          <el-input v-model="cOrderSn" placeholder="PO… 选填" />
        </div>
        <div class="frow">
          <label>异常数量</label>
          <el-input-number v-model="cQty" :min="1" controls-position="right" />
        </div>
        <div class="frow">
          <label>异常类型</label>
          <el-select v-model="cType" clearable class="w-180">
            <el-option-group
              v-for="g in EXC_TYPE_GROUPS"
              :key="g.label"
              :label="g.label"
            >
              <el-option v-for="t in g.types" :key="t" :label="t" :value="t" />
            </el-option-group>
          </el-select>
        </div>
        <div class="frow">
          <label>说明</label>
          <el-input
            v-model="cDetail"
            type="textarea"
            :rows="2"
            placeholder="不良现象、隔离位置等"
          />
        </div>
        <div class="frow">
          <label>照片</label>
          <!-- 拍照 / 相册**分成两个入口**:裸 accept="image/*" 两端行为不一样 ——
               iOS Safari 弹三选一,而 Android Chrome(13 起)直接调系统照片选择器,
               那里面根本没有相机入口,现场看到的就是「点＋直接进相册」(手机端
               2026-08-19 实机反馈)。拍照那个带 capture="environment",两端都直开
               后置相机;相册那个不带 capture。
               🔴 「拍照」只在**真有摄像头**的设备上摆出来(v-if="canCapture"):
               桌面浏览器一律忽略 capture,两个格子会弹出一模一样的文件选择框,
               而这页的主场景恰恰是办公室台式机 —— 并列摆着两个行为完全相同、
               名字却不一样的入口纯属误导。桌面上那一个直接叫「上传照片」。 -->
          <div class="cphotos">
            <img v-for="(p, i) in cPhotos" :key="i" :src="localProductImage(p, true)" alt="异常照片" />
            <label
              v-if="canCapture"
              class="cphoto-add"
              :class="{ busy: photoUploading }"
            >
              {{ photoUploading ? "上传中" : "拍照" }}
              <input
                type="file"
                accept="image/*"
                capture="environment"
                hidden
                :disabled="photoUploading"
                @change="onPickPhoto"
              />
            </label>
            <label class="cphoto-add" :class="{ busy: photoUploading }">
              {{ photoUploading ? "上传中" : canCapture ? "相册" : "上传照片" }}
              <input
                type="file"
                accept="image/*"
                hidden
                :disabled="photoUploading"
                @change="onPickPhoto"
              />
            </label>
          </div>
        </div>
        <div class="frow">
          <label>负责人</label>
          <el-select
            v-model="cOwnerRole"
            class="w-100"
            @change="cOwnerId = undefined"
          >
            <el-option label="质检" value="qc" />
            <el-option label="采购" value="purchase" />
            <el-option label="运营" value="ops" />
          </el-select>
          <el-select
            v-model="cOwnerId"
            filterable
            remote
            clearable
            :remote-method="searchAssignee"
            :loading="assigneeLoading"
            placeholder="搜姓名"
            class="w-180"
            @change="onAssigneePick"
          >
            <el-option
              v-for="a in assignees"
              :key="a.user_id"
              :label="a.name"
              :value="a.user_id"
            />
          </el-select>
        </div>
        <p v-if="cSource === 'assembly'" class="chint">
          组装全检发现的不良本质是抽检漏网，默认退回<b>该批次质检员</b>复核；他确认是真不良后再改指派给采购或运营。
        </p>
      </div>
      <template #footer>
        <el-button @click="createOpen = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="submitCreate"
          >登记并通知</el-button
        >
      </template>
    </el-dialog>
  </div>
</template>

<style scoped lang="scss">
.exc-page {
  padding-bottom: 24px;
}

.exc-embedded-actions {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 16px;
}

/* 队列 | 票据。队列定宽、票据吃剩下的;窄屏叠成上下 */
.exc-grid {
  display: grid;
  grid-template-columns: minmax(300px, 380px) minmax(0, 1fr);
  gap: 16px;
  align-items: start;
  > :first-child {
    position: sticky;
    top: 8px;
  }
}
@media (max-width: 860px) {
  .exc-grid {
    grid-template-columns: 1fr;
    > :first-child {
      position: static;
    }
  }
}

/* ---- 新建异常对话框 ---- */
.w-100 {
  width: 100px;
}
.w-180 {
  width: 180px;
}
.form {
  padding: 12px;
  background: var(--surface-inset);
  border: 1px solid var(--line);
  border-radius: 12px;
}
.frow {
  display: flex;
  gap: 10px;
  align-items: center;
  margin-bottom: 10px;
  label {
    flex: none;
    width: 76px;
    font-size: 13.5px;
    color: var(--ink-muted);
  }
}
.cphotos {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  img {
    width: 64px;
    height: 64px;
    object-fit: cover;
    border: 1px solid var(--line);
    border-radius: 8px;
  }
}
.cphoto-add {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 64px;
  height: 64px;
  font-size: 13.5px;
  color: var(--ink-muted);
  cursor: pointer;
  border: 1px dashed var(--line-strong);
  border-radius: 8px;
  &:hover {
    color: var(--brand-600);
    border-color: var(--brand-600);
  }
  // 上传期间两个格子一起停用 —— 一次只传一张,免得同一张图被点两遍传两次
  &.busy {
    cursor: progress;
    opacity: 0.6;
    &:hover {
      color: var(--ink-muted);
      border-color: var(--line-strong);
    }
  }
}
.chint {
  padding: 8px 10px;
  margin: 4px 0 0;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-muted);
  background: var(--surface-panel);
  border-radius: 8px;
}
@media (max-width: 720px) {
  .frow {
    flex-wrap: wrap;
    label {
      width: 100%;
    }
  }
}
</style>
