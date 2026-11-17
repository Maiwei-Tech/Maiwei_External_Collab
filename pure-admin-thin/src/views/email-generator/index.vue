<script setup lang="ts">
/**
 * Email Generator — 邮箱用户名生成器(反字典攻击)。
 *
 * 独立工具页(从 brand-generator 拆出来)— 业务跟商标不同类(账号运营 vs 品牌注册),
 * 走单独路由 /email-generator/index。
 *
 * 算法 spec: docs/mail.md(本地 ./lib/generator.ts 纯函数实现)。
 *
 * v3 新功能:自定义数字尾缀
 *   - 默认 3-4 位随机(符合 mail.md §规则 3)
 *   - 用户可勾「固定」+ 填 3-6 位数字 → 所有 username 用这个尾缀
 *   - 校验:/^\d{3,6}$/,不通过禁用「生成」+ 红框提示
 *
 * 视觉:对齐现行 STYLE.md(紧凑 toolbar + hairline 列表,token only;旧的 page-head / mono eyebrow 已退役)。
 */
import { ref, computed, watch, nextTick } from "vue";
import { ElMessage } from "element-plus";
import {
  DEFAULT_DOMAINS,
  ALL_DOMAINS,
  generateBatch,
  type GeneratedEmail
} from "./lib/generator";

defineOptions({ name: "EmailGenerator" });

// ──────────────────────────────────────────────────────────────
// 状态
// ──────────────────────────────────────────────────────────────

const domains = ref<string[]>([...DEFAULT_DOMAINS]);
const count = ref<number>(10);
const list = ref<GeneratedEmail[]>([]);
const generating = ref(false);
// 本会话已复制的邮箱集合(刷新清零,不持久化)
// 用 email(含 @domain)做 key 保证同一 username 不同域名不会误标。
const copiedKeys = ref<Set<string>>(new Set());

// 数字尾缀模式: 'random' | 'fixed'
const digitsMode = ref<"random" | "fixed">("random");
const customDigits = ref<string>("");

const customDigitsInput = ref<HTMLInputElement | null>(null);
watch(digitsMode, async mode => {
  if (mode === "fixed") {
    await nextTick();
    customDigitsInput.value?.focus();
  }
});

const customDigitsValid = computed(() => /^\d{3,6}$/.test(customDigits.value));
const customDigitsError = computed(() => {
  if (digitsMode.value !== "fixed") return "";
  if (!customDigits.value) return ""; // 空时不报错(只是禁用按钮)
  if (!customDigitsValid.value) return "需 3-6 位数字";
  return "";
});

const canGenerate = computed<boolean>(() => {
  if (domains.value.length === 0) return false;
  if (count.value < 1 || count.value > 100) return false;
  if (digitsMode.value === "fixed" && !customDigitsValid.value) return false;
  return true;
});

// ──────────────────────────────────────────────────────────────
// 行为
// ──────────────────────────────────────────────────────────────

async function doGenerate() {
  if (!canGenerate.value) return;
  generating.value = true;
  // 微延迟让用户看到 loading,避免「点了没反应」错觉
  await new Promise(resolve => setTimeout(resolve, 180));
  try {
    const result = generateBatch({
      domains: domains.value,
      count: count.value,
      customDigits:
        digitsMode.value === "fixed" ? customDigits.value : undefined
    });
    list.value = result;
    // 新一批生成,重置「已复制」标记 — 因为列表内容变了
    copiedKeys.value = new Set();
    if (result.length < count.value) {
      ElMessage.warning(
        `仅生成 ${result.length} 个(去重后不足或固定尾缀触发总长约束),可再点一次补足`
      );
    }
  } catch {
    ElMessage.error("生成失败,请重试");
  } finally {
    generating.value = false;
  }
}

async function copyText(text: string): Promise<boolean> {
  if (!text) return false;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* 走兜底 */
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    ta.style.top = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}

function markCopied(emails: string[]) {
  const next = new Set(copiedKeys.value);
  emails.forEach(e => next.add(e));
  copiedKeys.value = next;
}

async function copyOne(item: GeneratedEmail) {
  const ok = await copyText(item.email);
  if (!ok) {
    ElMessage.error("复制失败,请手动选中文本复制");
    return;
  }
  markCopied([item.email]);
  ElMessage.success(`已复制 ${item.email}`);
}

async function copyAll() {
  if (list.value.length === 0) return;
  const text = list.value.map(e => e.email).join("\n");
  const ok = await copyText(text);
  if (!ok) {
    ElMessage.error("复制失败,请手动选中文本复制");
    return;
  }
  markCopied(list.value.map(e => e.email));
  ElMessage.success(`已复制 ${list.value.length} 个邮箱`);
}

function exportTxt() {
  if (list.value.length === 0) return;
  const text = list.value.map(e => e.email).join("\n");
  const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  const ts =
    `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}` +
    `${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
  a.href = url;
  a.download = `email-batch-${ts}.txt`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
  ElMessage.success(`已导出 ${list.value.length} 条到 .txt`);
}
</script>

<template>
  <main class="eg">
    <!-- 紧凑 toolbar(STYLE.md 金标,照 profit-calculator)-->
    <header class="eg-toolbar">
      <h2 class="eg-title">邮箱用户名生成</h2>
      <el-button
        class="eg-generate"
        type="primary"
        :loading="generating"
        :disabled="!canGenerate"
        @click="doGenerate"
      >
        {{ generating ? "生成中…" : list.length > 0 ? "重新生成" : "生成" }}
      </el-button>
    </header>
    <p class="eg-hint">
      反字典攻击 · 截取重组 + 大小写穿插 + 数字尾缀,长度 12–17
    </p>

    <!-- 参数区(轻 surface)-->
    <section class="eg-config">
      <!-- 数量 -->
      <div class="eg-field">
        <span class="eg-label">数量</span>
        <el-input-number
          v-model="count"
          :min="1"
          :max="100"
          :step="10"
          controls-position="right"
          size="default"
        />
      </div>

      <!-- 数字尾缀模式 -->
      <div class="eg-field eg-digits">
        <span class="eg-label">数字尾缀</span>
        <el-radio-group v-model="digitsMode" size="default">
          <el-radio value="random">随机 3–4 位</el-radio>
          <el-radio value="fixed">固定</el-radio>
        </el-radio-group>
        <input
          ref="customDigitsInput"
          v-model="customDigits"
          type="text"
          maxlength="6"
          placeholder="3-6 位数字"
          inputmode="numeric"
          pattern="\d*"
          class="eg-digits-input"
          :class="{
            'is-disabled': digitsMode !== 'fixed',
            'is-error': !!customDigitsError
          }"
          :disabled="digitsMode !== 'fixed'"
        />
        <span v-if="customDigitsError" class="eg-digits-err">
          {{ customDigitsError }}
        </span>
      </div>

      <!-- 域名 -->
      <div class="eg-field eg-domains">
        <span class="eg-label">域名</span>
        <el-checkbox-group v-model="domains" size="default">
          <el-checkbox v-for="d in ALL_DOMAINS" :key="d" :value="d">
            {{ d }}
          </el-checkbox>
        </el-checkbox-group>
      </div>
    </section>

    <!-- Loading -->
    <div v-if="generating && list.length === 0" class="eg-loading">
      <span class="live-dot" />
      <div class="eg-loading-text">正在生成邮箱用户名…</div>
    </div>

    <!-- 空态 -->
    <div v-else-if="!generating && list.length === 0" class="eg-empty">
      <IconifyIconOffline icon="ph/envelope-simple" class="ege-mark" />
      <div class="ege-title">还没有生成结果</div>
      <div class="ege-sub">设置数量与域名后,点生成开始</div>
    </div>

    <!-- 列表 hairline -->
    <section v-else class="eg-list">
      <div class="eg-list-head">
        <span class="elh-label">用户名</span>
        <span class="elh-count">{{ list.length }} 个</span>
        <span v-if="copiedKeys.size > 0" class="elh-copied">
          <IconifyIconOffline icon="ph/check-circle" class="elh-copied-icon" />
          已复制 {{ copiedKeys.size }} / {{ list.length }}
        </span>
      </div>

      <div
        v-for="item in list"
        :key="item.email"
        class="eg-row"
        :class="{ 'is-copied': copiedKeys.has(item.email) }"
      >
        <span class="er-username">{{ item.username }}</span>
        <span class="er-domain">@{{ item.email.split("@")[1] }}</span>
        <span class="er-len">{{ item.length }}</span>
        <button
          type="button"
          class="er-copy"
          :class="{ 'is-copied': copiedKeys.has(item.email) }"
          :title="
            copiedKeys.has(item.email) ? '已复制过,再次复制' : '复制完整邮箱'
          "
          @click="copyOne(item)"
        >
          <IconifyIconOffline
            :icon="copiedKeys.has(item.email) ? 'ph/check' : 'ph/copy'"
            class="erc-glyph"
          />
          <span class="erc-label">
            {{ copiedKeys.has(item.email) ? "已复制" : "复制" }}
          </span>
        </button>
      </div>
    </section>

    <!-- 底部批量操作 -->
    <div v-if="list.length > 0" class="eg-footer">
      <button type="button" class="ef-btn ghost" @click="exportTxt">
        <IconifyIconOffline icon="ph/download-simple" class="ef-btn-icon" />
        <span>导出 .txt</span>
      </button>
      <button type="button" class="ef-btn primary" @click="copyAll">
        <IconifyIconOffline icon="ph/copy" class="ef-btn-icon" />
        <span>复制全部 {{ list.length }}</span>
      </button>
    </div>
  </main>
</template>

<style scoped lang="scss">
/* ==========================================================================
 * Email Generator — STYLE.md(Apple HIG 式清晰克制)
 *
 * · 紧凑 toolbar(标题 + 主按钮),不用 page-head / 蓝竖条 / sticky 横幅
 * · 参数 label 一律 sans,机器串(域名 / 用户名 / 数字)才用 mono
 * · 列表 hairline,空态 / 加载态 plain sans
 * ========================================================================== */
.eg {
  padding: 28px 48px 56px;
  width: 100%;
  max-width: 1200px;
  margin: 0 auto;
  box-sizing: border-box;
}

/* 紧凑 toolbar */
.eg-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 14px;
  align-items: center;
  padding-bottom: 10px;
  margin-bottom: 10px;
  border-bottom: 1px solid var(--line);
}
.eg-title {
  margin: 0;
  color: var(--ink-strong);
  font-size: 16px;
  font-weight: 700;
}
.eg-generate {
  margin-left: auto;
}

.eg-hint {
  margin: 0 0 18px;
  font-size: 13px;
  color: var(--ink-muted);
  line-height: 1.5;
}

/* 参数区 — 轻 surface,不套白卡 */
.eg-config {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 14px 24px;
  padding: 14px 18px;
  margin-bottom: 18px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.eg-field {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  position: relative;
}

.eg-label {
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  color: var(--ink-body);
}

/* el-input-number / el-radio / el-checkbox 视觉对齐 token */
:deep(.el-input-number) {
  width: 130px;
}
:deep(.el-input-number .el-input__wrapper) {
  box-shadow: 0 0 0 1px var(--line) inset !important;
  background: var(--surface-base);
  border-radius: var(--radius-sm);
  &.is-focus {
    box-shadow: 0 0 0 1px var(--brand-600) inset !important;
  }
}
:deep(.el-input-number .el-input__inner) {
  color: var(--ink-strong);
  font-family: var(--font-mono);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

:deep(.el-radio) {
  margin-right: 12px;
  font-size: 13.5px;
  --el-radio-text-color: var(--ink-body);
  --el-radio-input-border-color: var(--line-strong);
  --el-radio-checked-bg-color: var(--brand-600);
  --el-radio-checked-input-border-color: var(--brand-600);
}
:deep(.el-radio__label) {
  font-family: var(--font-sans);
  font-size: 13.5px;
}

:deep(.el-checkbox) {
  margin-right: 12px;
  font-size: 13.5px;
  color: var(--ink-body);
  --el-checkbox-text-color: var(--ink-body);
  --el-checkbox-input-border-color: var(--line-strong);
  --el-checkbox-checked-bg-color: var(--brand-600);
  --el-checkbox-checked-input-border-color: var(--brand-600);
}
:deep(.el-checkbox__label) {
  /* 域名是机器串,保持 mono */
  font-family: var(--font-mono);
  font-size: 13px;
  letter-spacing: 0.04em;
  color: var(--ink-body);
}

/* 自定义数字尾缀输入框 */
.eg-digits {
  flex-wrap: nowrap;
}
.eg-digits-input {
  width: 100px;
  padding: 6px 10px;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-family: var(--font-mono);
  font-size: 13.5px;
  color: var(--ink-strong);
  outline: none;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  letter-spacing: 0.06em;
  transition:
    border-color 0.15s ease-out,
    background 0.15s ease-out,
    opacity 0.15s ease-out;

  &::placeholder {
    color: var(--ink-faint);
    font-family: var(--font-sans);
    font-size: 12.5px;
    letter-spacing: 0;
  }

  &:focus {
    border-color: var(--brand-600);
    background: var(--surface-panel);
  }

  &.is-disabled {
    opacity: 0.4;
    cursor: not-allowed;
    background: var(--surface-sunken);
  }

  &.is-error {
    border-color: var(--danger);
    background: color-mix(in srgb, var(--danger) 5%, var(--surface-base));
  }
}
.eg-digits-err {
  position: absolute;
  bottom: -18px;
  left: 95px;
  font-family: var(--font-sans);
  font-size: 12px;
  color: var(--danger);
}

.eg-domains {
  flex-wrap: wrap;
}

/* Loading + 空态(共用骨架,内容不同)*/
.eg-loading,
.eg-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  padding: 72px 24px 60px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  text-align: center;
}
.eg-loading-text {
  font-family: var(--font-sans);
  font-size: 13.5px;
  color: var(--ink-muted);
}
.ege-mark {
  width: 52px;
  height: 52px;
  color: var(--ink-faint);
  opacity: 0.7;
  display: block;
}
.ege-title {
  font-family: var(--font-sans);
  font-size: 16px;
  font-weight: 600;
  color: var(--ink-strong);
}
.ege-sub {
  font-family: var(--font-sans);
  font-size: 13.5px;
  color: var(--ink-muted);
}

/* 列表 hairline */
.eg-list {
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  overflow: hidden;
  background: var(--surface-panel);
}

.eg-list-head {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 11px 18px 11px 16px;
  background: var(--surface-base);
  border-bottom: 1px solid var(--line);
  user-select: none;
}
.elh-label {
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  color: var(--ink-muted);
}
.elh-count {
  font-family: var(--font-mono);
  font-size: 12.5px;
  color: var(--ink-faint);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

/* 头部右侧 — 已复制 N / M 进度(本会话,刷新清零)*/
.elh-copied {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--success);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  font-weight: 500;
}
.elh-copied-icon {
  width: 14px;
  height: 14px;
  display: block;
}

.eg-row {
  display: grid;
  grid-template-columns: 1fr auto auto auto;
  align-items: center;
  gap: 14px;
  padding: 13px 18px;
  border-bottom: 1px solid var(--line);
  transition:
    background 0.18s ease-out,
    opacity 0.18s ease-out;

  &:last-child {
    border-bottom: 0;
  }
  &:hover {
    background: var(--surface-sunken);
  }

  /* 已复制行:轻量 success 染色 + 略微淡化(已经"消费"过) */
  &.is-copied {
    background: color-mix(in srgb, var(--success) 5%, transparent);
    .er-username {
      color: var(--ink-muted);
    }
    &:hover {
      background: color-mix(in srgb, var(--success) 9%, transparent);
    }
  }
}

.er-username {
  /* 生成出来的机器字符串 + 大小写穿插不能改:mono、不转大写 */
  font-family: var(--font-mono);
  font-size: 15px;
  font-weight: 600;
  letter-spacing: 0.04em;
  color: var(--ink-strong);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  word-break: break-all;
}
.er-domain {
  font-family: var(--font-mono);
  font-size: 13px;
  color: var(--ink-muted);
  letter-spacing: 0.04em;
}
.er-len {
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 500;
  color: var(--ink-faint);
  padding: 2px 8px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  min-width: 32px;
  text-align: center;
}

.er-copy {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  border: 1px solid color-mix(in srgb, var(--brand-600) 32%, transparent);
  background: color-mix(in srgb, var(--brand-600) 7%, transparent);
  color: var(--brand-600);
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.15s ease-out;

  &:hover {
    background: var(--brand-600);
    color: var(--ink-0);
    border-color: var(--brand-600);
  }
  &:active {
    transform: translateY(1px);
  }

  /* 已复制态 — success 染色,跟主操作区分,但仍可再次点击复制 */
  &.is-copied {
    background: color-mix(in srgb, var(--success) 10%, transparent);
    border-color: color-mix(in srgb, var(--success) 36%, transparent);
    color: var(--success);
    &:hover {
      background: var(--success);
      color: var(--ink-0);
      border-color: var(--success);
    }
  }
}
.erc-glyph {
  width: 14px;
  height: 14px;
  display: block;
  flex-shrink: 0;
}
.ef-btn-icon {
  width: 14px;
  height: 14px;
  display: block;
  flex-shrink: 0;
}

/* 底部批量操作 */
.eg-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 14px 2px 0;
}

.ef-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 14px;
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.15s ease-out;
  background: var(--surface-panel);
  color: var(--brand-600);
  border: 1px solid color-mix(in srgb, var(--brand-600) 36%, transparent);

  &:active {
    transform: translateY(1px);
  }

  &.primary {
    background: var(--brand-600);
    color: var(--ink-0);
    border: 1px solid var(--brand-600);
    &:hover {
      background: var(--brand-700, var(--brand-600));
      box-shadow: 0 2px 10px
        color-mix(in srgb, var(--brand-600) 28%, transparent);
    }
  }
  &.ghost {
    background: transparent;
    color: var(--ink-muted);
    border: 1px solid color-mix(in srgb, var(--ink-muted) 28%, transparent);
    &:hover {
      color: var(--ink-strong);
      border-color: var(--ink-strong);
      background: var(--surface-sunken);
    }
  }
}

/* 响应式 */
@media (max-width: 900px) {
  .eg {
    padding: 22px 24px 40px;
  }
  .eg-config {
    padding: 12px 14px;
    gap: 12px 18px;
  }
}
@media (max-width: 640px) {
  .eg {
    padding: 16px 14px 30px;
  }
  .eg-config {
    gap: 12px;
  }
  .eg-row {
    display: flex;
    flex-wrap: wrap;
    gap: 8px 12px;
  }
  .er-username {
    flex: 1 1 100%;
  }
  .eg-footer {
    gap: 8px;
  }
  .ef-btn {
    flex: 1;
    min-width: 0;
    justify-content: center;
  }
}
</style>
