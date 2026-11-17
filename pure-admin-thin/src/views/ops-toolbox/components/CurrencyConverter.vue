<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { getUserSetting, putUserSetting } from "@/api/userSettings";
import {
  CURRENCIES,
  DEFAULT_RATES_AS_OF,
  FX_NAMESPACE,
  convertToAll,
  currencyDef,
  defaultFxConfig,
  defaultRates,
  migrateLegacyLocal,
  normalizeFxConfig,
  type FxConfig,
  type RateMap
} from "../logic/currency";

/* ---------------- 配置状态(服务端 per 账号 · 单套汇率)---------------- */
const config = ref<FxConfig>(defaultFxConfig());
const loaded = ref(false);
const amount = ref<number>(100);

const rates = computed<RateMap>(() => config.value.rates);
const baseDef = computed(() => currencyDef(config.value.base)!);

/** 结果行:base 换到所有「已勾选展示」的目标币种 */
const rows = computed(() =>
  convertToAll(
    amount.value ?? 0,
    config.value.base,
    rates.value,
    config.value.visible
  ).map(r => ({ ...r, def: currencyDef(r.code)! }))
);

const sourceLabel = computed(() =>
  config.value.updatedAt
    ? `已按你的设置 · 更新于 ${new Date(config.value.updatedAt).toLocaleString(
        "zh-CN",
        {
          year: "numeric",
          month: "2-digit",
          day: "2-digit",
          hour: "2-digit",
          minute: "2-digit"
        }
      )}`
    : `内置默认 · ${DEFAULT_RATES_AS_OF}`
);

/* ---------------- 加载 / 持久化 ---------------- */
async function load() {
  try {
    const res = await getUserSetting<FxConfig>(FX_NAMESPACE);
    if (res?.value) {
      config.value = normalizeFxConfig(res.value);
    } else {
      // 首次:尝试迁移旧版本机汇率,否则默认;并回存服务端
      config.value = migrateLegacyLocal() ?? defaultFxConfig();
      void putUserSetting(FX_NAMESPACE, config.value).catch(() => {});
    }
  } catch {
    config.value = defaultFxConfig();
  } finally {
    loaded.value = true;
  }
}
load();

let saveTimer: ReturnType<typeof setTimeout> | null = null;
function persist() {
  if (!loaded.value) return;
  if (saveTimer) clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    putUserSetting(FX_NAMESPACE, config.value).catch(() => {
      ElMessage.error("配置保存失败,请稍后重试");
    });
  }, 500);
}
// 基准切换自动存(汇率/币种编辑走抽屉显式保存)
watch(() => config.value.base, persist);

/* ---------------- 主界面交互 ---------------- */
function setBase(code: string) {
  if (config.value.base === code) return;
  config.value.base = code;
  if (!config.value.visible.includes(code)) {
    config.value.visible = CURRENCIES.map(c => c.code).filter(
      c => c === code || config.value.visible.includes(c)
    );
  }
}

function fmtMoney(v: number | null, code: string): string {
  if (v == null || !isFinite(v)) return "—";
  const digits = code === "JPY" ? 0 : 2;
  return new Intl.NumberFormat("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits
  }).format(v);
}
function unitRate(code: string): string {
  const one = convertToAll(1, config.value.base, rates.value, [code]).find(
    r => r.code === code
  );
  if (!one || one.value == null) return "";
  const digits = code === "JPY" ? 2 : 4;
  return one.value.toFixed(digits).replace(/\.?0+$/, "");
}

async function copyAll() {
  const lines = [
    `${fmtMoney(amount.value, config.value.base)} ${config.value.base} =`,
    ...rows.value.map(
      r =>
        `  ${r.def.name} ${r.code}  ${r.def.symbol}${fmtMoney(r.value, r.code)}`
    ),
    `(${config.value.updatedAt ? "自定义汇率" : "内置默认 " + DEFAULT_RATES_AS_OF})`
  ];
  const text = lines.join("\n");
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      ElMessage.success("已复制");
      return;
    }
  } catch {
    /* fallthrough */
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.left = "-9999px";
  document.body.appendChild(ta);
  ta.select();
  document.execCommand("copy");
  document.body.removeChild(ta);
  ElMessage.success("已复制");
}

/* ---------------- 汇率设置抽屉(草稿编辑)---------------- */
const settingsOpen = ref(false);
const draft = reactive<{ cfg: FxConfig }>({ cfg: defaultFxConfig() });

function clone<T>(v: T): T {
  return JSON.parse(JSON.stringify(v));
}
function openSettings() {
  draft.cfg = clone(config.value);
  settingsOpen.value = true;
}
function toggleVisible(code: string) {
  if (code === draft.cfg.base) return; // 基准始终显示
  const set = new Set(draft.cfg.visible);
  set.has(code) ? set.delete(code) : set.add(code);
  draft.cfg.visible = CURRENCIES.map(c => c.code).filter(c => set.has(c));
}
function restoreDefault() {
  const d = defaultRates();
  for (const c of CURRENCIES) draft.cfg.rates[c.code] = d[c.code];
}
function ratesEqual(a: RateMap, b: RateMap): boolean {
  return CURRENCIES.every(c => (a[c.code] ?? null) === (b[c.code] ?? null));
}
function saveSettings() {
  const changed = !ratesEqual(config.value.rates, draft.cfg.rates);
  draft.cfg.rates.USD = 1;
  if (changed) draft.cfg.updatedAt = new Date().toISOString();
  config.value = normalizeFxConfig(draft.cfg);
  putUserSetting(FX_NAMESPACE, config.value)
    .then(() => ElMessage.success("已保存到你的账号"))
    .catch(() => ElMessage.error("保存失败,请稍后重试"));
  settingsOpen.value = false;
}
</script>

<template>
  <div class="cc">
    <!-- 金额 + 基准 -->
    <div class="cc-amount">
      <label>金额</label>
      <div class="cc-amount-field">
        <el-input-number
          v-model="amount"
          class="cc-amount-input"
          :min="0"
          :step="10"
          :precision="2"
          :controls="false"
          placeholder="0.00"
        />
        <el-select
          :model-value="config.base"
          class="cc-base-select"
          placement="bottom-end"
          @update:model-value="setBase"
        >
          <template #prefix>
            <span class="cc-base-sym">{{ baseDef.symbol }}</span>
          </template>
          <el-option
            v-for="c in CURRENCIES"
            :key="c.code"
            :value="c.code"
            :label="c.code"
          >
            <span class="cc-opt-code">{{ c.code }}</span>
            <span class="cc-opt-name">{{ c.name }}</span>
          </el-option>
        </el-select>
      </div>
    </div>

    <!-- 来源 + 操作 -->
    <div class="cc-meta">
      <span class="cc-meta-src">{{ sourceLabel }}</span>
      <div class="cc-meta-actions">
        <button
          type="button"
          class="cc-icon-btn"
          title="复制结果"
          @click="copyAll"
        >
          <IconifyIconOffline icon="ph/copy" />
        </button>
        <button
          type="button"
          class="cc-set-btn"
          title="汇率设置"
          @click="openSettings"
        >
          <IconifyIconOffline icon="ph/gear" />
          <span>汇率设置</span>
        </button>
      </div>
    </div>

    <!-- 一换多:纵向列表 -->
    <div v-if="rows.length" class="cc-list">
      <button
        v-for="r in rows"
        :key="r.code"
        type="button"
        class="cc-row"
        :title="`点击设为基准 · 1 ${config.base} = ${unitRate(r.code)} ${r.code}`"
        @click="setBase(r.code)"
      >
        <span class="cc-row-cur">
          <span class="cc-row-code">{{ r.code }}</span>
          <span class="cc-row-name">{{ r.def.name }}</span>
        </span>
        <span class="cc-row-num">
          <span class="cc-row-val">
            <i class="sym">{{ r.def.symbol }}</i
            >{{ fmtMoney(r.value, r.code) }}
          </span>
          <span class="cc-row-rate"
            >1 {{ config.base }} = {{ unitRate(r.code) }}</span
          >
        </span>
      </button>
    </div>
    <div v-else class="cc-empty">
      只显示了基准币种。点
      <IconifyIconOffline icon="ph/gear" />
      「汇率设置」勾选要展示的币种。
    </div>

    <!-- 汇率设置抽屉 -->
    <el-drawer
      v-model="settingsOpen"
      title="汇率设置"
      :size="460"
      append-to-body
      class="cc-drawer"
    >
      <div class="ccs">
        <!-- 基准币种 -->
        <section class="ccs-sec">
          <h4 class="ccs-h">基准币种</h4>
          <el-select v-model="draft.cfg.base" class="ccs-base">
            <el-option
              v-for="c in CURRENCIES"
              :key="c.code"
              :value="c.code"
              :label="`${c.code} · ${c.name}`"
            />
          </el-select>
        </section>

        <!-- 显示币种 -->
        <section class="ccs-sec">
          <h4 class="ccs-h">
            显示币种
            <span class="ccs-sub">勾选要在结果里展示的币种(基准始终显示)</span>
          </h4>
          <div class="ccs-chips">
            <button
              v-for="c in CURRENCIES"
              :key="c.code"
              type="button"
              class="ccs-chip"
              :class="{
                on: draft.cfg.visible.includes(c.code),
                locked: c.code === draft.cfg.base
              }"
              :disabled="c.code === draft.cfg.base"
              @click="toggleVisible(c.code)"
            >
              <IconifyIconOffline
                :icon="
                  draft.cfg.visible.includes(c.code) ? 'ph/eye' : 'ph/eye-slash'
                "
                class="ccs-chip-ic"
              />
              <span class="ccs-chip-code">{{ c.code }}</span>
              <span class="ccs-chip-name">{{ c.name }}</span>
            </button>
          </div>
        </section>

        <!-- 汇率 -->
        <section class="ccs-sec">
          <h4 class="ccs-h">
            汇率
            <span class="ccs-sub">1 USD = 下列各币种,改完保存即用</span>
            <button type="button" class="ccs-restore" @click="restoreDefault">
              <IconifyIconOffline icon="ph/arrow-counter-clockwise" />
              恢复默认值
            </button>
          </h4>
          <div class="ccs-rates-grid">
            <div v-for="c in CURRENCIES" :key="c.code" class="ccs-rate-cell">
              <span class="ccs-rate-code"
                >{{ c.code }} <i>{{ c.name }}</i></span
              >
              <el-input-number
                v-model="draft.cfg.rates[c.code]"
                :disabled="c.code === 'USD'"
                :min="0"
                :step="0.01"
                :precision="4"
                :controls="false"
                class="ccs-rate-input"
              />
            </div>
          </div>
        </section>
      </div>

      <template #footer>
        <div class="ccs-footer">
          <button
            type="button"
            class="ccs-btn ghost"
            @click="settingsOpen = false"
          >
            取消
          </button>
          <button type="button" class="ccs-btn primary" @click="saveSettings">
            保存
          </button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
/* 限宽居中:眼睛只上下动,不横跨整屏 */
.cc {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-width: 600px;
  margin: 0 auto;
}

label {
  display: block;
  margin-bottom: 7px;
  color: var(--ink-muted);
  font-size: var(--text-sm);
  font-weight: 600;
}

/* ---- 金额 + 基准 ---- */
.cc-amount-field {
  display: flex;
  align-items: stretch;
  overflow: hidden;
  background: color-mix(
    in srgb,
    var(--surface-sunken) 60%,
    var(--surface-panel)
  );
  border: 1px solid var(--line);
  border-radius: 12px;
  transition:
    border-color 0.16s,
    box-shadow 0.16s;

  &:focus-within {
    border-color: var(--brand-600);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--brand-600) 14%, transparent);
  }
}

.cc-amount-input {
  flex: 1;
  min-width: 0;

  :deep(.el-input__wrapper) {
    min-height: 54px;
    padding-left: 16px;
    background: transparent;
    border-radius: 0;
    box-shadow: none;
  }

  :deep(.el-input__inner) {
    color: var(--ink-strong);
    font-family: var(--font-mono);
    font-size: var(--text-2xl);
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    text-align: left;
  }
}

.cc-base-select {
  width: 112px;
  border-left: 1px solid var(--line);

  :deep(.el-select__wrapper) {
    min-height: 54px;
    background: transparent;
    box-shadow: none;
    border-radius: 0;
  }
  :deep(.el-select__placeholder),
  :deep(.el-select__selected-item) {
    color: var(--ink-strong);
    font-family: var(--font-mono);
    font-size: var(--text-md);
    font-weight: 700;
  }
}

.cc-base-sym {
  color: var(--ink-faint);
  font-family: var(--font-mono);
  font-size: var(--text-sm);
}
.cc-opt-code {
  font-family: var(--font-mono);
  font-weight: 700;
}
.cc-opt-name {
  margin-left: 8px;
  color: var(--ink-faint);
  font-size: var(--text-xs);
}

/* ---- 来源 + 操作 ---- */
.cc-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  justify-content: space-between;
}
.cc-meta-src {
  color: var(--ink-faint);
  font-size: var(--text-xs);
}
.cc-meta-actions {
  display: inline-flex;
  gap: 8px;
}

.cc-icon-btn,
.cc-set-btn {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  justify-content: center;
  height: 34px;
  color: var(--ink-body);
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 9px;
  font-size: var(--text-sm);
  font-weight: 600;
  transition:
    color 0.16s,
    border-color 0.16s,
    background 0.16s;

  :deep(svg) {
    font-size: 17px;
  }

  &:hover {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 42%, var(--line));
    background: color-mix(in srgb, var(--brand-600) 5%, var(--surface-panel));
  }
}
.cc-icon-btn {
  width: 34px;
}
.cc-set-btn {
  padding: 0 14px;
}

/* ---- 纵向列表 ---- */
.cc-list {
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 12px;
  overflow: hidden;
}
.cc-row {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 12px;
  align-items: center;
  width: 100%;
  padding: 13px 16px;
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-bottom: 1px solid var(--line);
  transition: background 0.14s;

  &:last-child {
    border-bottom: 0;
  }
  &:hover {
    background: color-mix(in srgb, var(--brand-600) 5%, var(--surface-panel));
  }
}
.cc-row-cur {
  display: inline-flex;
  gap: 8px;
  align-items: baseline;
  min-width: 0;
}
.cc-row-code {
  color: var(--ink-strong);
  font-family: var(--font-mono);
  font-size: var(--text-md);
  font-weight: 700;
  letter-spacing: 0.02em;
}
.cc-row-name {
  overflow: hidden;
  color: var(--ink-faint);
  font-size: var(--text-xs);
  white-space: nowrap;
  text-overflow: ellipsis;
}
.cc-row-num {
  display: flex;
  flex-direction: column;
  gap: 2px;
  align-items: flex-end;
}
.cc-row-val {
  color: var(--ink-strong);
  font-family: var(--font-mono);
  font-size: var(--text-xl);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  line-height: 1.15;
  white-space: nowrap;

  .sym {
    margin-right: 2px;
    color: var(--ink-muted);
    font-size: var(--text-sm);
    font-style: normal;
  }
}
.cc-row-rate {
  color: var(--ink-ghost);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  font-variant-numeric: tabular-nums;
}

.cc-empty {
  display: flex;
  gap: 5px;
  align-items: center;
  flex-wrap: wrap;
  padding: 22px 18px;
  color: var(--ink-faint);
  font-size: var(--text-sm);
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 12px;
}

/* ==================== 汇率设置抽屉 ==================== */
.ccs {
  display: flex;
  flex-direction: column;
  gap: 24px;
}
.ccs-sec {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.ccs-h {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  align-items: baseline;
  margin: 0;
  color: var(--ink-strong);
  font-size: var(--text-md);
  font-weight: 600;
}
.ccs-sub {
  color: var(--ink-faint);
  font-size: var(--text-xs);
  font-weight: 400;
}
.ccs-base {
  width: 100%;
  max-width: 240px;
}
.ccs-restore {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  margin-left: auto;
  color: var(--ink-muted);
  cursor: pointer;
  background: none;
  border: none;
  font-size: var(--text-xs);
  transition: color 0.16s;

  &:hover {
    color: var(--brand-600);
  }
}

/* 显示币种 chips */
.ccs-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.ccs-chip {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  padding: 7px 12px;
  color: var(--ink-body);
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 10px;
  transition:
    color 0.16s,
    border-color 0.16s,
    background 0.16s,
    opacity 0.16s;

  .ccs-chip-ic {
    font-size: 15px;
    color: var(--ink-ghost);
  }
  .ccs-chip-code {
    font-family: var(--font-mono);
    font-size: var(--text-sm);
    font-weight: 700;
  }
  .ccs-chip-name {
    color: var(--ink-faint);
    font-size: var(--text-xs);
  }

  &.on {
    color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 9%, var(--surface-panel));
    border-color: color-mix(in srgb, var(--brand-600) 45%, var(--line));
    .ccs-chip-ic {
      color: var(--brand-600);
    }
    .ccs-chip-name {
      color: color-mix(in srgb, var(--brand-600) 65%, var(--ink-faint));
    }
  }
  &.locked {
    cursor: default;
    opacity: 0.72;
  }
  &:not(.locked):hover {
    border-color: color-mix(in srgb, var(--brand-600) 40%, var(--line));
  }
}

/* 汇率编辑 */
.ccs-rates-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(148px, 1fr));
  gap: 10px 12px;
}
.ccs-rate-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.ccs-rate-code {
  color: var(--ink-muted);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  font-weight: 700;

  i {
    margin-left: 4px;
    color: var(--ink-ghost);
    font-family: var(--font-sans);
    font-style: normal;
    font-weight: 400;
  }
}
.ccs-rate-input {
  width: 100%;

  :deep(.el-input__wrapper) {
    min-height: 34px;
    border-radius: 8px;
    box-shadow: 0 0 0 1px var(--line) inset;
  }
  :deep(.el-input__inner) {
    font-family: var(--font-mono);
    font-size: var(--text-base);
    font-variant-numeric: tabular-nums;
    text-align: left;
  }
}

/* footer */
.ccs-footer {
  display: flex;
  gap: 10px;
  justify-content: flex-end;
}
.ccs-btn {
  min-height: 36px;
  padding: 7px 20px;
  font-size: var(--text-sm);
  font-weight: 600;
  cursor: pointer;
  border-radius: 9px;
  transition:
    background 0.16s,
    border-color 0.16s,
    color 0.16s;

  &.ghost {
    color: var(--ink-body);
    background: var(--surface-panel);
    border: 1px solid var(--line);
    &:hover {
      color: var(--brand-600);
      border-color: color-mix(in srgb, var(--brand-600) 40%, var(--line));
    }
  }
  &.primary {
    color: #fff;
    background: var(--brand-600);
    border: 1px solid var(--brand-600);
    &:hover {
      background: color-mix(in srgb, var(--brand-600) 88%, #000);
    }
  }
}
</style>
