<script setup lang="ts">
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import type { UploadUserFile } from "element-plus";
import { useUserStoreHook } from "@/store/modules/user";
import {
  listSuggestions,
  submitSuggestion,
  fetchSuggestionImage,
  upvoteSuggestion,
  adminUpdateSuggestion,
  adminDeleteSuggestion,
  type Suggestion,
  type SuggestionAttachment,
  type SuggestionStatus
} from "@/api/suggestion";

defineOptions({ name: "Suggestions" });

const CATEGORIES = [
  "产品建议",
  "流程优化",
  "福利关怀",
  "IT与系统",
  "工作环境",
  "其他"
];
const STATUSES: SuggestionStatus[] = ["待处理", "已查看", "已采纳", "已关闭"];
const VOTE_KEY = "sg_voted_ids";

const isAdmin = computed(() => !!useUserStoreHook().roles?.includes("admin"));

const list = ref<Suggestion[]>([]);
const loading = ref(false);

// 提交表单
const form = ref<{ content: string; category: string }>({
  content: "",
  category: ""
});
const submitting = ref(false);
// 待上传的图。auto-upload 关掉,点「匿名提交」时才跟正文一趟 multipart 走 ——
// 访问日志只对 POST /api/suggestions* 抹掉 user=,分两步传会在日志里留下
// 「谁在几秒前传了图」,库里再干净也能跟这条建议对上表。
const pickedFiles = ref<UploadUserFile[]>([]);

// 工具栏:排序 + 筛选(均在前端对已加载列表处理)
const sortBy = ref<"new" | "top">("new");
const filterCategory = ref<string>("");
const filterStatus = ref<string>("");

// 本地已点赞集合 —— 软去重,不在服务端记录投票人(保持完全匿名)
const votedIds = ref<number[]>(readVoted());
function readVoted(): number[] {
  try {
    const v = JSON.parse(localStorage.getItem(VOTE_KEY) || "[]");
    return Array.isArray(v) ? v : [];
  } catch {
    return [];
  }
}
function persistVoted() {
  try {
    localStorage.setItem(VOTE_KEY, JSON.stringify(votedIds.value));
  } catch {
    /* localStorage 不可用时忽略 */
  }
}
const hasVoted = (id: number) => votedIds.value.includes(id);

// 后端时而返回 { data } 时而返回裸数据,统一兼容(对齐 todo 页写法)
function unwrap<T>(res: any): T {
  return (res?.data ?? res) as T;
}

async function load() {
  loading.value = true;
  try {
    const res = await listSuggestions();
    // 整列表要换掉,旧缩略图的 objectURL 先还回去,否则反复刷新只增不减
    dropThumbs();
    list.value = unwrap<Suggestion[]>(res) ?? [];
  } catch {
    ElMessage.error("加载建议失败");
  } finally {
    loading.value = false;
  }
}
onMounted(load);

const visibleList = computed(() => {
  let arr = list.value.slice();
  if (filterCategory.value)
    arr = arr.filter(s => (s.category || "") === filterCategory.value);
  if (filterStatus.value)
    arr = arr.filter(s => s.status === filterStatus.value);
  if (sortBy.value === "top")
    arr.sort((a, b) => b.upvotes - a.upvotes || b.id - a.id);
  else arr.sort((a, b) => b.id - a.id);
  return arr;
});

// ---- 附图 ----
// 回读端点要 JWT,`<img src="/api/…">` 不带 Authorization 必 401,只能取 blob
// 再 createObjectURL。每个 objectURL 都得显式还回去,浏览器不会替你回收。
const rootEl = ref<HTMLElement | null>(null);
const thumbUrls = ref<Record<number, string>>({}); // 附件 id -> objectURL
const viewerUrl = ref("");
const viewerOpen = ref(false);
const shotLoading = ref(false);

// 已经开跑(不是已经跑完)的建议 id。切排序 / 换筛选会重新 observe 同一张卡片,
// 上一轮的 fetch 可能还在飞 —— 只看 thumbUrls 挡不住:那时它还是空的,于是同一张图
// 拉两遍,后到的 objectURL 覆盖先到的,先到的那个**永远没人 revoke**(内存泄漏)。
const loadedSids = new Set<number>();

function dropThumbs() {
  Object.values(thumbUrls.value).forEach(u => URL.revokeObjectURL(u));
  thumbUrls.value = {};
  loadedSids.clear();
}

// 看板一次最多返回 500 条,一进页面就把几百张缩略图全拉下来会把后端拖垮,
// 所以卡片进视口(提前 200px)才去拉它自己那几张。
const shotObserver = new IntersectionObserver(
  entries => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      shotObserver.unobserve(e.target);
      loadThumbs(Number((e.target as HTMLElement).dataset.sid));
    }
  },
  { rootMargin: "200px" }
);

function observeShots() {
  rootEl.value
    ?.querySelectorAll<HTMLElement>(".sg-shots")
    .forEach(el => shotObserver.observe(el));
}
// 排序 / 筛选 / 重新加载都会换掉一批 DOM 节点,渲染完再把观察挂回去
watch(visibleList, () => nextTick(observeShots));

async function loadThumbs(sid: number) {
  const s = list.value.find(x => x.id === sid);
  if (!s || loadedSids.has(sid)) return;
  loadedSids.add(sid);
  for (const a of s.attachments || []) {
    if (thumbUrls.value[a.id]) continue;
    try {
      const blob = unwrap<Blob>(await fetchSuggestionImage(sid, a.id, "thumb"));
      thumbUrls.value[a.id] = URL.createObjectURL(blob);
    } catch {
      /* 单张失败就留个空占位格,不为此弹提示打扰看板 */
    }
  }
}

// 用真实像素比占位,图到之前不让列表跳动;竖版长截图会把整行撑得老高,
// 所以把比例夹在 3:4 ~ 3:2 之间,超出的由 object-fit: cover 裁掉。
function shotRatio(a: SuggestionAttachment): string {
  if (!a.width || !a.height) return "1 / 1";
  return `${Math.min(Math.max(a.width / a.height, 0.75), 1.5).toFixed(3)} / 1`;
}

async function openShot(sid: number, a: SuggestionAttachment) {
  if (shotLoading.value) return;
  shotLoading.value = true;
  try {
    const blob = unwrap<Blob>(await fetchSuggestionImage(sid, a.id, "full"));
    closeShot(); // 上一张的 objectURL 先还掉再换新的
    viewerUrl.value = URL.createObjectURL(blob);
    viewerOpen.value = true;
  } catch {
    ElMessage.error("图片加载失败");
  } finally {
    shotLoading.value = false;
  }
}

function closeShot() {
  viewerOpen.value = false;
  if (viewerUrl.value) {
    URL.revokeObjectURL(viewerUrl.value);
    viewerUrl.value = "";
  }
}

onUnmounted(() => {
  shotObserver.disconnect();
  dropThumbs();
  closeShot();
});

async function submit() {
  const content = form.value.content.trim();
  if (content.length < 5) {
    ElMessage.warning("请至少写 5 个字");
    return;
  }
  submitting.value = true;
  try {
    await submitSuggestion(
      { content, category: form.value.category || null },
      pickedFiles.value.flatMap(f => (f.raw ? [f.raw] : []))
    );
    ElMessage.success("已匿名提交,谢谢你的建议");
    form.value.content = "";
    form.value.category = "";
    pickedFiles.value = [];
    await load();
  } catch (e: any) {
    // 图被后端拒收时 detail 写着具体原因(格式 / 体积 / 张数),吞掉用户会一头雾水
    ElMessage.error(e?.response?.data?.detail || "提交失败,请重试");
  } finally {
    submitting.value = false;
  }
}

async function vote(s: Suggestion) {
  if (hasVoted(s.id)) return;
  // 乐观更新
  votedIds.value.push(s.id);
  persistVoted();
  s.upvotes += 1;
  try {
    const updated = unwrap<Suggestion>(await upvoteSuggestion(s.id));
    if (updated && typeof updated.upvotes === "number")
      s.upvotes = updated.upvotes;
  } catch {
    votedIds.value = votedIds.value.filter(x => x !== s.id);
    persistVoted();
    s.upvotes = Math.max(0, s.upvotes - 1);
    ElMessage.error("点赞失败");
  }
}

// ---- 管理员动作 ----
async function changeStatus(s: Suggestion, status: SuggestionStatus) {
  const prev = s.status;
  s.status = status;
  try {
    await adminUpdateSuggestion(s.id, { status });
  } catch {
    s.status = prev;
    ElMessage.error("更新状态失败");
  }
}

const replyDlg = ref(false);
const replyTarget = ref<Suggestion | null>(null);
const replyText = ref("");
const replySaving = ref(false);

function openReply(s: Suggestion) {
  replyTarget.value = s;
  replyText.value = s.admin_reply || "";
  replyDlg.value = true;
}
async function saveReply() {
  if (!replyTarget.value) return;
  const target = replyTarget.value;
  replySaving.value = true;
  try {
    const updated = unwrap<Suggestion>(
      await adminUpdateSuggestion(target.id, {
        admin_reply: replyText.value.trim()
      })
    );
    const t = list.value.find(x => x.id === target.id);
    if (t && updated) {
      t.admin_reply = updated.admin_reply;
      t.replied_at = updated.replied_at;
      t.status = updated.status;
    }
    ElMessage.success("已保存回复");
    replyDlg.value = false;
  } catch {
    ElMessage.error("保存失败");
  } finally {
    replySaving.value = false;
  }
}

async function remove(s: Suggestion) {
  try {
    await ElMessageBox.confirm(
      "确认删除这条建议?用于清理垃圾或滥用内容,删除后不可恢复。",
      "删除建议",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" }
    );
  } catch {
    return; // 取消
  }
  try {
    await adminDeleteSuggestion(s.id);
    list.value = list.value.filter(x => x.id !== s.id);
    ElMessage.success("已删除");
  } catch {
    ElMessage.error("删除失败");
  }
}

function statusClass(s: string) {
  return (
    (
      {
        待处理: "st-pending",
        已查看: "st-seen",
        已采纳: "st-accepted",
        已关闭: "st-closed"
      } as Record<string, string>
    )[s] || "st-pending"
  );
}

function relativeTime(iso: string): string {
  if (!iso) return "";
  const t = new Date(iso).getTime();
  if (isNaN(t)) return iso.slice(0, 10);
  const diff = Date.now() - t;
  if (diff < 60000) return "刚刚";
  const min = Math.floor(diff / 60000);
  if (min < 60) return `${min} 分钟前`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr} 小时前`;
  const day = Math.floor(hr / 24);
  if (day < 30) return `${day} 天前`;
  const d = new Date(t);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}
</script>

<template>
  <div ref="rootEl" v-loading="loading" class="sg-page">
    <header class="sg-head">
      <h1 class="sg-title">匿名建议</h1>
      <span class="sg-sub">畅所欲言,完全匿名</span>
    </header>

    <!-- 提交器 -->
    <section class="sg-composer">
      <div class="sg-composer-row">
        <el-select
          v-model="form.category"
          placeholder="选择分类(可选)"
          clearable
          class="sg-cat"
        >
          <el-option v-for="c in CATEGORIES" :key="c" :label="c" :value="c" />
        </el-select>
      </div>
      <el-input
        v-model="form.content"
        type="textarea"
        :autosize="{ minRows: 3, maxRows: 8 }"
        maxlength="2000"
        show-word-limit
        resize="none"
        placeholder="写下你的建议或想法…… 提交后系统不会记录你是谁。"
      />

      <div class="sg-shots-pick">
        <el-upload
          v-model:file-list="pickedFiles"
          :auto-upload="false"
          list-type="picture-card"
          multiple
          :limit="9"
          :disabled="submitting"
          accept="image/jpeg,image/png,image/webp"
          :on-exceed="() => ElMessage.warning('最多只能带 9 张图')"
        >
          <span class="sg-pick-plus">+</span>
        </el-upload>
        <p class="sg-shots-tip">
          最多 9 张,仅 jpg / png /
          webp。系统会自动压缩并清除照片里的位置、设备等信息;但<strong
            >截图内容本身不会脱敏</strong
          >
          —— 注意画面里有没有你的姓名、工号或聊天窗口。
        </p>
      </div>

      <div class="sg-composer-foot">
        <span class="sg-anon-hint">完全匿名 · 不记录提交人身份、姓名或 IP</span>
        <el-button type="primary" :loading="submitting" @click="submit">
          匿名提交
        </el-button>
      </div>
    </section>

    <!-- 工具栏 -->
    <div class="sg-toolbar">
      <div class="sg-sort">
        <button
          :class="['sg-seg', { on: sortBy === 'new' }]"
          @click="sortBy = 'new'"
        >
          最新
        </button>
        <button
          :class="['sg-seg', { on: sortBy === 'top' }]"
          @click="sortBy = 'top'"
        >
          最热
        </button>
      </div>
      <div class="sg-filters">
        <el-select
          v-model="filterCategory"
          placeholder="全部分类"
          clearable
          class="sg-fsel"
        >
          <el-option v-for="c in CATEGORIES" :key="c" :label="c" :value="c" />
        </el-select>
        <el-select
          v-model="filterStatus"
          placeholder="全部状态"
          clearable
          class="sg-fsel"
        >
          <el-option v-for="s in STATUSES" :key="s" :label="s" :value="s" />
        </el-select>
      </div>
      <span class="sg-count">{{ visibleList.length }} 条</span>
    </div>

    <!-- 空态 -->
    <div v-if="!loading && visibleList.length === 0" class="sg-empty">
      还没有建议,来提第一条吧。
    </div>

    <!-- 看板 -->
    <div class="sg-list">
      <article v-for="s in visibleList" :key="s.id" class="sg-card">
        <header class="sg-card-head">
          <span v-if="s.category" class="sg-chip">{{ s.category }}</span>
          <span :class="['sg-status', statusClass(s.status)]">{{
            s.status
          }}</span>
          <span class="sg-time mono">{{ relativeTime(s.created_at) }}</span>
          <button v-if="isAdmin" class="sg-del" title="删除" @click="remove(s)">
            删除
          </button>
        </header>

        <p class="sg-content">{{ s.content }}</p>

        <div v-if="s.attachments?.length" :data-sid="s.id" class="sg-shots">
          <button
            v-for="a in s.attachments"
            :key="a.id"
            class="sg-shot"
            :style="{ aspectRatio: shotRatio(a) }"
            title="点击查看大图"
            @click="openShot(s.id, a)"
          >
            <img v-if="thumbUrls[a.id]" :src="thumbUrls[a.id]" alt="建议附图" />
          </button>
        </div>

        <div v-if="s.admin_reply" class="sg-reply">
          <div class="sg-reply-label">官方回复</div>
          <p class="sg-reply-text">{{ s.admin_reply }}</p>
        </div>

        <footer class="sg-card-foot">
          <button
            :class="['sg-vote', { voted: hasVoted(s.id) }]"
            :title="hasVoted(s.id) ? '你已点过赞' : '点赞'"
            @click="vote(s)"
          >
            <i class="sg-caret" />
            <span class="mono">{{ s.upvotes }}</span>
          </button>

          <div v-if="isAdmin" class="sg-admin">
            <el-select
              :model-value="s.status"
              class="sg-status-sel"
              @change="v => changeStatus(s, v)"
            >
              <el-option
                v-for="st in STATUSES"
                :key="st"
                :label="st"
                :value="st"
              />
            </el-select>
            <el-button link type="primary" @click="openReply(s)">
              {{ s.admin_reply ? "编辑回复" : "回复" }}
            </el-button>
          </div>
        </footer>
      </article>
    </div>

    <!-- 回复弹窗 -->
    <el-dialog
      v-model="replyDlg"
      title="官方回复"
      width="520px"
      :close-on-click-modal="false"
      destroy-on-close
    >
      <el-input
        v-model="replyText"
        type="textarea"
        :autosize="{ minRows: 3, maxRows: 8 }"
        maxlength="2000"
        show-word-limit
        resize="none"
        placeholder="写一条公开回复,所有人可见。留空并保存可清除回复。"
      />
      <template #footer>
        <el-button @click="replyDlg = false">取消</el-button>
        <el-button type="primary" :loading="replySaving" @click="saveReply">
          保存
        </el-button>
      </template>
    </el-dialog>

    <!-- 大图查看器 · 单根节点要求,放在页面根 div 内 -->
    <el-image-viewer
      v-if="viewerOpen"
      :url-list="[viewerUrl]"
      teleported
      hide-on-click-modal
      @close="closeShot"
    />
  </div>
</template>

<style scoped lang="scss">
.sg-page {
  padding: 0 48px 64px;
  max-width: 920px;
  margin: 0 auto;
  min-height: 100%;
}

/* 路由页根节点会被框架额外挂上全局 .main-content(width/max-width: calc(100% - 48px)),
   与本页的 920 居中落在同一元素、同等优先级 → 会随样式加载顺序在「居中/全宽」间翻转。
   用 .sg-page.main-content 提一级优先级,确定性固定为原设计的居中窄列(仅作用本页)。 */
.sg-page.main-content {
  width: auto;
  max-width: 920px;
  margin: 16px auto 24px;
}

.mono {
  font-family: var(--font-mono);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

/* 轻量页内标题(非退役的 .page-head:无竖条 / 无大面积背景 / 不 sticky)*/
.sg-head {
  display: flex;
  align-items: baseline;
  gap: 12px;
  padding: 4px 0 16px;
}
.sg-title {
  margin: 0;
  font-family: var(--font-sans);
  font-size: 17px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--ink-strong);
}
.sg-sub {
  font-size: 13px;
  color: var(--ink-muted);
}

/* 提交器 */
.sg-composer {
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 14px;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-bottom: 20px;
}
.sg-cat {
  width: 220px;
  max-width: 100%;
}
.sg-composer-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.sg-anon-hint {
  font-size: 13px;
  color: var(--ink-muted);
}

/* 图片选择器 —— el-upload 的 picture-card 默认 148px 方块,门户这边收到 96px */
.sg-shots-pick {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.sg-shots-pick :deep(.el-upload--picture-card),
.sg-shots-pick :deep(.el-upload-list--picture-card .el-upload-list__item) {
  width: 96px;
  height: 96px;
  border-radius: 8px;
}
.sg-shots-pick :deep(.el-upload--picture-card) {
  border: 1px dashed var(--line);
  background: var(--surface-sunken);
}
.sg-pick-plus {
  font-size: 22px;
  color: var(--ink-faint);
}
.sg-shots-tip {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-muted);
}
.sg-shots-tip strong {
  font-weight: 600;
  color: var(--ink-body);
}

/* 工具栏 */
.sg-toolbar {
  display: flex;
  align-items: center;
  gap: 16px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}
.sg-sort {
  display: inline-flex;
  border: 1px solid var(--line);
  border-radius: 8px;
  overflow: hidden;
}
.sg-seg {
  appearance: none;
  border: 0;
  background: var(--surface-panel);
  color: var(--ink-body);
  font-family: var(--font-sans);
  font-size: 13px;
  padding: 6px 14px;
  cursor: pointer;
}
.sg-seg + .sg-seg {
  border-left: 1px solid var(--line);
}
.sg-seg.on {
  background: var(--brand-600);
  color: var(--ink-0); /* 始终为白:暗黑下 --ink-0 不翻转,蓝底白字两模式都可读 */
}
.sg-filters {
  display: flex;
  gap: 8px;
}
.sg-fsel {
  width: 130px;
}
.sg-count {
  margin-left: auto;
  font-size: 13px;
  color: var(--ink-muted);
}

/* 空态 */
.sg-empty {
  text-align: center;
  color: var(--ink-muted);
  padding: 48px 0;
  font-size: 14px;
}

/* 列表 */
.sg-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.sg-card {
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 14px;
  padding: 14px 16px;
}
.sg-card-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
}
.sg-chip {
  font-size: 12px;
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 10%, transparent);
  border-radius: 6px;
  padding: 2px 8px;
}
.sg-status {
  font-size: 12px;
  border-radius: 6px;
  padding: 2px 8px;
}
.st-pending {
  color: var(--ink-muted);
  background: var(--surface-sunken);
}
.st-seen {
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 10%, transparent);
}
.st-accepted {
  color: var(--success);
  background: color-mix(in srgb, var(--success) 12%, transparent);
}
.st-closed {
  color: var(--ink-faint);
  background: var(--surface-sunken);
}
.sg-time {
  font-size: 12px;
  color: var(--ink-faint);
}
.sg-del {
  margin-left: auto;
  appearance: none;
  border: 0;
  background: none;
  color: var(--ink-faint);
  font-size: 13px;
  cursor: pointer;
}
.sg-del:hover {
  color: var(--danger);
}

.sg-content {
  margin: 0;
  font-size: 14.5px;
  line-height: 1.6;
  color: var(--ink-strong);
  white-space: pre-wrap;
  word-break: break-word;
}

/* 附图缩略图网格 */
.sg-shots {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(112px, 1fr));
  gap: 8px;
  margin-top: 12px;
}
.sg-shot {
  appearance: none;
  padding: 0;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-sunken);
  overflow: hidden;
  cursor: zoom-in;
  transition:
    border-color 0.15s,
    opacity 0.15s;
}
.sg-shot:hover {
  border-color: var(--brand-600);
  opacity: 0.92;
}
.sg-shot img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.sg-reply {
  margin-top: 12px;
  padding: 10px 12px;
  border-left: 3px solid var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 5%, transparent);
  border-radius: 0 8px 8px 0;
}
.sg-reply-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--brand-600);
  margin-bottom: 4px;
}
.sg-reply-text {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-body);
  white-space: pre-wrap;
  word-break: break-word;
}

.sg-card-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 12px;
}
.sg-vote {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  appearance: none;
  border: 1px solid var(--line);
  background: var(--surface-panel);
  color: var(--ink-body);
  border-radius: 8px;
  padding: 5px 12px;
  font-size: 13px;
  cursor: pointer;
  transition:
    border-color 0.15s,
    color 0.15s,
    background 0.15s;
}
.sg-vote:hover {
  border-color: var(--brand-600);
  color: var(--brand-600);
}
.sg-vote.voted {
  border-color: var(--brand-600);
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 8%, transparent);
  cursor: default;
}
.sg-caret {
  width: 0;
  height: 0;
  border-left: 5px solid transparent;
  border-right: 5px solid transparent;
  border-bottom: 7px solid currentColor;
}
.sg-admin {
  display: flex;
  align-items: center;
  gap: 8px;
}
.sg-status-sel {
  width: 110px;
}

@media (max-width: 768px) {
  .sg-page {
    padding: 0 16px 48px;
  }
  .sg-cat {
    width: 100%;
  }
  /* 窄屏收成 3 列,再多就小到看不出是什么图了 */
  .sg-shots {
    grid-template-columns: repeat(3, 1fr);
  }
}
</style>
