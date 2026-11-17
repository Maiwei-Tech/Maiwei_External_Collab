<template>
  <div class="msg-page">
    <SectionCard title="消息列表" flush>
      <template #extra>
        <el-button class="studio-primary" :icon="IconPlus" @click="openCreate">
          新建消息
        </el-button>
      </template>

      <!-- 首次加载:同形状占位行(动效件 ⑥) -->
      <div
        v-if="loading && !rows.length"
        class="tbl-skeleton"
        aria-hidden="true"
      >
        <div v-for="i in 5" :key="i" class="sk-row">
          <span
            class="motion-skeleton sk-cell sk-grow"
            :style="{ maxWidth: `${30 + ((i * 17) % 26)}%` }"
          />
          <span class="motion-skeleton sk-cell" style="width: 110px" />
          <span class="motion-skeleton sk-cell" style="width: 56px" />
          <span class="motion-skeleton sk-cell" style="width: 120px" />
        </div>
      </div>
      <!-- 保存 / 删除后重新取数:旧表格置灰 + inert,等新数据 -->
      <div
        v-else
        :class="['tbl-wrap', { 'is-loading': loading }]"
        :inert="loading"
      >
        <el-table :data="rows" class="studio-table" style="width: 100%">
          <el-table-column
            prop="title"
            label="标题"
            min-width="180"
            show-overflow-tooltip
          />
          <el-table-column
            label="收件范围"
            min-width="140"
            show-overflow-tooltip
          >
            <template #default="{ row }">{{ recipientText(row) }}</template>
          </el-table-column>
          <el-table-column label="状态" width="110">
            <template #default="{ row }">
              <StatusBadge :tone="STATUS_TONE[statusOf(row).type]">
                {{ statusOf(row).label }}
              </StatusBadge>
            </template>
          </el-table-column>
          <el-table-column label="定时" width="170">
            <template #default="{ row }">
              <span v-if="row.publish_at" class="cell-mono">{{
                fmtTime(row.publish_at)
              }}</span>
              <span v-else class="cell-dim">立即</span>
            </template>
          </el-table-column>
          <el-table-column label="弹窗" width="72" align="center">
            <template #default="{ row }">
              <span
                v-if="row.popup"
                class="cell-on"
                role="img"
                title="弹窗提醒"
                aria-label="弹窗提醒"
              >
                <IconifyIconOffline icon="ph/check" />
              </span>
              <span v-else class="cell-dim">—</span>
            </template>
          </el-table-column>
          <el-table-column label="飞书" width="100">
            <template #default="{ row }">
              <StatusBadge v-if="row.feishu_pushed_at" tone="success">
                已推送
              </StatusBadge>
              <StatusBadge v-else-if="row.push_feishu" tone="warning">
                待推送
              </StatusBadge>
              <span v-else class="cell-dim">—</span>
            </template>
          </el-table-column>
          <el-table-column label="创建时间" width="170">
            <template #default="{ row }">
              <span class="cell-mono">{{ fmtTime(row.created_at) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="230" fixed="right">
            <template #default="{ row }">
              <span class="op-cell">
                <button type="button" class="link-btn" @click="openDetail(row)">
                  详情
                </button>
                <button type="button" class="link-btn" @click="openEdit(row)">
                  编辑
                </button>
                <button
                  v-if="row.push_feishu && !row.feishu_pushed_at"
                  type="button"
                  class="link-btn"
                  @click="pushFeishu(row)"
                >
                  补推飞书
                </button>
                <button
                  type="button"
                  class="link-btn is-danger"
                  @click="remove(row)"
                >
                  删除
                </button>
              </span>
            </template>
          </el-table-column>
          <template #empty>
            <EmptyState
              size="compact"
              icon="ri/mail-send-line"
              title="还没有消息"
              description="点右上角「新建消息」发送第一条。"
            />
          </template>
        </el-table>
      </div>
    </SectionCard>

    <!-- 新建 / 编辑(浮动面板,分三段) -->
    <el-drawer
      v-model="dialogVisible"
      class="studio-drawer"
      size="560px"
      append-to-body
      @close="resetForm"
    >
      <template #header>
        <div class="panel-head">
          <h2>{{ form.id ? "编辑消息" : "新建消息" }}</h2>
        </div>
      </template>
      <el-form
        ref="formRef"
        :model="form"
        :rules="rules"
        label-position="top"
        class="edit-form"
      >
        <section class="form-sec">
          <h3 class="form-sec-title">内容</h3>
          <el-form-item label="标题" prop="title">
            <el-input
              v-model="form.title"
              maxlength="100"
              placeholder="如：系统维护通知"
            />
          </el-form-item>
          <el-form-item label="内容" prop="content">
            <el-input
              v-model="form.content"
              type="textarea"
              :rows="6"
              placeholder="正文；以 - 开头的行显示为要点"
            />
          </el-form-item>
        </section>

        <section class="form-sec">
          <h3 class="form-sec-title">收件人</h3>
          <el-form-item label="收件范围" prop="recipient_type">
            <SegmentedControl
              v-model="form.recipient_type"
              :options="RECIPIENT_OPTIONS"
              aria-label="收件范围"
            />
          </el-form-item>
          <el-form-item
            v-if="form.recipient_type === 'dept'"
            label="部门"
            prop="recipient_ids"
          >
            <el-select
              v-model="form.recipient_ids"
              multiple
              filterable
              placeholder="选择部门"
              class="full-width"
            >
              <el-option
                v-for="d in depts"
                :key="d.id"
                :label="d.name"
                :value="d.id"
              />
            </el-select>
          </el-form-item>
          <el-form-item
            v-if="form.recipient_type === 'user'"
            label="用户"
            prop="recipient_ids"
          >
            <el-select
              v-model="form.recipient_ids"
              multiple
              filterable
              placeholder="搜索并选择用户"
              class="full-width"
            >
              <el-option
                v-for="u in users"
                :key="u.id"
                :label="`${u.full_name || u.username}（${u.username}）`"
                :value="u.id"
              />
            </el-select>
          </el-form-item>
        </section>

        <section class="form-sec">
          <h3 class="form-sec-title">发送设置</h3>
          <el-form-item label="定时发布">
            <el-date-picker
              v-model="form.publish_at"
              type="datetime"
              placeholder="留空 = 立即"
              value-format="YYYY-MM-DDTHH:mm:ss"
              format="YYYY-MM-DD HH:mm"
              :clearable="true"
              class="full-width"
            />
          </el-form-item>
          <el-form-item label="弹窗提醒">
            <el-switch v-model="form.popup" aria-label="弹窗提醒" />
            <span class="form-hint inline"
              >开启则用户进门户时弹窗一次（关闭后不再弹）。</span
            >
          </el-form-item>
          <el-form-item label="同步飞书">
            <el-switch v-model="form.push_feishu" aria-label="同步飞书" />
            <span class="form-hint inline"
              >开启且「立即发布」时，创建后自动推飞书；定时消息到点后用「补推飞书」。</span
            >
          </el-form-item>
          <el-form-item label="发布">
            <el-switch v-model="form.is_active" aria-label="发布" />
            <span class="form-hint inline">关闭则保存为草稿，不发给用户。</span>
          </el-form-item>
        </section>
      </el-form>
      <template #footer>
        <el-button class="studio-ghost" @click="dialogVisible = false">
          取消
        </el-button>
        <el-button class="studio-primary" :loading="saving" @click="submit">
          {{ form.id ? "保存" : "发送" }}
        </el-button>
      </template>
    </el-drawer>

    <!-- 阅读情况(只读浮动面板) -->
    <el-drawer
      v-model="detailVisible"
      class="studio-drawer"
      size="560px"
      append-to-body
    >
      <template #header>
        <div class="panel-head">
          <h2>阅读情况</h2>
          <p>{{ detailTitle }}</p>
        </div>
      </template>
      <div v-if="detailLoading || !detail" class="rd" aria-hidden="true">
        <span class="motion-skeleton sk-metrics" />
        <span class="motion-skeleton sk-seg" />
        <span
          v-for="i in 5"
          :key="i"
          class="motion-skeleton sk-line"
          :style="{ width: `${50 + ((i * 13) % 40)}%` }"
        />
      </div>
      <div v-else class="rd">
        <MetricGrid plain>
          <MetricCard label="应读" :value="detail.total" />
          <MetricCard label="已读" :value="detail.read_count" />
          <MetricCard
            label="未读"
            :value="detail.unread_count"
            :tone="detail.unread_count ? 'warning' : 'default'"
          />
        </MetricGrid>

        <SegmentedControl
          v-model="detailTab"
          :options="[
            { label: '未读', value: 'unread', count: detail.unread_count },
            { label: '已读', value: 'read', count: detail.read_count }
          ]"
          aria-label="阅读状态"
        />

        <Transition name="motion-swap" mode="out-in">
          <div v-if="detailTab === 'unread'" key="unread">
            <EmptyState
              v-if="!detail.unread.length"
              size="compact"
              icon="ph/check-circle"
              title="全部已读"
            />
            <el-table v-else :data="detail.unread" class="studio-table">
              <el-table-column type="index" label="#" width="50" />
              <el-table-column label="姓名" min-width="140">
                <template #default="{ row }">{{
                  row.full_name || row.username
                }}</template>
              </el-table-column>
              <el-table-column prop="username" label="账号" min-width="120">
                <template #default="{ row }">
                  <span class="cell-mono">{{ row.username }}</span>
                </template>
              </el-table-column>
            </el-table>
          </div>
          <div v-else key="read">
            <EmptyState
              v-if="!detail.read.length"
              size="compact"
              icon="ri/eye-line"
              title="还没有人阅读"
            />
            <el-table v-else :data="detail.read" class="studio-table">
              <el-table-column type="index" label="#" width="50" />
              <el-table-column label="姓名" min-width="120">
                <template #default="{ row }">{{
                  row.full_name || row.username
                }}</template>
              </el-table-column>
              <el-table-column prop="username" label="账号" min-width="110">
                <template #default="{ row }">
                  <span class="cell-mono">{{ row.username }}</span>
                </template>
              </el-table-column>
              <el-table-column label="阅读时间" width="170">
                <template #default="{ row }">
                  <span class="cell-mono">{{ fmtTime(row.read_at) }}</span>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </Transition>
      </div>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, onMounted } from "vue";
import { ElMessage, ElMessageBox, type FormInstance } from "element-plus";
import { http } from "@/utils/http";
import {
  listMessages,
  createMessage,
  updateMessage,
  deleteMessage,
  getMessageReads,
  pushMessageFeishu,
  type Message,
  type MessageReads
} from "@/api/message";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";

defineOptions({ name: "PortalAdminMessages" });

// el-button 的 :icon 要组件;在这里建一次,别在模板里每次渲染都新建
const IconPlus = useRenderIcon("ph/plus");

// statusOf 的 type(沿用 el-tag 的取值)→ StatusBadge 的 tone
const STATUS_TONE = {
  success: "success",
  warning: "warning",
  info: "neutral"
} as const;

// 收件范围:原 el-radio-group 的三个选项,换成分段控件
const RECIPIENT_OPTIONS = [
  { label: "全员", value: "all" },
  { label: "指定部门", value: "dept" },
  { label: "指定用户", value: "user" }
] as const;

const rows = ref<Message[]>([]);
const loading = ref(false);
const dialogVisible = ref(false);
const saving = ref(false);
const formRef = ref<FormInstance>();

const depts = ref<{ id: number; name: string }[]>([]);
const users = ref<{ id: number; username: string; full_name?: string }[]>([]);

const form = reactive({
  id: 0,
  title: "",
  content: "",
  recipient_type: "all" as "all" | "dept" | "user",
  recipient_ids: [] as number[],
  popup: false,
  push_feishu: false,
  is_active: true,
  publish_at: "" as string
});

const rules = {
  title: [{ required: true, message: "请输入标题", trigger: "blur" }],
  content: [{ required: true, message: "请输入内容", trigger: "blur" }],
  recipient_ids: [
    {
      validator: (_r: any, _v: any, cb: any) => {
        if (
          form.recipient_type !== "all" &&
          (!form.recipient_ids || !form.recipient_ids.length)
        )
          cb(new Error("请选择收件人"));
        else cb();
      },
      trigger: "change"
    }
  ]
};

function fmtTime(s?: string | null): string {
  if (!s) return "—";
  try {
    return new Date(s).toLocaleString("zh-CN", { hour12: false });
  } catch {
    return s;
  }
}

function statusOf(row: Message): {
  label: string;
  type: "success" | "info" | "warning";
} {
  if (!row.is_active) return { label: "草稿", type: "info" };
  if (row.publish_at && new Date(row.publish_at).getTime() > Date.now())
    return { label: "待发布", type: "warning" };
  return { label: "已发布", type: "success" };
}

function recipientText(row: Message): string {
  if (row.recipient_type === "all") return "全员";
  const ids = row.recipient_ids || [];
  if (row.recipient_type === "dept") {
    const names = ids
      .map(id => depts.value.find(d => d.id === id)?.name || id)
      .join("、");
    return `部门:${names || "—"}`;
  }
  const names = ids
    .map(id => {
      const u = users.value.find(x => x.id === id);
      return u ? u.full_name || u.username : id;
    })
    .join("、");
  return `用户:${names || "—"}`;
}

async function load() {
  loading.value = true;
  try {
    const res: any = await listMessages();
    rows.value = res.data ?? res ?? [];
  } catch {
    ElMessage.error("加载消息失败");
  } finally {
    loading.value = false;
  }
}

async function loadOptions() {
  try {
    const [deptRes, usersRes]: any[] = await Promise.all([
      http.request<any>("get", "/api/departments/tree"),
      http.request<any>("get", "/api/users")
    ]);
    const flat: { id: number; name: string }[] = [];
    const walk = (arr: any[]) => {
      for (const n of arr || []) {
        flat.push({ id: n.id, name: n.name });
        if (n.children?.length) walk(n.children);
      }
    };
    walk((deptRes as any).data ?? deptRes ?? []);
    depts.value = flat;
    const usersData =
      (usersRes as any).data?.data ?? (usersRes as any).data ?? usersRes;
    users.value = (usersData as any[]).map(u => ({
      id: u.id,
      username: u.username,
      full_name: u.full_name
    }));
  } catch {
    /* 选项加载失败不阻断 */
  }
}

function resetForm() {
  form.id = 0;
  form.title = "";
  form.content = "";
  form.recipient_type = "all";
  form.recipient_ids = [];
  form.popup = false;
  form.push_feishu = false;
  form.is_active = true;
  form.publish_at = "";
  formRef.value?.clearValidate();
}

function openCreate() {
  resetForm();
  dialogVisible.value = true;
}

function openEdit(row: Message) {
  form.id = row.id;
  form.title = row.title;
  form.content = row.content;
  form.recipient_type = row.recipient_type;
  form.recipient_ids = [...(row.recipient_ids || [])];
  form.popup = row.popup;
  form.push_feishu = row.push_feishu;
  form.is_active = row.is_active;
  form.publish_at = row.publish_at ? row.publish_at.slice(0, 19) : "";
  dialogVisible.value = true;
}

async function submit() {
  if (!formRef.value) return;
  await formRef.value.validate();
  saving.value = true;
  const wasFeishu = form.push_feishu; // 飞书后台异步推,稍后再刷新一次看「已推」
  try {
    const payload = {
      title: form.title,
      content: form.content,
      recipient_type: form.recipient_type,
      recipient_ids: form.recipient_type === "all" ? null : form.recipient_ids,
      popup: form.popup,
      push_feishu: form.push_feishu,
      is_active: form.is_active,
      publish_at: form.publish_at || null
    };
    if (form.id) {
      await updateMessage(form.id, payload);
      ElMessage.success("已保存");
    } else {
      await createMessage(payload);
      ElMessage.success("已发送");
    }
    dialogVisible.value = false;
    await load();
    if (wasFeishu) setTimeout(load, 2500); // 飞书后台推送后刷新状态
  } catch (e: any) {
    ElMessage.error(e?.message || "保存失败");
  } finally {
    saving.value = false;
  }
}

async function remove(row: Message) {
  try {
    await ElMessageBox.confirm(`确定删除消息「${row.title}」?`, "提示", {
      type: "warning"
    });
    await deleteMessage(row.id);
    ElMessage.success("已删除");
    await load();
  } catch (e: any) {
    if (e !== "cancel") ElMessage.error(e?.message || "删除失败");
  }
}

async function pushFeishu(row: Message) {
  try {
    await pushMessageFeishu(row.id);
    ElMessage.success("已在后台推送飞书,稍后送达");
    setTimeout(load, 2500); // 稍后刷新看「已推」状态
  } catch (e: any) {
    ElMessage.error(e?.message || "推送失败");
  }
}

// 阅读情况
const detailVisible = ref(false);
const detailLoading = ref(false);
const detailTitle = ref("");
const detailTab = ref<"unread" | "read">("unread");
const detail = ref<MessageReads | null>(null);

async function openDetail(row: Message) {
  detailTitle.value = row.title;
  detailTab.value = "unread";
  detail.value = null;
  detailVisible.value = true;
  detailLoading.value = true;
  try {
    const res: any = await getMessageReads(row.id);
    detail.value = (res.data ?? res) as MessageReads;
  } catch {
    ElMessage.error("加载阅读情况失败");
    detailVisible.value = false;
  } finally {
    detailLoading.value = false;
  }
}

onMounted(() => {
  load();
  loadOptions();
});
</script>

<style scoped lang="scss">
/* ============================================================
 * 消息发送 · 列表 / 管理页(STYLE.md §4.2),挂在「公告 / 消息」页的分段控件下
 *   SectionCard flush + studio-table → 新建 / 编辑、阅读情况都用浮动面板
 * ============================================================ */

/* ---------- 列表:SectionCard flush + studio-table ---------- */
.tbl-wrap {
  transition: opacity var(--motion-fast) var(--ease-out);

  &.is-loading {
    opacity: 0.55;
  }

  /* el-table 的空态容器默认 50% 宽 + 60px 行高,会把 EmptyState 挤窄、撑高 */
  :deep(.el-table__empty-text) {
    width: 100%;
    line-height: normal;
  }
}

.cell-mono {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  font-variant-numeric: tabular-nums;
  color: var(--ink-muted);
}

.cell-dim {
  color: var(--ink-muted);
}

.op-cell {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 2px;
  align-items: center;
}

/* 行尾操作:中性文字按钮,和店铺 / 员工页一致;品牌蓝不给行内操作,删除只在悬停时变红 */
.link-btn {
  padding: 4px 6px;
  font-family: inherit;
  font-size: var(--text-sm);
  font-weight: 500;
  color: var(--ink-muted);
  white-space: nowrap;
  cursor: pointer;
  background: none;
  border: 0;
  border-radius: var(--radius-control);
  transition:
    color var(--motion-fast) var(--ease-out),
    background-color var(--motion-fast) var(--ease-out);

  &:hover {
    color: var(--ink-strong);
    background: var(--surface-sunken);
  }

  &.is-danger:hover {
    color: var(--danger-ink);
    background: var(--danger-bg);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 1px;
  }
}

/* 首次加载占位行 */
.tbl-skeleton {
  padding: 4px 0 8px;
  border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
}

.sk-row {
  display: flex;
  gap: 16px;
  align-items: center;
  padding: 14px 16px;

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
  }
}

.sk-cell {
  flex: none;
  height: 13px;
  border-radius: var(--radius-md);
}

.sk-grow {
  flex: 1 1 auto;
}

/* ---------- 浮动面板(teleport 到 body 后仍带本组件的 scoped 哈希) ---------- */
.panel-head {
  h2 {
    margin: 0;
    font-size: var(--text-md);
    font-weight: 600;
    line-height: 1.4;
    color: var(--ink-strong);
  }

  p {
    margin: 2px 0 0;
    font-size: var(--text-reading);
    font-weight: 400;
    color: var(--ink-muted);
    letter-spacing: 0;
    overflow-wrap: anywhere;
  }
}

.edit-form {
  display: grid;
  gap: 8px;
}

.form-sec + .form-sec {
  padding-top: 16px;
  border-top: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
}

.form-sec-title {
  margin: 0 0 12px;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--ink-muted);
}

.form-hint {
  width: 100%;
  margin-top: 4px;
  font-size: var(--text-reading);
  line-height: 1.5;
  color: var(--ink-muted);

  &.inline {
    width: auto;
    margin: 0 0 0 10px;
  }

  code {
    padding: 0 4px;
    font-family: var(--font-mono);
    color: var(--ink-body);
    background: var(--surface-sunken);
    border-radius: var(--radius-md);
  }
}

.full-width {
  width: 100%;
}

/* 阅读情况 */
.rd {
  display: grid;
  gap: 16px;
}

.sk-metrics {
  height: 64px;
}

.sk-seg {
  width: 180px;
  height: 36px;
}

.sk-line {
  height: 13px;
  border-radius: var(--radius-md);
}

.cell-on {
  display: inline-grid;
  place-items: center;
  font-size: 16px;
  color: var(--ink-strong);
}
</style>
