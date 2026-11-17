<script setup lang="ts">
import { ref, computed, onMounted } from "vue";
import { ElMessage } from "element-plus";
import {
  fetchMyAccounts,
  revealMyAccountPassword,
  type EmployeeAccount
} from "@/api/employee-accounts";
import { useAccountPasswords } from "@/composables/useAccountPasswords";
import PageHeader from "@/components/portal/PageHeader.vue";
import EmptyState from "@/components/portal/EmptyState.vue";

defineOptions({ name: "MyAccounts" });

const loading = ref(false);
const list = ref<EmployeeAccount[]>([]);
const keyword = ref("");
const {
  passwords,
  passwordLoading,
  clearPasswords,
  togglePassword,
  copyPassword
} = useAccountPasswords(revealMyAccountPassword, copyText);

async function loadList() {
  clearPasswords();
  loading.value = true;
  try {
    const res: any = await fetchMyAccounts();
    list.value = (res?.data ?? res) as EmployeeAccount[];
  } catch (e: any) {
    ElMessage.error(e?.message || "加载失败");
  } finally {
    loading.value = false;
  }
}
onMounted(loadList);

const filteredList = computed<EmployeeAccount[]>(() => {
  const kw = keyword.value.trim().toLowerCase();
  if (!kw) return list.value;
  return list.value.filter(
    a =>
      a.name.toLowerCase().includes(kw) ||
      a.username.toLowerCase().includes(kw) ||
      (a.notes || "").toLowerCase().includes(kw) ||
      (a.login_url || "").toLowerCase().includes(kw)
  );
});

async function copyText(text: string, label: string) {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    ElMessage.success(`${label}已复制`);
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand("copy");
      ElMessage.success(`${label}已复制`);
    } catch {
      ElMessage.error("复制失败,请手动复制");
    }
    document.body.removeChild(ta);
  }
}

/**
 * 判断 login_url 字段是否像一个真 URL。
 *
 * 业务上 admin 录入时这一列是自由文本,有人会填「待补充」「联系管理员」之类;
 * 这种情况下显示「打开」按钮 + URL 行会误导,直接隐藏更干净。
 *
 * 规则:无空白 + (http(s):// 开头 OR 含点 + 含 ASCII 字母数字)
 */
function isLikelyUrl(s: string | null | undefined): boolean {
  if (!s) return false;
  const t = s.trim();
  if (!t || /\s/.test(t)) return false;
  if (/^https?:\/\//i.test(t)) return true;
  return /\./.test(t) && /[a-zA-Z0-9]/.test(t);
}

function loginUrlOf(a: EmployeeAccount): string {
  const u = (a.login_url || "").trim();
  if (!u) return "";
  return /^https?:\/\//i.test(u) ? u : `https://${u}`;
}
</script>

<template>
  <div v-loading="loading" class="vault-page">
    <!-- ============== 页头(统一紧凑工具栏) ============== -->
    <PageHeader title="我的账号" subtitle="管理员分配给你的登录凭据" />

    <!-- ============== 工具行(搜索 + 刷新) ============== -->
    <div class="quick-tools">
      <el-input
        v-model="keyword"
        placeholder="搜索 名称 · 登录账号 · 备注 · URL"
        clearable
      >
        <template #prefix>
          <IconifyIconOffline class="qt-icon" icon="ph/magnifying-glass" />
        </template>
      </el-input>
      <el-button @click="loadList">
        <IconifyIconOffline class="qt-refresh-icon" icon="ph/arrow-clockwise" />
        刷新
      </el-button>
    </div>

    <!-- ============== Empty states ============== -->
    <EmptyState
      v-if="!loading && list.length === 0"
      icon="ph/user-circle-minus"
      title="还没有人给你分配账号"
      description="请联系管理员索取"
    />

    <EmptyState
      v-else-if="filteredList.length === 0 && list.length > 0"
      icon="ph/magnifying-glass-minus"
      title="没有符合搜索的账号"
    >
      <el-button @click="keyword = ''">清除搜索</el-button>
    </EmptyState>

    <!-- ============== 网格卡片(auto-fill minmax(280px, 1fr),跟 portal/* 对齐) ============== -->
    <div v-else class="vault-grid">
      <article v-for="a in filteredList" :key="a.id" class="vault-card">
        <!-- 卡片头:账号名 + 打开按钮 -->
        <div class="vc-head">
          <h3 class="vc-name" :title="a.name">{{ a.name }}</h3>
          <a
            v-if="isLikelyUrl(a.login_url)"
            :href="loginUrlOf(a)"
            target="_blank"
            rel="noopener noreferrer"
            class="vc-launch"
            title="新窗口打开登录页"
          >
            <span>打开</span>
            <IconifyIconOffline icon="ph/arrow-square-out-bold" />
          </a>
        </div>

        <!-- 字段沉底区:USER / PASS -->
        <div class="vc-fields">
          <div class="vc-field">
            <span class="vc-flab mono">USER</span>
            <span class="vc-fval mono" :title="a.username">{{
              a.username
            }}</span>
            <button
              class="vc-ibtn"
              type="button"
              title="复制账号"
              @click="copyText(a.username, '账号')"
            >
              <IconifyIconOffline icon="ph/copy" />
            </button>
          </div>
          <div class="vc-field">
            <span class="vc-flab mono">PASS</span>
            <span class="vc-fval mono vc-fval-pwd">
              {{ passwords[a.id] ?? "••••••••" }}
            </span>
            <button
              class="vc-ibtn"
              type="button"
              :title="a.id in passwords ? '隐藏' : '显示'"
              :disabled="passwordLoading[a.id]"
              @click="togglePassword(a.id)"
            >
              <IconifyIconOffline
                :icon="a.id in passwords ? 'ph/eye-slash' : 'ph/eye'"
              />
            </button>
            <button
              class="vc-ibtn"
              type="button"
              title="复制密码"
              :disabled="passwordLoading[a.id]"
              @click="copyPassword(a.id)"
            >
              <IconifyIconOffline icon="ph/copy" />
            </button>
          </div>
        </div>

        <!-- URL 行(可空) -->
        <a
          v-if="isLikelyUrl(a.login_url)"
          :href="loginUrlOf(a)"
          target="_blank"
          rel="noopener noreferrer"
          class="vc-url mono"
          :title="a.login_url"
        >
          <IconifyIconOffline class="vc-url-icon" icon="ph/link" />
          <span>{{ a.login_url }}</span>
        </a>

        <!-- 备注(可空) -->
        <div v-if="a.notes" class="vc-notes">{{ a.notes }}</div>
      </article>
    </div>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * My Accounts · 紧凑列表(STYLE.md §2.2 / §4.2)
 *   - 页面标题走全局 .page-head,不在本页加装饰
 *   - 工具行(搜索 + 刷新)— hairline 工具栏
 *   - 列表 = 网格卡片(auto-fill minmax(300px, 1fr),对齐 portal/tools-list)
 *   - 卡片:surface-panel 承载面 + 字段沉底区,克制强调
 * ============================================================ */
.vault-page {
  padding: 0 48px 64px;
  min-height: 100%;
  position: relative;

  .mono {
    font-family: var(--font-mono);
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
  }
}

/* .page-head 走全局规则(src/style/index.scss) */

/* ---- 工具行(搜索+刷新)---- */
.quick-tools {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 24px;
  padding: 14px 16px;
  background: var(--surface-panel);
  border: 1px solid color-mix(in srgb, var(--line) 86%, transparent);
  border-radius: calc(var(--radius-lg) + 10px);
  box-shadow: var(--shadow-1);

  :deep(.el-input__wrapper) {
    box-shadow: 0 0 0 1px var(--line) inset !important;
    border-radius: calc(var(--radius-lg) + 4px);
    background: var(--surface-panel);
    padding: 0 12px;
    &.is-focus {
      box-shadow:
        0 0 0 1px var(--brand-600) inset,
        0 0 0 3px color-mix(in srgb, var(--brand-600) 12%, transparent) !important;
    }
  }
  :deep(.el-input__inner) {
    height: 38px;
    font-size: 14px;
  }
  :deep(.el-button) {
    min-height: 38px;
    padding: 0 14px;
    border-radius: calc(var(--radius-lg) + 4px);
    font-size: 13.5px;
    font-weight: 600;
  }
}
.qt-icon {
  color: var(--ink-faint);
  margin-right: 4px;
  :deep(svg) {
    width: 14px;
    height: 14px;
  }
}
.qt-refresh-icon {
  margin-right: 4px;
  :deep(svg) {
    width: 14px;
    height: 14px;
    vertical-align: -2px;
  }
}

/* 空态走全局共享组件 <EmptyState> */

/* ---- 卡片网格 ---- */
.vault-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 18px;
}

/* ---- 单张卡片 ---- */
.vault-card {
  position: relative;
  min-height: 184px;
  background: var(--surface-panel);
  border: 1px solid color-mix(in srgb, var(--line) 86%, transparent);
  border-radius: calc(var(--radius-lg) + 8px);
  padding: 22px 22px 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow: hidden;
  box-shadow: var(--shadow-1);
  transition:
    transform 0.22s cubic-bezier(0.16, 1, 0.3, 1),
    border-color 0.18s ease-out,
    box-shadow 0.22s ease-out;

  &:hover {
    transform: translateY(-3px);
    border-color: color-mix(in srgb, var(--brand-600) 42%, var(--line));
    box-shadow: var(--shadow-2);

    .vc-name {
      color: var(--brand-600);
    }
  }
}

.vc-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-top: 0;
  min-width: 0;
}
.vc-name {
  font-family: var(--font-sans);
  font-size: var(--text-md);
  font-weight: 600;
  letter-spacing: -0.005em;
  color: var(--ink-strong);
  margin: 0;
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  line-height: 1.3;
  transition: color 0.15s ease-out;
}
.vc-launch {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
  font-family: var(--font-sans);
  font-size: 13.5px;
  font-weight: 600;
  color: var(--brand-600);
  text-decoration: none;
  min-height: 32px;
  padding: 0 12px;
  border: 1px solid color-mix(in srgb, var(--brand-600) 22%, var(--line));
  border-radius: calc(var(--radius-lg) + 4px);
  background: color-mix(in srgb, var(--brand-600) 7%, var(--surface-panel));
  transition: all 0.12s ease-out;
  :deep(svg) {
    width: 15px;
    height: 15px;
  }

  &:hover {
    color: var(--ink-0);
    background: var(--brand-600);
    border-color: var(--brand-600);
  }
}

/* 字段沉底区:surface-sunken 浅底,hairline 左线 */
.vc-fields {
  background: color-mix(
    in srgb,
    var(--surface-panel) 72%,
    var(--surface-sunken)
  );
  border-left: 2px solid var(--line);
  border-radius: 0 calc(var(--radius-lg) + 4px) calc(var(--radius-lg) + 4px) 0;
  padding: 10px 10px 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.vc-field {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.vc-flab {
  flex-shrink: 0;
  width: 32px;
  font-size: 11px;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--ink-faint);
  font-weight: 500;
}
.vc-fval {
  flex: 1;
  min-width: 0;
  font-size: 14px;
  color: var(--ink-strong);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.vc-fval-pwd {
  letter-spacing: 0.04em;
}
.vc-ibtn {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  background: transparent;
  border: 1px solid transparent;
  border-radius: var(--radius-lg);
  color: var(--ink-muted);
  cursor: pointer;
  transition: all 0.12s ease-out;
  padding: 0;
  :deep(svg) {
    width: 15px;
    height: 15px;
  }

  &:hover {
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
    border-color: color-mix(in srgb, var(--brand-600) 30%, transparent);
    color: var(--brand-600);
  }
}

/* URL 链接行(独立于打开按钮 — 显示完整 URL) */
.vc-url {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13.5px;
  color: var(--ink-muted);
  text-decoration: none;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  letter-spacing: 0.02em;
  transition: color 0.12s ease-out;

  .vc-url-icon {
    flex-shrink: 0;
    :deep(svg) {
      width: 14px;
      height: 14px;
    }
  }
  span {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  &:hover {
    color: var(--brand-600);
    text-decoration: underline;
    text-underline-offset: 2px;
  }
}

/* 备注(可空) */
.vc-notes {
  font-size: 14px;
  line-height: 1.5;
  color: var(--ink-muted);
  padding: 8px 10px;
  background: color-mix(in srgb, var(--warning) 4%, transparent);
  border-left: 2px solid color-mix(in srgb, var(--warning) 35%, transparent);
  border-radius: 0 calc(var(--radius-lg) + 2px) calc(var(--radius-lg) + 2px) 0;
  white-space: pre-wrap;
  word-break: break-word;
}

/* ---------- 手机端 ---------- */
@media (max-width: 720px) {
  .vault-page {
    padding: 0 16px 48px;
  }

  .quick-tools {
    flex-direction: column;
    align-items: stretch;
    padding: 12px;
  }

  /* auto-fill minmax(280px, 1fr) 在窄屏自动变 1 列,无需额外断点 */
}
</style>
