<script setup lang="ts">
/**
 * 套图直出历史详情抽屉 —— MegaHistoryDetailDrawer 的 draw-dev 版(独立组件)。
 *
 * 外壳(el-drawer / head / title / meta / 输入图 / 删除 footer)照搬 mega 抽屉,
 * 正文换成 draw-dev 内容:风格 chips → 模型识别 → 竞品洞察(有则展示)→ N 张产出图
 * gallery(逐张鉴权拉 blob)→ N 段角色 prompt(只读 + 复制)。无 regenerate。数量随上游可变(默认 9)。
 *
 * v-model:open 控制显示。row 为 null 时不渲染内容。
 */
import {
  reactive,
  ref,
  watch,
  computed,
  onMounted,
  onBeforeUnmount
} from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import type { DrawDevHistoryRow } from "@/api/prompt-gen";
import {
  loadDrawDevImageBlob,
  loadDrawDevOutputBlob,
  deleteDrawDevHistory,
  editDrawDevImage,
  drawDevRoleLabel as roleLabel,
  blobUrlToBase64,
  base64ToBlobUrl
} from "@/api/prompt-gen";
import { useClipboard } from "@/composables/useClipboard";
import ResultPanel from "./ResultPanel.vue";
import ImageLightbox from "./ImageLightbox.vue";
import VNextHistoryReviewPanel from "./VNextHistoryReviewPanel.vue";

const props = defineProps<{
  open: boolean;
  row: DrawDevHistoryRow | null;
  currentUserId: number;
  isAdmin: boolean;
}>();
const emit = defineEmits<{
  "update:open": [v: boolean];
  deleted: [id: number];
  updated: [row: DrawDevHistoryRow];
}>();

const { copy } = useClipboard();

const inputUrls = ref<Record<string, string>>({});
let inputObjectUrls: string[] = [];
let inputLoadVersion = 0;
/** 产出图 blob:role → object URL */
type OutShot = {
  loading: boolean;
  blobUrl: string | null;
  error: string | null;
};
const shots = reactive<Record<string, OutShot>>({});
let shotUrls: string[] = [];
let shotLoadVersion = 0;

/** 灯箱(点图放大) */
const lightboxOpen = ref(false);
const lightboxIndex = ref(0);
const viewportWidth = ref(1200);
const drawerSize = computed(() =>
  viewportWidth.value <= 900 ? "100%" : "56%"
);

function updateViewportWidth() {
  viewportWidth.value = window.innerWidth;
}

onMounted(() => {
  updateViewportWidth();
  window.addEventListener("resize", updateViewportWidth);
});
onBeforeUnmount(() => {
  window.removeEventListener("resize", updateViewportWidth);
  clearInputUrls();
  clearShots();
});

function clearInputUrls() {
  inputLoadVersion += 1;
  for (const u of inputObjectUrls) {
    try {
      URL.revokeObjectURL(u);
    } catch {
      /* ignore */
    }
  }
  inputObjectUrls = [];
  inputUrls.value = {};
}

function clearShots() {
  shotLoadVersion += 1;
  for (const u of shotUrls) {
    try {
      URL.revokeObjectURL(u);
    } catch {
      /* ignore */
    }
  }
  shotUrls = [];
  for (const k of Object.keys(shots)) delete shots[k];
}

async function loadInputs(row: DrawDevHistoryRow) {
  clearInputUrls();
  const version = inputLoadVersion;
  for (const im of inputImages.value) {
    try {
      const blob = await loadDrawDevImageBlob(row.id, im.slot);
      if (
        version !== inputLoadVersion ||
        !props.open ||
        props.row?.id !== row.id
      )
        return;
      const url = URL.createObjectURL(blob);
      inputObjectUrls.push(url);
      inputUrls.value = { ...inputUrls.value, [im.slot]: url };
    } catch {
      /* leave empty */
    }
  }
}

function loadShots(row: DrawDevHistoryRow) {
  clearShots();
  const version = shotLoadVersion;
  for (const im of row.images || []) {
    if (im.ok) {
      shots[im.role] = { loading: true, blobUrl: null, error: null };
      loadDrawDevOutputBlob(row.id, im.role)
        .then(blob => {
          if (
            version !== shotLoadVersion ||
            !props.open ||
            props.row?.id !== row.id
          )
            return;
          const u = URL.createObjectURL(blob);
          shotUrls.push(u);
          shots[im.role].blobUrl = u;
          shots[im.role].loading = false;
        })
        .catch(() => {
          if (
            version === shotLoadVersion &&
            props.open &&
            props.row?.id === row.id
          ) {
            shots[im.role].loading = false;
            shots[im.role].error = "图片加载失败";
          }
        });
    } else {
      shots[im.role] = {
        loading: false,
        blobUrl: null,
        error: im.error || "未出图"
      };
    }
  }
}

function loadAll(row: DrawDevHistoryRow) {
  loadInputs(row);
  loadShots(row);
}

watch(
  () => props.row?.id,
  id => {
    if (id != null && props.open && props.row) loadAll(props.row);
  }
);
watch(
  () => props.open,
  o => {
    if (o && props.row?.id != null) loadAll(props.row);
    if (!o) {
      clearInputUrls();
      clearShots();
    }
  }
);

const canDelete = computed(() => {
  if (!props.row) return false;
  return props.isAdmin || props.row.uploader_id === props.currentUserId;
});
const isVNext = computed(() => props.row?.input_snapshot?.workflow === "vnext");

function onVNextUpdated(row: DrawDevHistoryRow) {
  emit("updated", row);
  loadShots(row);
}

const inputImages = computed(() => {
  const row = props.row;
  if (!row) return [];
  const snapImages = row.input_snapshot?.images;
  if (snapImages?.length) return snapImages;
  if (row.input_images?.length) return row.input_images;
  return [
    {
      slot: "primary",
      filename: row.image_filename,
      path: "",
      size: row.image_size_bytes,
      hint: ""
    }
  ];
});

const inputSnapshot = computed(() => {
  const row = props.row;
  if (!row) {
    return {
      product_name: "",
      dimensions: "",
      competitor_url: null as string | null
    };
  }
  return {
    product_name: row.input_snapshot?.product_name || row.product_name,
    dimensions: row.input_snapshot?.dimensions || row.dimensions || "",
    competitor_url:
      row.input_snapshot?.competitor_url ?? row.competitor_url ?? null
  };
});

/** 按 prompts 顺序展示(稳定),用 role 关联产出图 */
const orderedRoles = computed(() => {
  const r = props.row;
  if (!r) return [];
  if (r.prompts && r.prompts.length) return r.prompts.map(p => p.role);
  return (r.images || []).map(im => im.role);
});
function promptOf(role: string): string {
  return props.row?.prompts?.find(p => p.role === role)?.prompt_en || "";
}

/** 已加载产出图 — 灯箱 / 下载整套 用,按展示顺序 */
const loadedShots = computed(() =>
  orderedRoles.value
    .filter(role => !!shots[role]?.blobUrl)
    .map(role => ({
      role,
      label: roleLabel(role),
      url: shots[role].blobUrl as string,
      prompt: promptOf(role)
    }))
);
function openLightbox(role: string) {
  const i = loadedShots.value.findIndex(s => s.role === role);
  if (i >= 0) {
    lightboxIndex.value = i;
    lightboxOpen.value = true;
  }
}
function downloadAll() {
  loadedShots.value.forEach((s, i) => {
    setTimeout(() => {
      const a = document.createElement("a");
      a.href = s.url;
      a.download = `${s.role}.png`;
      document.body.appendChild(a);
      a.click();
      a.remove();
    }, i * 220);
  });
}

/** 每张图重绘中标记(按 role,可并发;灯箱 / gallery 据此显示进度)*/
const regenning = reactive<Record<string, boolean>>({});
const busyRoles = computed(() =>
  Object.keys(regenning).filter(r => regenning[r])
);

/** 灯箱里「涂蒙版 + 改提示词」重绘单张 → 调 /draw-dev/edit(覆盖落库),后台进行不阻塞浏览 */
async function onRegenerate(p: {
  role: string;
  prompt: string;
  mask: string | null;
  quality: string;
}) {
  const slot = shots[p.role];
  const row = props.row;
  if (!slot?.blobUrl || !row || isVNext.value || regenning[p.role]) return;
  regenning[p.role] = true;
  ElMessage.info(
    `已提交「${roleLabel(p.role)}」重绘,约 30 秒–2 分钟,可继续看别的图,完成自动更新`
  );
  try {
    const imgB64 = await blobUrlToBase64(slot.blobUrl);
    const resp: any = await editDrawDevImage({
      image: { base64: imgB64, filename: `${p.role}.png` },
      prompt: p.prompt,
      mask: p.mask ? { base64: p.mask, filename: "mask.png" } : undefined,
      quality: p.quality,
      history_id: row.id,
      role: p.role
    });
    const data = resp?.data ?? resp;
    const b64 = data?.image_b64;
    if (b64) {
      const newUrl = base64ToBlobUrl(b64);
      shotUrls.push(newUrl);
      if (slot.blobUrl) {
        try {
          URL.revokeObjectURL(slot.blobUrl);
        } catch {
          /* ignore */
        }
      }
      slot.blobUrl = newUrl;
      slot.error = null;
      const pr = row.prompts?.find(x => x.role === p.role);
      if (pr) pr.prompt_en = p.prompt;
      ElMessage.success(`「${roleLabel(p.role)}」已重绘完成`);
    } else {
      ElMessage.error("重绘未返回图片");
    }
  } catch (e: any) {
    const detail = e?.response?.data?.detail ?? e?.response?.data;
    ElMessage.error(
      detail?.message || detail?.user_hint || e?.message || "重绘失败,请重试"
    );
  } finally {
    delete regenning[p.role];
  }
}

function fmtDate(s: string): string {
  const d = new Date(s);
  if (isNaN(d.getTime())) return s;
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

const metaChips = computed(() => {
  const m = props.row?.metadata;
  if (!m) return [];
  return [
    { k: "PALETTE", v: m.palette_hint },
    { k: "LIGHTING", v: m.lighting_hint },
    { k: "MATERIAL", v: m.material_hint },
    { k: "STYLE", v: m.style_anchor }
  ].filter(c => !!(c.v && c.v.trim()));
});

const competitorText = computed(
  () =>
    props.row?.competitor_insights_cn || props.row?.competitor_insights || ""
);
const hasCompetitor = computed(
  () => !!(props.row?.competitor_url || competitorText.value)
);

function copyPrompt(role: string) {
  const t = promptOf(role);
  if (t) copy(t, `已复制「${roleLabel(role)}」提示词`);
}

async function doDelete() {
  if (!props.row) return;
  try {
    await ElMessageBox.confirm(
      `确定删除「${props.row.product_name}」?\n输入图与全部产出图也会一并清理。`,
      "删除确认",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" }
    );
  } catch {
    return;
  }
  try {
    await deleteDrawDevHistory(props.row.id);
    ElMessage.success("已删除");
    emit("deleted", props.row.id);
    emit("update:open", false);
  } catch {
    ElMessage.error("删除失败");
  }
}
</script>

<template>
  <el-drawer
    :model-value="open"
    direction="rtl"
    :size="drawerSize"
    :with-header="false"
    :destroy-on-close="false"
    @update:model-value="$emit('update:open', $event)"
  >
    <div v-if="row" class="dd">
      <header class="dd-head">
        <div class="dd-eyebrow mono">DRAW-DEV HISTORY · 套图直出历史</div>
        <button class="dd-x" title="关闭" @click="$emit('update:open', false)">
          ✕
        </button>
      </header>

      <div class="dd-title">{{ row.product_name }}</div>
      <div
        v-if="row.metadata && row.metadata.product_name_en"
        class="dd-title-en"
      >
        {{ row.metadata.product_name_en }}
      </div>

      <div class="dd-meta">
        <span class="dd-meta-item mono"
          ><i>UPLOAD</i><b>{{ row.uploader_name || "—" }}</b></span
        >
        <span class="dd-meta-item mono"
          ><i>TIME</i><b>{{ fmtDate(row.created_at) }}</b></span
        >
        <span class="dd-meta-item mono"
          ><i>IMAGES</i
          ><b
            >{{ row.images_ok }}/{{ row.images_total || row.images.length }}</b
          ></span
        >
        <span class="dd-meta-item mono"
          ><i>LATENCY</i><b>{{ row.latency_ms }} ms</b></span
        >
        <span v-if="row.dimensions" class="dd-meta-item mono"
          ><i>DIMENSIONS</i><b>{{ row.dimensions }}</b></span
        >
      </div>

      <section class="ddi-sec">
        <header class="ddi-head">
          <span class="ddg-eyebrow mono">ORIGINAL INPUT · 原始输入</span>
          <span class="ddi-hint">主图用于识别,参考图用于最终生图</span>
        </header>
        <div class="ddi-origin">
          <span class="ddi-origin-item">
            <i class="mono">PRODUCT</i>
            <b>{{ inputSnapshot.product_name || "—" }}</b>
          </span>
          <span class="ddi-origin-item">
            <i class="mono">DIMENSIONS</i>
            <b>{{ inputSnapshot.dimensions || "—" }}</b>
          </span>
          <a
            v-if="inputSnapshot.competitor_url"
            class="ddi-origin-item is-link"
            :href="inputSnapshot.competitor_url"
            target="_blank"
            rel="noreferrer"
          >
            <i class="mono">COMPETITOR</i>
            <b>{{ inputSnapshot.competitor_url }}</b>
          </a>
          <span v-else class="ddi-origin-item">
            <i class="mono">COMPETITOR</i>
            <b>—</b>
          </span>
        </div>
        <div class="ddi-subhead">
          <span class="ddg-eyebrow mono"
            >INPUTS · 输入图({{ inputImages.length }})</span
          >
        </div>
        <div class="ddi-grid">
          <figure
            v-for="(im, idx) in inputImages"
            :key="im.slot"
            class="ddi-card"
          >
            <div class="ddi-frame">
              <img
                v-if="inputUrls[im.slot]"
                :src="inputUrls[im.slot]"
                :alt="im.filename || row.product_name"
                class="ddi-img"
              />
              <div v-else class="dd-img-loading mono">载入输入图中…</div>
              <span class="ddi-role">{{
                idx === 0 ? "主图" : `参考 ${idx}`
              }}</span>
            </div>
            <figcaption class="ddi-meta">
              <span class="ddi-name mono">{{ im.filename || "—" }}</span>
              <span class="ddi-size mono">{{ im.size }} B</span>
            </figcaption>
            <p class="ddi-note" :class="{ muted: !im.hint }">
              {{ im.hint || "未填写图片说明" }}
            </p>
          </figure>
        </div>
      </section>

      <!-- 风格 chips -->
      <div v-if="metaChips.length" class="ddm-meta">
        <span class="ddm-meta-eyebrow mono"
          >STYLE ANCHORS · composer 选定风格</span
        >
        <div class="ddm-chips">
          <span v-for="c in metaChips" :key="c.k" class="ddm-chip">
            <span class="ddm-chip-k mono">{{ c.k }}</span>
            <span class="ddm-chip-v">{{ c.v }}</span>
          </span>
        </div>
      </div>

      <!-- 模型识别 -->
      <ResultPanel
        eyebrow="模型识别 · ANALYSIS"
        :text="row.analysis_cn || row.analysis_en"
        :empty="!row.analysis_cn && !row.analysis_en"
        empty-hint="分析那段未返回"
      />

      <!-- 竞品洞察(紧跟模型识别下方)-->
      <ResultPanel
        v-if="hasCompetitor"
        eyebrow="竞品洞察 · COMPETITOR"
        :text="competitorText"
        :empty="!competitorText"
        empty-hint="未抓到竞品文字(已降级,不影响出图)"
      />

      <VNextHistoryReviewPanel
        v-if="isVNext && open"
        :history-id="row.id"
        :can-edit="canDelete"
        @updated="onVNextUpdated"
      />

      <!-- 产出图 gallery -->
      <section class="ddg-sec">
        <header class="ddg-head">
          <span class="ddg-eyebrow mono"
            >IMAGES · 产出图({{ row.images_ok }}/{{
              row.images_total || row.images.length
            }})</span
          >
          <span class="ddg-head-spacer" />
          <button
            class="ddg-dlall mono"
            type="button"
            :disabled="loadedShots.length === 0"
            title="逐张触发下载;浏览器可能提示「允许下载多个文件」"
            @click="downloadAll"
          >
            ⤓ 下载整套图<template v-if="loadedShots.length"
              >({{ loadedShots.length }})</template
            >
          </button>
        </header>
        <div class="ddg">
          <figure
            v-for="(role, i) in orderedRoles"
            :key="role"
            class="ddg-shot"
            :data-state="
              shots[role]?.blobUrl
                ? 'ok'
                : shots[role]?.error
                  ? 'failed'
                  : 'loading'
            "
          >
            <div
              v-if="shots[role]?.blobUrl"
              class="ddg-shot-frame is-clickable"
              role="button"
              tabindex="0"
              :title="`放大 ${roleLabel(role)}`"
              @click="openLightbox(role)"
              @keydown.enter="openLightbox(role)"
            >
              <img :src="shots[role]!.blobUrl!" :alt="roleLabel(role)" />
              <span class="ddg-shot-overlay"
                ><span class="ddg-shot-zoom mono">⤢ 放大</span></span
              >
              <a
                :href="shots[role]!.blobUrl!"
                :download="`${role}.png`"
                class="ddg-shot-dl mono"
                title="下载本张"
                @click.stop
                >↓</a
              >
              <div v-if="regenning[role]" class="ddg-shot-regen">
                <span class="ddg-mini-spinner" />
                <span class="mono">重绘中…</span>
              </div>
            </div>
            <div v-else-if="shots[role]?.error" class="ddg-shot-frame">
              <div class="ddg-shot-fail">
                <span class="ddg-shot-fail-mark mono">×</span>
                <span class="ddg-shot-fail-text">{{ shots[role]?.error }}</span>
              </div>
            </div>
            <div v-else class="ddg-shot-frame">
              <div class="ddg-shot-skel mono">载入中…</div>
            </div>
            <figcaption class="ddg-shot-cap">
              <span class="ddg-shot-idx mono">{{
                String(i + 1).padStart(2, "0")
              }}</span>
              <span class="ddg-shot-role">{{ roleLabel(role) }}</span>
              <span class="ddg-shot-key mono">{{ role }}</span>
            </figcaption>
          </figure>
        </div>
      </section>

      <!-- N 段角色 prompt(只读 + 复制) -->
      <section class="ddp-sec">
        <span class="ddg-eyebrow mono">PROMPTS · 套图角色提示词</span>
        <div class="ddp-list">
          <div v-for="(role, i) in orderedRoles" :key="role" class="ddp-card">
            <div class="ddp-bar">
              <span class="ddp-idx mono">{{
                String(i + 1).padStart(2, "0")
              }}</span>
              <span class="ddp-role">{{ roleLabel(role) }}</span>
              <span class="ddp-key mono">{{ role }}</span>
              <span class="ddp-spacer" />
              <button
                class="ddp-copy mono"
                type="button"
                @click="copyPrompt(role)"
              >
                复制
              </button>
            </div>
            <pre class="ddp-body">{{ promptOf(role) }}</pre>
          </div>
        </div>
      </section>

      <footer class="dd-foot">
        <button
          class="dd-del"
          :disabled="!canDelete"
          :title="canDelete ? '删除这条记录' : '只能删除自己上传的记录'"
          @click="doDelete"
        >
          删除此记录
        </button>
        <button class="dd-close" @click="$emit('update:open', false)">
          关闭
        </button>
      </footer>

      <ImageLightbox
        v-model:open="lightboxOpen"
        v-model:index="lightboxIndex"
        :shots="loadedShots"
        :editable="canDelete && !isVNext"
        :busy-roles="busyRoles"
        @regenerate="onRegenerate"
      />
    </div>
  </el-drawer>
</template>

<style scoped lang="scss">
.dd {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 4px 4px 16px;
}
.dd-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--line);
}
.dd-eyebrow {
  font-family: var(--font-mono);
  font-size: 11px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--brand-600);
  font-weight: 600;
}
.dd-x {
  background: transparent;
  border: 0;
  font-size: 18px;
  color: var(--ink-muted);
  cursor: pointer;
  padding: 4px 10px;
  &:hover {
    color: var(--ink-strong);
  }
}
.dd-title {
  font-size: 22px;
  font-weight: 500;
  color: var(--ink-strong);
  letter-spacing: -0.01em;
  padding-left: 12px;
  position: relative;
  line-height: 1.3;
  &::before {
    content: "";
    position: absolute;
    left: 0;
    top: 4px;
    bottom: 4px;
    width: 3px;
    background: var(--brand-600);
  }
}
.dd-title-en {
  padding-left: 12px;
  font-size: 14px;
  font-style: italic;
  color: var(--ink-faint);
  letter-spacing: 0;
  margin-top: -6px;
}
.dd-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 14px 22px;
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
}
.dd-meta-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  i {
    font-style: normal;
    font-family: var(--font-mono);
    font-size: 10.5px;
    letter-spacing: 0.18em;
    text-transform: uppercase;
    color: var(--ink-faint);
    font-weight: 500;
  }
  b {
    font-family: var(--font-mono);
    font-size: 13px;
    font-weight: 500;
    color: var(--ink-strong);
    letter-spacing: 0.01em;
    word-break: break-all;
  }
}
.ddi-sec {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.ddi-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
}
.ddi-hint {
  font-size: 13px;
  color: var(--ink-muted);
}
.ddi-origin {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  overflow: hidden;
}
.ddi-origin-item {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  border-right: 1px solid var(--line);
  text-decoration: none;
  &:last-child {
    border-right: 0;
  }
  i {
    font-style: normal;
    font-size: 10.5px;
    color: var(--ink-faint);
    letter-spacing: 0.16em;
  }
  b {
    font-size: 13.5px;
    font-weight: 500;
    color: var(--ink-strong);
    word-break: break-all;
  }
  &.is-link:hover b {
    color: var(--brand-600);
  }
}
.ddi-subhead {
  display: flex;
  align-items: center;
  padding-top: 2px;
}
.ddi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 10px;
}
.ddi-card {
  margin: 0;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  overflow: hidden;
}
.ddi-frame {
  position: relative;
  aspect-ratio: 1 / 1;
  background: var(--surface-base);
  display: flex;
  align-items: center;
  justify-content: center;
}
.ddi-img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}
.ddi-role {
  position: absolute;
  left: 6px;
  top: 6px;
  padding: 2px 7px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--brand-600);
  background: color-mix(in srgb, var(--surface-panel) 90%, transparent);
  border: 1px solid color-mix(in srgb, var(--brand-600) 28%, var(--line));
  border-radius: var(--radius-sm);
  backdrop-filter: blur(4px);
}
.ddi-meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 7px 8px;
  border-top: 1px solid var(--line);
}
.ddi-name {
  font-size: 12.5px;
  color: var(--ink-strong);
  word-break: break-all;
}
.ddi-size {
  font-size: 11.5px;
  color: var(--ink-muted);
}
.ddi-note {
  min-height: 40px;
  margin: 0;
  padding: 0 8px 8px;
  font-size: 13.5px;
  line-height: 1.45;
  color: var(--ink-body);
  word-break: break-word;
  &.muted {
    color: var(--ink-faint);
  }
}
.dd-img-loading {
  font-size: 12px;
  color: var(--ink-muted);
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

/* 风格 chips */
.ddm-meta {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px 16px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}
.ddm-meta-eyebrow {
  font-size: 10.5px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--ink-faint);
  font-weight: 600;
}
.ddm-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.ddm-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  padding: 6px 12px;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  max-width: 100%;
}
.ddm-chip-k {
  font-size: 10px;
  letter-spacing: 0.14em;
  color: var(--brand-600);
  font-weight: 600;
  flex-shrink: 0;
}
.ddm-chip-v {
  font-size: 13px;
  color: var(--ink-body);
  letter-spacing: 0;
  word-break: break-word;
}

/* 产出图 gallery */
.ddg-sec {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.ddg-head {
  display: flex;
  align-items: center;
  gap: 10px;
}
.ddg-head-spacer {
  flex: 1;
}
.ddg-eyebrow {
  font-size: 10.5px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--brand-600);
  font-weight: 600;
}
.ddg-dlall {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  font-size: 12px;
  letter-spacing: 0.04em;
  color: #fff;
  background: var(--brand-600);
  border: 1px solid var(--brand-600);
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition:
    background 0.15s,
    opacity 0.15s;
  &:hover:not(:disabled) {
    background: var(--brand-700);
  }
  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}
.ddg {
  display: grid;
  /* 固定 3 列,行数随张数自适应(默认 9 = 3×3,最多 12 = 3×4) */
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
}
.ddg-shot {
  margin: 0;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-panel);
  overflow: hidden;
  transition:
    border-color 0.15s,
    box-shadow 0.15s;
  &[data-state="ok"]:hover {
    box-shadow: var(--shadow-2);
  }
  &[data-state="ok"] {
    border-color: color-mix(in srgb, var(--success) 26%, var(--line));
  }
  &[data-state="failed"] {
    border-color: color-mix(in srgb, var(--danger) 30%, var(--line));
  }
}
.ddg-shot-frame {
  position: relative;
  width: 100%;
  aspect-ratio: 1 / 1;
  background: var(--surface-base);
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  margin: 0;
  padding: 0;
  border: 0;
  font: inherit;
  color: inherit;
  img {
    width: 100%;
    height: 100%;
    object-fit: contain;
    display: block;
  }
  &.is-clickable {
    cursor: zoom-in;
  }
}
.ddg-shot-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: color-mix(in srgb, var(--ink-strong) 26%, transparent);
  opacity: 0;
  transition: opacity 0.15s ease-out;
}
.ddg-shot-frame.is-clickable:hover .ddg-shot-overlay {
  opacity: 1;
}
.ddg-shot-zoom {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 11px;
  font-size: 11.5px;
  letter-spacing: 0.1em;
  color: #fff;
  background: color-mix(in srgb, var(--ink-strong) 52%, transparent);
  border: 1px solid rgba(255, 255, 255, 0.28);
  border-radius: var(--radius-sm);
}
.ddg-shot-dl {
  position: absolute;
  top: 6px;
  right: 6px;
  width: 26px;
  height: 26px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  color: #fff;
  text-decoration: none;
  background: color-mix(in srgb, var(--ink-strong) 58%, transparent);
  border: 1px solid rgba(255, 255, 255, 0.22);
  border-radius: var(--radius-sm);
  opacity: 0;
  transition:
    opacity 0.15s,
    background 0.15s,
    border-color 0.15s;
  &:hover {
    background: var(--brand-600);
    border-color: var(--brand-600);
  }
}
.ddg-shot-frame.is-clickable:hover .ddg-shot-dl {
  opacity: 1;
}
.ddg-shot-regen {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 7px;
  font-size: 11px;
  letter-spacing: 0.1em;
  color: #fff;
  background: color-mix(in srgb, var(--ink-strong) 60%, transparent);
}
.ddg-mini-spinner {
  width: 24px;
  height: 24px;
  border-radius: 50%;
  border: 2.5px solid rgba(255, 255, 255, 0.25);
  border-top-color: #fff;
  animation: ddg-spin 0.8s linear infinite;
}
@keyframes ddg-spin {
  to {
    transform: rotate(360deg);
  }
}
.ddg-shot-cap {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 8px 10px;
  border-top: 1px solid var(--line);
}
.ddg-shot-idx {
  font-size: 10.5px;
  color: var(--brand-600);
  font-weight: 700;
  letter-spacing: 0.08em;
}
.ddg-shot-role {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--ink-strong);
}
.ddg-shot-key {
  font-size: 10px;
  color: var(--ink-faint);
  letter-spacing: 0.04em;
  margin-left: auto;
}
.ddg-shot-skel {
  font-size: 11px;
  letter-spacing: 0.12em;
  color: var(--ink-faint);
}
.ddg-shot-fail {
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 10px;
  text-align: center;
}
.ddg-shot-fail-mark {
  font-size: 20px;
  color: var(--danger);
  font-weight: 700;
}
.ddg-shot-fail-text {
  font-size: 11.5px;
  color: var(--ink-muted);
  line-height: 1.4;
  word-break: break-word;
}

/* 6 段 prompt 只读 */
.ddp-sec {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.ddp-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.ddp-card {
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-panel);
  overflow: hidden;
}
.ddp-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  background: var(--surface-sunken);
  border-bottom: 1px solid var(--line);
}
.ddp-idx {
  font-size: 11px;
  color: var(--brand-600);
  font-weight: 700;
  letter-spacing: 0.08em;
}
.ddp-role {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-strong);
}
.ddp-key {
  font-size: 10.5px;
  color: var(--ink-faint);
  letter-spacing: 0.04em;
}
.ddp-spacer {
  flex: 1;
}
.ddp-copy {
  padding: 3px 10px;
  font-size: 11.5px;
  letter-spacing: 0.06em;
  color: var(--ink-muted);
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  cursor: pointer;
  &:hover {
    color: var(--brand-600);
    border-color: var(--brand-600);
  }
}
.ddp-body {
  margin: 0;
  padding: 10px 14px;
  font-family: var(--font-mono);
  font-size: 13px;
  line-height: 1.6;
  color: var(--ink-body);
  white-space: pre-wrap;
  word-break: break-word;
}

.dd-foot {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
  margin-top: 8px;
}
.dd-del,
.dd-close {
  padding: 10px 18px;
  font-size: 13.5px;
  font-weight: 500;
  font-family: var(--font-sans);
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.15s;
}
.dd-del {
  background: var(--surface-panel);
  border: 1px solid color-mix(in srgb, var(--danger) 40%, transparent);
  color: var(--danger);
  &:hover:not(:disabled) {
    background: color-mix(in srgb, var(--danger) 6%, transparent);
    border-color: var(--danger);
  }
  &:disabled {
    opacity: 0.35;
    cursor: not-allowed;
  }
}
.dd-close {
  background: var(--ink-strong);
  border: 1px solid var(--ink-strong);
  color: var(--surface-panel);
  &:hover {
    opacity: 0.85;
  }
}
</style>
