<script setup lang="ts">
/**
 * 门户卡片网格 — 「全部工具」用户端列表。
 *
 * tools-list.vue 的页面外壳、计数、分类分组排序、卡片网格与样式都在这里，
 * 调用方只传 items + 一组「每项配置函数」
 * (navTarget / modeIcon / openIcon / kindLabel / actionLabel / metaLine)。
 *
 * 视觉:对齐现行 STYLE.md(Apple HIG 式清晰克制)——搜索优先的紧凑工具栏 + 安静分类分组 +
 * 扁平可扫描的「应用条」卡片。旧版(Engineered Minimalism v2:page-head 大标题 / mono 大写
 * eyebrow / 蓝竖条 / 渐变底 / 彩色阴影 / 178px 高卡)已退役。
 */
import { ref, computed, onMounted, onUnmounted } from "vue";
import { match } from "pinyin-pro";
import { isImageIcon } from "@/components/IconField/iconValue";

defineOptions({ name: "PortalCardGrid" });

interface NavTarget {
  to?: string;
  href?: string;
  target?: string;
}

const props = defineProps<{
  items: any[];
  loading: boolean;
  title: string;
  /** 计数右侧名词标签(如 TOOLS / BOARDS);新版不直接渲染英文,保留以兼容调用方 */
  countLabel: string;
  searchPlaceholder: string;
  emptyTitle: string;
  emptyTitleSearch: string;
  emptySub: string;
  emptySubSearch: string;
  /** 每项导航目标:返回 href(外链 <a>)或 to(内链 <router-link>) */
  navTarget: (it: any) => NavTarget;
  /** 卡片末尾模式图标(Iconify key):内部 → / 外链 ↗ / iframe ▭ */
  modeIcon: (it: any) => string;
  /** 兼容旧接口:打开图标(新版用 modeIcon 作末尾 affordance,本项保留不渲染) */
  openIcon: (it: any) => string;
  /** 模式说明(作末尾图标的 title/无障碍文本) */
  kindLabel: (it: any) => string;
  /** 兼容旧接口:动作文案(新版整卡即链接,不再渲染独立按钮) */
  actionLabel: (it: any) => string;
  /** 卡片副标(描述 / 路由 / URL) */
  metaLine: (it: any) => string;
}>();

const keyword = ref("");
const searchRef = ref<{ focus?: () => void }>();

function initial(name: string): string {
  return (name || "?").trim().charAt(0).toUpperCase();
}

// 拼音匹配(全拼 / 首字母):复用项目已用的 pinyin-pro `match`,中文名 / 分类支持拼音搜。
function pyHit(text: string, kw: string): boolean {
  if (!text) return false;
  const r = match(text.toLowerCase(), kw);
  return Array.isArray(r) && r.length > 0;
}

const grouped = computed<[string, any[]][]>(() => {
  const kw = keyword.value.trim().toLowerCase();
  // 关键词是纯拉丁(无中文)时才额外做拼音匹配,避免对中文输入做无谓拼音解析
  const usePinyin = !!kw && /[a-z]/.test(kw) && !/[一-龥]/.test(kw);
  const list = kw
    ? props.items.filter(it => {
        if (
          (it.name ?? "").toLowerCase().includes(kw) ||
          (it.description ?? "").toLowerCase().includes(kw) ||
          (it.category ?? "").toLowerCase().includes(kw) ||
          (it.route ?? it.url ?? "").toLowerCase().includes(kw)
        )
          return true;
        // 拉丁关键词额外匹配中文名 / 分类的拼音(全拼 + 首字母)
        return usePinyin && (pyHit(it.name, kw) || pyHit(it.category, kw));
      })
    : props.items;

  const map = new Map<string, any[]>();
  for (const it of list) {
    const cat = (it.category ?? "").trim() || "其他";
    if (!map.has(cat)) map.set(cat, []);
    map.get(cat)!.push(it);
  }
  // 工具按 sort 排序,分类按字母(其他放最后)
  return [...map.entries()]
    .map(
      ([cat, ts]) =>
        [cat, [...ts].sort((a, b) => (a.sort || 0) - (b.sort || 0))] as [
          string,
          any[]
        ]
    )
    .sort((a, b) => {
      if (a[0] === "其他") return 1;
      if (b[0] === "其他") return -1;
      return a[0].localeCompare(b[0], "zh-CN");
    });
});

const totalShown = computed(() =>
  grouped.value.reduce((s, [, l]) => s + l.length, 0)
);

// 「/」聚焦搜索(Raycast 式):正在输入框/可编辑区时不抢
function onGlobalKey(e: KeyboardEvent) {
  if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
  const t = e.target as HTMLElement | null;
  const tag = t?.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || t?.isContentEditable) return;
  e.preventDefault();
  searchRef.value?.focus?.();
}
onMounted(() => window.addEventListener("keydown", onGlobalKey));
onUnmounted(() => window.removeEventListener("keydown", onGlobalKey));
</script>

<template>
  <main v-loading="loading" class="pcg-page">
    <!-- 搜索优先工具栏:标题 + 计数 + 搜索框 -->
    <div class="pcg-bar">
      <div class="pcg-bar-lead">
        <h2 class="pcg-title">{{ title }}</h2>
        <span class="pcg-count">
          {{ totalShown }} 项 · {{ grouped.length }} 类
          <template v-if="keyword"> · 「{{ keyword }}」</template>
        </span>
      </div>
      <el-input
        ref="searchRef"
        v-model="keyword"
        :placeholder="searchPlaceholder"
        clearable
        class="pcg-search"
      >
        <template #prefix>
          <IconifyIconOffline
            icon="ph/magnifying-glass"
            class="pcg-search-glyph"
          />
        </template>
      </el-input>
    </div>

    <!-- 分类块 -->
    <section v-for="[cat, list] in grouped" :key="cat" class="pcg-sec">
      <header class="pcg-sec-head">
        <span class="pcg-sec-name">{{ cat }}</span>
        <span class="pcg-sec-count">{{ list.length }}</span>
        <span class="pcg-sec-rule" />
      </header>

      <div class="pcg-grid">
        <template v-for="it in list" :key="it.id">
          <a
            v-if="navTarget(it).href"
            :href="navTarget(it).href"
            :target="navTarget(it).target || '_blank'"
            rel="noopener"
            class="tcard"
          >
            <div class="tcard-ic" :class="{ 'has-img': isImageIcon(it.icon) }">
              <EntityIcon
                :icon="it.icon"
                :alt="it.name"
                icon-class="tcard-ic-glyph"
              >
                <span class="tcard-ic-letter">{{ initial(it.name) }}</span>
              </EntityIcon>
            </div>
            <div class="tcard-bd">
              <div class="tcard-nm">{{ it.name }}</div>
              <div class="tcard-mt">{{ metaLine(it) }}</div>
            </div>
            <IconifyIconOffline
              :icon="modeIcon(it)"
              class="tcard-arrow"
              :title="kindLabel(it)"
            />
          </a>
          <router-link v-else :to="navTarget(it).to!" class="tcard">
            <div class="tcard-ic" :class="{ 'has-img': isImageIcon(it.icon) }">
              <EntityIcon
                :icon="it.icon"
                :alt="it.name"
                icon-class="tcard-ic-glyph"
              >
                <span class="tcard-ic-letter">{{ initial(it.name) }}</span>
              </EntityIcon>
            </div>
            <div class="tcard-bd">
              <div class="tcard-nm">{{ it.name }}</div>
              <div class="tcard-mt">{{ metaLine(it) }}</div>
            </div>
            <IconifyIconOffline
              :icon="modeIcon(it)"
              class="tcard-arrow"
              :title="kindLabel(it)"
            />
          </router-link>
        </template>
      </div>
    </section>

    <!-- 空态 -->
    <div v-if="!loading && !grouped.length" class="pcg-empty">
      <IconifyIconOffline icon="ph/magnifying-glass" class="pcg-empty-icon" />
      <div class="pcg-empty-title">
        {{ keyword ? emptyTitleSearch : emptyTitle }}
      </div>
      <div class="pcg-empty-sub">
        {{ keyword ? emptySubSearch : emptySub }}
      </div>
    </div>
  </main>
</template>

<style scoped lang="scss">
/* ==========================================================================
 * Portal Card Grid(工具 / 看板 用户端共用)· 现行 STYLE.md(Apple HIG 式清晰克制)
 * 搜索优先工具栏 + 安静分类分组 + 扁平可扫描「应用条」卡片。
 * ========================================================================== */
.pcg-page {
  padding: 0 48px 64px;
  min-height: 100%;
  width: 100%;
  box-sizing: border-box;
}

/* ── 搜索优先工具栏 ── */
.pcg-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 16px;
  padding: 0 2px 14px;
  margin-bottom: 24px;
  border-bottom: 1px solid var(--line);
}
.pcg-bar-lead {
  display: flex;
  align-items: baseline;
  gap: 10px;
  min-width: 0;
}
.pcg-title {
  margin: 0;
  font-family: var(--font-sans);
  font-size: 18px;
  font-weight: 700;
  color: var(--ink-strong);
  letter-spacing: -0.01em;
}
.pcg-count {
  font-size: 13px;
  color: var(--ink-muted);
  letter-spacing: 0.005em;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

.pcg-search {
  width: 300px;
  max-width: 100%;
  flex-shrink: 0;

  :deep(.el-input__wrapper) {
    box-shadow: 0 0 0 1px var(--line) inset !important;
    border-radius: var(--radius-lg);
    background: var(--surface-panel);
    padding: 0 12px;
    transition: box-shadow 0.15s;
    &:hover {
      box-shadow: 0 0 0 1px var(--line-strong) inset !important;
    }
    &.is-focus {
      box-shadow:
        0 0 0 1px var(--brand-600) inset,
        0 0 0 3px color-mix(in srgb, var(--brand-600) 12%, transparent) !important;
    }
  }
  :deep(.el-input__inner) {
    font-family: var(--font-sans);
    font-size: 13.5px;
    color: var(--ink-strong);
    height: 36px;
    &::placeholder {
      color: var(--ink-faint);
    }
  }
}
.pcg-search-glyph {
  width: 16px;
  height: 16px;
  color: var(--ink-faint);
  display: block;
}

/* ── 分类块 ── */
.pcg-sec {
  margin-bottom: 30px;
  &:last-child {
    margin-bottom: 0;
  }
}
.pcg-sec-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 0 0 12px;
  padding: 0 2px;
}
.pcg-sec-name {
  font-family: var(--font-sans);
  font-size: 14px;
  font-weight: 600;
  color: var(--ink-strong);
  letter-spacing: 0;
}
.pcg-sec-count {
  font-size: 12px;
  color: var(--ink-faint);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.pcg-sec-rule {
  flex: 1;
  height: 1px;
  background: var(--line);
}

/* ── 卡片网格 ── */
.pcg-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 10px;
}

/* ── 「应用条」卡片:扁平、紧凑、整卡即链接,末尾安静箭头 ── */
.tcard {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: calc(var(--radius-lg) + 4px);
  text-decoration: none;
  cursor: pointer;
  transition:
    border-color 0.15s ease-out,
    transform 0.15s ease-out;

  &:hover,
  &:focus-visible {
    border-color: color-mix(in srgb, var(--brand-600) 40%, var(--line));
    transform: translateY(-1px);
    outline: none;

    .tcard-nm {
      color: var(--brand-600);
    }
    .tcard-arrow {
      color: var(--brand-600);
      transform: translateX(2px);
    }
    .tcard-ic {
      border-color: color-mix(in srgb, var(--brand-600) 24%, var(--line));
      background: color-mix(
        in srgb,
        var(--brand-600) 10%,
        var(--surface-sunken)
      );
    }
  }
  &:active {
    transform: none;
  }
}

.tcard-ic {
  flex-shrink: 0;
  width: 44px;
  height: 44px;
  border-radius: var(--radius-lg);
  display: flex;
  align-items: center;
  justify-content: center;
  background: color-mix(in srgb, var(--brand-600) 7%, var(--surface-sunken));
  color: var(--brand-600);
  border: 1px solid color-mix(in srgb, var(--brand-600) 12%, var(--line));
  overflow: hidden;
  transition:
    background 0.15s ease-out,
    border-color 0.15s ease-out;

  &.has-img {
    background: var(--surface-panel);
    border-color: var(--line);
  }
  img {
    width: 100%;
    height: 100%;
    object-fit: contain;
    padding: 5px;
  }
  .tcard-ic-glyph {
    font-size: 24px;
  }
}
.tcard-ic-letter {
  font-family: var(--font-mono);
  font-size: 18px;
  font-weight: 700;
  letter-spacing: -0.01em;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

.tcard-bd {
  min-width: 0;
  flex: 1;
}
.tcard-nm {
  font-family: var(--font-sans);
  font-size: 14.5px;
  font-weight: 600;
  color: var(--ink-strong);
  letter-spacing: -0.005em;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  transition: color 0.15s ease-out;
}
.tcard-mt {
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--ink-muted);
  margin-top: 2px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.tcard-arrow {
  flex-shrink: 0;
  width: 17px;
  height: 17px;
  color: var(--ink-faint);
  display: block;
  transition:
    color 0.15s ease-out,
    transform 0.15s ease-out;
}

/* ── 空态 ── */
.pcg-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 72px 24px 60px;
  background: var(--surface-panel);
  border: 1px dashed var(--line-strong);
  border-radius: calc(var(--radius-lg) + 4px);
  text-align: center;
}
.pcg-empty-icon {
  width: 28px;
  height: 28px;
  color: var(--ink-300);
  display: block;
}
.pcg-empty-title {
  font-family: var(--font-sans);
  font-size: 15px;
  font-weight: 500;
  color: var(--ink-strong);
  letter-spacing: -0.005em;
}
.pcg-empty-sub {
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--ink-muted);
}

/* ── Responsive ── */
@media (max-width: 900px) {
  .pcg-page {
    padding: 0 24px 48px;
  }
  .pcg-grid {
    grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  }
  .pcg-search {
    width: 100%;
    flex: 1 1 100%;
  }
}
@media (max-width: 640px) {
  .pcg-page {
    padding: 0 16px 36px;
  }
  .pcg-grid {
    grid-template-columns: 1fr;
  }
}
</style>
