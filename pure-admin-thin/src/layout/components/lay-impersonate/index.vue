<script setup lang="ts">
/**
 * 导航栏「以员工视角查看」控件(仅管理员、且当前不在视角模式时显示)。
 * 点击 → 选人弹层(拼音搜索)→ 二次确认(act-as 真实生效)→ 进入视角。
 * 退出由顶部横幅(Banner.vue)负责。
 */
import { ref, computed } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { match } from "pinyin-pro";
import UserShared from "~icons/ri/user-shared-2-line";
import { useUserStoreHook } from "@/store/modules/user";
import { useImpersonationStoreHook } from "@/store/modules/impersonation";
import { listEmployees } from "@/api/impersonate";

defineOptions({ name: "LayImpersonate" });

const userStore = useUserStoreHook();
const imp = useImpersonationStoreHook();

const isAdmin = computed(() => (userStore.roles || []).includes("admin"));
// 仅管理员且当前不在视角模式时显示「进入视角」入口
const showControl = computed(() => isAdmin.value && !imp.active);

interface Emp {
  id: number;
  name: string;
  username: string;
  dept: string;
}

const open = ref(false);
const loading = ref(false);
const kw = ref("");
const users = ref<Emp[]>([]);

async function openPicker() {
  open.value = true;
  kw.value = "";
  if (users.value.length > 0) return;
  loading.value = true;
  try {
    const res: any = await listEmployees();
    const list: any[] = res?.data ?? res ?? [];
    users.value = list
      .filter(u => u.is_active && u.username !== userStore.username)
      .map(u => ({
        id: u.id,
        name: u.full_name || u.username,
        username: u.username,
        dept:
          u.departments?.[0]?.name ||
          u.department?.name ||
          (u.role?.code === "admin" ? "管理员" : "")
      }));
  } catch {
    ElMessage.error("加载员工列表失败");
  } finally {
    loading.value = false;
  }
}

const filtered = computed<Emp[]>(() => {
  const q = kw.value.trim().toLowerCase();
  if (!q) return users.value;
  const latin = /[a-z]/.test(q) && !/[一-龥]/.test(q);
  return users.value.filter(u => {
    if (
      u.name.toLowerCase().includes(q) ||
      u.username.toLowerCase().includes(q) ||
      (u.dept || "").toLowerCase().includes(q)
    )
      return true;
    if (latin) {
      const m = match(u.name, q);
      return Array.isArray(m) && m.length > 0;
    }
    return false;
  });
});

async function pick(u: Emp) {
  open.value = false;
  try {
    await ElMessageBox.confirm(
      `你将以「${u.name}」的身份浏览并操作本站。所有动作真实生效,并记录到你(管理员)名下。仅可通过顶部横幅退出。`,
      "进入员工视角",
      {
        confirmButtonText: "进入视角",
        cancelButtonText: "取消",
        type: "warning"
      }
    );
  } catch {
    return;
  }
  try {
    await imp.start(u.id);
  } catch {
    ElMessage.error("进入视角失败,请重试");
  }
}

function initial(name: string) {
  return (name || "?").trim().charAt(0).toUpperCase();
}
</script>

<template>
  <span
    v-if="showControl"
    class="imp-trigger navbar-bg-hover"
    title="以员工视角查看"
    @click="openPicker"
  >
    <IconifyIconOffline :icon="UserShared" />
  </span>

  <el-dialog
    v-model="open"
    title="以员工视角查看"
    width="460px"
    align-center
    append-to-body
    class="imp-dialog"
  >
    <el-input
      v-model="kw"
      placeholder="搜索姓名 / 工号 / 部门(支持拼音)"
      clearable
      class="imp-search"
    >
      <template #prefix>
        <IconifyIconOffline
          icon="ph/magnifying-glass"
          class="imp-search-glyph"
        />
      </template>
    </el-input>

    <div v-loading="loading" class="imp-list">
      <button
        v-for="u in filtered"
        :key="u.id"
        type="button"
        class="imp-row"
        @click="pick(u)"
      >
        <span class="imp-ava">{{ initial(u.name) }}</span>
        <span class="imp-meta">
          <span class="imp-name">{{ u.name }}</span>
          <span class="imp-sub"
            >{{ u.username
            }}<template v-if="u.dept"> · {{ u.dept }}</template></span
          >
        </span>
        <IconifyIconOffline icon="ph/arrow-right" class="imp-go" />
      </button>
      <div v-if="!loading && filtered.length === 0" class="imp-empty">
        没有匹配的员工
      </div>
    </div>
  </el-dialog>
</template>

<style scoped lang="scss">
.imp-trigger {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 30px;
  color: var(--ink-body);
  cursor: pointer;
  border-radius: calc(var(--radius-lg) + 2px);
  transition:
    color 0.15s ease-out,
    background 0.15s ease-out;

  &:hover {
    color: var(--ink-strong);
    background: color-mix(in srgb, var(--brand-600) 5%, transparent);
  }
}

.imp-search {
  margin-bottom: 12px;
  :deep(.el-input__wrapper) {
    box-shadow: 0 0 0 1px var(--line) inset !important;
    border-radius: var(--radius-lg);
    background: var(--surface-base);
    &.is-focus {
      box-shadow: 0 0 0 1px var(--brand-600) inset !important;
    }
  }
  :deep(.el-input__inner) {
    font-size: 13.5px;
    color: var(--ink-strong);
  }
}
.imp-search-glyph {
  width: 15px;
  height: 15px;
  color: var(--ink-faint);
  display: block;
}

.imp-list {
  max-height: 360px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.imp-row {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  padding: 9px 10px;
  background: transparent;
  border: 1px solid transparent;
  border-radius: var(--radius-lg);
  cursor: pointer;
  text-align: left;
  transition:
    background 0.12s ease-out,
    border-color 0.12s ease-out;

  &:hover {
    background: color-mix(in srgb, var(--brand-600) 6%, transparent);
    border-color: color-mix(in srgb, var(--brand-600) 24%, var(--line));
    .imp-go {
      color: var(--brand-600);
      transform: translateX(2px);
    }
  }
}

.imp-ava {
  flex-shrink: 0;
  width: 34px;
  height: 34px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-family: var(--font-mono);
  font-size: 14px;
  font-weight: 700;
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 10%, var(--surface-sunken));
}

.imp-meta {
  display: flex;
  flex-direction: column;
  min-width: 0;
  flex: 1;
}
.imp-name {
  font-size: 14px;
  font-weight: 600;
  color: var(--ink-strong);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.imp-sub {
  font-size: 12.5px;
  color: var(--ink-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.imp-go {
  flex-shrink: 0;
  width: 16px;
  height: 16px;
  color: var(--ink-faint);
  display: block;
  transition:
    color 0.12s ease-out,
    transform 0.12s ease-out;
}
.imp-empty {
  padding: 28px 0;
  text-align: center;
  font-size: 13.5px;
  color: var(--ink-muted);
}
</style>
