<script setup lang="ts">
/**
 * 每日单量库存表 · 店铺清单。
 *
 * 这份清单原本写死在影刀应用变量 `铺货组店铺映射` 里 —— 改一个店铺要进影刀编辑器改流程,
 * 于是线上长期是「这台机器跑一半、那台跑另一半」而谁也说不清全集。搬到这里之后清单只有一份,
 * 后面的取数 / 跑批 / 单店重跑都按它来。
 *
 * 「NAS 目录」列显示的是**跑批真正会用的路径**(固定目录优先,否则按运营名查 nas_account),
 * 解析不出来就当场标红 —— 影刀那边这种情况只会在日志里留一句「没有获取到NAS文件路径」,没人看得见。
 */
import { computed, nextTick, onMounted, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { useUserStoreHook } from "@/store/modules/user";
import PageHeader from "@/components/portal/PageHeader.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import RunBoard from "./RunBoard.vue";
import {
  bulkSetDailySheetEnabled,
  createDailySheetShop,
  deleteDailySheetShop,
  getDailySheetShops,
  getDailySheetSendSetting,
  setDailySheetSendSetting,
  triggerDailySheetRun,
  updateDailySheetShop,
  type DailySheetShop,
  type DailySheetShopPayload,
  type FolderSource
} from "@/api/amz-daily-sheet";

defineOptions({ name: "AmzDailySheet" });

const isAdmin = computed(() =>
  (useUserStoreHook().roles ?? []).includes("admin")
);
const sendToFeishu = ref(false);
const sendOnRestDays = ref(false);
const sendSettingLoaded = ref(false);
const savingSendSetting = ref<"enabled" | "rest_days_enabled" | null>(null);

async function loadSendSetting() {
  try {
    const setting = await getDailySheetSendSetting();
    sendToFeishu.value = setting.enabled;
    sendOnRestDays.value = setting.rest_days_enabled;
    sendSettingLoaded.value = true;
  } catch (error) {
    ElMessage.error(detailOf(error));
  }
}

async function toggleSendSetting(
  field: "enabled" | "rest_days_enabled",
  value: boolean | string | number
) {
  savingSendSetting.value = field;
  try {
    const next = value === true;
    const setting = await setDailySheetSendSetting({ [field]: next });
    sendToFeishu.value = setting.enabled;
    sendOnRestDays.value = setting.rest_days_enabled;
    const label = field === "enabled" ? "每天发送到飞书" : "休息日发送";
    ElMessage.success(`已${next ? "开启" : "关闭"}${label}`);
  } catch (error) {
    ElMessage.error(detailOf(error));
  } finally {
    savingSendSetting.value = null;
  }
}

/** wid → 仓库名,从业务库 `cangku` 现查。原来这里硬编了两个仓,精铺组的 8905 根本不在选项里 */
const warehouses = ref<Record<string, string>>({});
const widOptions = computed(() =>
  Object.entries(warehouses.value).map(([value, name]) => ({
    value,
    label: `${value} · ${name}`
  }))
);
/** 仓库名没查到时不编故事,原样显示 wid */
const widLabel = (row: DailySheetShop) =>
  row.warehouse_name ? `${row.local_wid} · ${row.warehouse_name}` : row.local_wid;

/** CA 站点当天订单要等到 16:30 才齐,早跑会把不全的单量写进表 */
const CA_EARLIEST = "16:30";
const isCanadaShop = (shop: string) => /-CA$/i.test(shop.trim());

const FOLDER_HINT: Record<FolderSource, { text: string; tone: string }> = {
  override: { text: "固定目录", tone: "muted" },
  nas_account: { text: "按运营查得", tone: "ok" },
  missing: { text: "查不到该运营的 NAS 目录", tone: "danger" },
  ambiguous: { text: "该运营有多个 NAS 目录,无法确定", tone: "warning" }
};

/** 后端将来多一种来源时不要把整张表渲染崩掉,如实显示这个未知值 */
function folderHint(source: FolderSource) {
  return FOLDER_HINT[source] ?? { text: source, tone: "warning" };
}

/** 两个视图共用一个工具入口:清单是「配置」,执行记录是「今天跑成什么样」 */
const tab = ref<"shops" | "runs">("shops");

const loading = ref(false);
const rows = ref<DailySheetShop[]>([]);
const keyword = ref("");
const operatorFilter = ref("");
/** 铺货 / 精铺是两条业务线,平时只关心其中一条 —— 52 个店铺混在一起翻起来费劲 */
const lineFilter = ref<"all" | "铺货" | "精铺">("all");
const statusFilter = ref<"all" | "enabled" | "disabled">("all");

/** 勾中的行。批量启停按选中的来,不按筛选结果 —— 筛选一变影响面就跟着变,太容易误伤 */
const selected = ref<DailySheetShop[]>([]);
const bulking = ref(false);
const tableRef = ref<any>(null);

/** 选中的行里,这次操作真会改到几个(已经是目标状态的不算) */
function willChange(enabled: boolean) {
  return selected.value.filter(r => r.enabled !== enabled).length;
}

async function bulkEnabled(enabled: boolean) {
  const rows = selected.value;
  const n = willChange(enabled);
  if (!rows.length) return;
  const word = enabled ? "启用" : "停用";
  if (!n) {
    ElMessage.info(`选中的 ${rows.length} 个店铺已经都是${word}状态了`);
    return;
  }
  try {
    await ElMessageBox.confirm(
      `选中 ${rows.length} 个店铺,其中 ${n} 个会从「${enabled ? "停用" : "启用"}」改成「${word}」。` +
        (enabled ? "启用后定时任务每天会跑它们。" : "停用后定时任务会跳过它们,配置保留。"),
      `批量${word}`,
      { type: enabled ? "info" : "warning", confirmButtonText: `确认${word}` }
    );
  } catch {
    return;                 // 点了取消
  }
  bulking.value = true;
  try {
    const res = await bulkSetDailySheetEnabled({
      ids: rows.map(r => r.id),
      enabled
    });
    ElMessage.success(
      `已${word} ${res.changed} 个店铺` +
        (res.missing?.length ? `(${res.missing.length} 个已被删除,跳过)` : "")
    );
    await load();
    // `reserve-selection` 把勾选按 row-key 记在表格内部。只清我们这份 `selected` 没用 ——
    // 刷完数据表格会把那批勾重新发回来,「已选 N」和勾都赖着不走。得让表格自己清。
    await nextTick();
    tableRef.value?.clearSelection();
    selected.value = [];
  } catch (error) {
    ElMessage.error(detailOf(error));
  } finally {
    bulking.value = false;
  }
}

const drawerVisible = ref(false);
const saving = ref(false);
const editingId = ref<number | null>(null);
const form = reactive<DailySheetShopPayload>({
  shop_name: "",
  operator_name: "",
  folder_override: null,
  local_wid: "15287",
  earliest_run_at: null,
  backfill_cols: null,
  sheet_name: null,
  file_pattern: null,
  sales_scope: "self",
  zero_fill: true,
  enabled: true,
  sort_order: 0,
  remark: null
});

const enabledCount = computed(() => rows.value.filter(r => r.enabled).length);
const brokenCount = computed(
  () => rows.value.filter(r => r.enabled && !r.resolved_folder).length
);

const visibleRows = computed(() => {
  const kw = keyword.value.trim().toLowerCase();
  return rows.value.filter(row => {
    if (operatorFilter.value && row.operator_name !== operatorFilter.value) {
      return false;
    }
    if (lineFilter.value !== "all" && row.business_line !== lineFilter.value) {
      return false;
    }
    if (statusFilter.value === "enabled" && !row.enabled) return false;
    if (statusFilter.value === "disabled" && row.enabled) return false;
    if (!kw) return true;
    return (
      row.shop_name.toLowerCase().includes(kw) ||
      row.operator_name.toLowerCase().includes(kw)
    );
  });
});

const byPinyin = (a: string, b: string) => a.localeCompare(b, "zh-Hans-CN");

/**
 * 运营下拉**按运营小组分组**(演示业务组01 / 演示人员005 / 演示人员046 …)。
 *
 * 小组来自业务库 `amz_shop_list.Marketing_Team`,每次列表现查、门户不存 ——
 * 运维在那边调了组,这里下次刷新就跟上(用户 2026-09-16:「按数据库的来」)。
 * 只列清单里真有店铺的运营,不去 `nas_account` 捞不相干的人。
 * 店铺多的组排前面 —— 每天主要在跑的那几组就在手边。
 */
const operatorGroups = computed(() => {
  const teamOf: Record<string, Set<string>> = {};
  const shops: Record<string, number> = {};
  rows.value.forEach(r => {
    const team = r.team || "未归组";
    (teamOf[team] ??= new Set()).add(r.operator_name);
    shops[team] = (shops[team] ?? 0) + 1;
  });
  return Object.keys(teamOf)
    .sort((a, b) => shops[b] - shops[a] || byPinyin(a, b))
    .map(team => ({
      label: `${team} (${teamOf[team].size})`,
      options: Array.from(teamOf[team]).sort(byPinyin)
    }));
});


function detailOf(error: unknown): string {
  const data = (error as any)?.response?.data;
  return data?.detail || (error as any)?.message || "请求失败";
}

async function load() {
  loading.value = true;
  try {
    const res = await getDailySheetShops();
    rows.value = res.items ?? [];
    warehouses.value = res.warehouses ?? {};
  } catch (error) {
    ElMessage.error(detailOf(error));
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  editingId.value = null;
  Object.assign(form, {
    shop_name: "",
    operator_name: "",
    folder_override: null,
    local_wid: "15287",
    earliest_run_at: null,
    backfill_cols: null,
    sheet_name: null,
    file_pattern: null,
    sales_scope: "self",
    zero_fill: true,
    enabled: true,
    sort_order: rows.value.length,
    remark: null
  });
  drawerVisible.value = true;
}

function openEdit(row: DailySheetShop) {
  editingId.value = row.id;
  Object.assign(form, {
    shop_name: row.shop_name,
    operator_name: row.operator_name,
    folder_override: row.folder_override,
    local_wid: row.local_wid,
    earliest_run_at: row.earliest_run_at,
    backfill_cols: row.backfill_cols,
    sheet_name: row.sheet_name,
    file_pattern: row.file_pattern,
    sales_scope: row.sales_scope,
    zero_fill: row.zero_fill,
    enabled: row.enabled,
    sort_order: row.sort_order,
    remark: row.remark
  });
  drawerVisible.value = true;
}

/** 新增时打出 -CA 就把 16:30 填上 —— 只补空值,不覆盖用户自己改过的时间 */
watch(
  () => form.shop_name,
  shop => {
    if (isCanadaShop(shop) && !form.earliest_run_at) {
      form.earliest_run_at = CA_EARLIEST;
    }
  }
);

async function save() {
  if (!form.shop_name.trim() || !form.operator_name.trim()) {
    ElMessage.warning("店铺和运营都要填");
    return;
  }
  saving.value = true;
  try {
    const payload: DailySheetShopPayload = { ...form };
    if (editingId.value === null) {
      await createDailySheetShop(payload);
    } else {
      await updateDailySheetShop(editingId.value, payload);
    }
    drawerVisible.value = false;
    ElMessage.success("已保存");
    await load();
  } catch (error) {
    ElMessage.error(detailOf(error));
  } finally {
    saving.value = false;
  }
}

/** 行内开关:直接整行提交,失败把开关拨回去 —— 不留一个跟后端不一致的界面 */
async function toggleEnabled(row: DailySheetShop, next: boolean) {
  const before = row.enabled;
  row.enabled = next;
  try {
    await updateDailySheetShop(row.id, {
      shop_name: row.shop_name,
      operator_name: row.operator_name,
      folder_override: row.folder_override,
      local_wid: row.local_wid,
      earliest_run_at: row.earliest_run_at,
      backfill_cols: row.backfill_cols,
      sheet_name: row.sheet_name,
      file_pattern: row.file_pattern,
      sales_scope: row.sales_scope,
      zero_fill: row.zero_fill,
      enabled: next,
      sort_order: row.sort_order,
      remark: row.remark
    });
  } catch (error) {
    row.enabled = before;
    ElMessage.error(detailOf(error));
  }
}

/** 单店立即跑。跑完把视图切到执行记录 —— 结果在那边,留在清单页等于点完没反应 */
async function runOne(row: DailySheetShop) {
  try {
    await triggerDailySheetRun({ shop_name: row.shop_name });
    ElMessage.success(`${row.shop_name} 已加入队列,结果看执行记录`);
    tab.value = "runs";
  } catch (error) {
    ElMessage.error(detailOf(error));
  }
}

async function remove(row: DailySheetShop) {
  try {
    await ElMessageBox.confirm(
      `把 ${row.shop_name} 从清单里删掉?只是不再跑这个店铺,不影响已有的 Excel。`,
      "删除店铺",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" }
    );
  } catch {
    return;
  }
  try {
    await deleteDailySheetShop(row.id);
    ElMessage.success("已删除");
    await load();
  } catch (error) {
    ElMessage.error(detailOf(error));
  }
}

onMounted(() => {
  load();
  loadSendSetting();
});
</script>

<template>
  <div class="ads-page">
    <PageHeader
      title="每日单量库存表"
      subtitle="定时任务按这份清单逐店铺跑,停用的跳过"
    >
      <span class="ads-stat">
        启用 <b>{{ enabledCount }}</b> / {{ rows.length }}
      </span>
      <span v-if="brokenCount" class="ads-stat ads-stat--bad">
        {{ brokenCount }} 个目录解析不出来
      </span>
      <span
        class="ads-send-setting"
        title="开启后，每天表生成成功就由雅典娜发给店铺当前运营；与休息日发送同时开启也只发一份"
      >
        发送到飞书
        <el-switch
          :model-value="sendToFeishu"
          aria-label="每天发送到飞书"
          :disabled="
            !isAdmin || !sendSettingLoaded || savingSendSetting !== null
          "
          :loading="savingSendSetting === 'enabled'"
          @change="toggleSendSetting('enabled', $event)"
        />
      </span>
      <span
        class="ads-send-setting"
        title="按发送当天的公司日历，周末及假期表生成成功后由雅典娜发给店铺当前运营，调休补班不发"
      >
        休息日发送
        <el-switch
          :model-value="sendOnRestDays"
          aria-label="休息日发送"
          :disabled="
            !isAdmin || !sendSettingLoaded || savingSendSetting !== null
          "
          :loading="savingSendSetting === 'rest_days_enabled'"
          @change="toggleSendSetting('rest_days_enabled', $event)"
        />
      </span>
      <!-- 页头只放「看的东西」和 tab 切换:操作放各自的工具栏,
           否则切 tab 时页头右侧的按钮会增减,整块布局跟着跳 -->
      <el-radio-group v-model="tab">
        <el-radio-button value="shops">店铺清单</el-radio-button>
        <el-radio-button value="runs">执行记录</el-radio-button>
      </el-radio-group>
    </PageHeader>

    <RunBoard v-if="tab === 'runs'" :shops="rows" :is-admin="isAdmin" />

    <template v-else>
    <div class="ads-toolbar">
      <el-input
        v-model="keyword"
        class="ads-search"
        placeholder="搜店铺或运营"
        clearable
      />
      <el-select
        v-model="operatorFilter"
        class="ads-filter"
        placeholder="全部运营"
        clearable
        filterable
      >
        <el-option-group
          v-for="group in operatorGroups"
          :key="group.label"
          :label="group.label"
        >
          <el-option
            v-for="name in group.options"
            :key="name"
            :label="name"
            :value="name"
          />
        </el-option-group>
      </el-select>
      <el-radio-group v-model="lineFilter" size="default">
        <el-radio-button value="all">全部</el-radio-button>
        <el-radio-button value="铺货">铺货</el-radio-button>
        <el-radio-button value="精铺">精铺</el-radio-button>
      </el-radio-group>
      <el-radio-group v-model="statusFilter" size="default">
        <el-radio-button value="all">全部</el-radio-button>
        <el-radio-button value="enabled">启用</el-radio-button>
        <el-radio-button value="disabled">停用</el-radio-button>
      </el-radio-group>
      <div class="ads-toolbar-right">
        <!-- 选中才亮:没勾行的时候这两个按钮是没有目标的,与其点了没反应不如不给点 -->
        <template v-if="isAdmin && selected.length">
          <span class="ads-selected">已选 {{ selected.length }}</span>
          <el-button :loading="bulking" @click="bulkEnabled(true)">
            批量启用
          </el-button>
          <el-button :loading="bulking" @click="bulkEnabled(false)">
            批量停用
          </el-button>
        </template>
        <el-button v-if="isAdmin" type="primary" @click="openCreate">
          新增店铺
        </el-button>
      </div>
    </div>

    <EmptyState
      v-if="!loading && !visibleRows.length"
      icon="ph/table"
      title="没有匹配的店铺"
      description="清单为空时,新增一个店铺就能被定时任务扫到"
    >
      <el-button v-if="isAdmin" type="primary" @click="openCreate">
        新增店铺
      </el-button>
    </EmptyState>

    <el-table
      v-else
      ref="tableRef"
      v-loading="loading"
      class="ads-table"
      :data="visibleRows"
      row-key="id"
      @selection-change="rows => (selected = rows)"
    >
      <el-table-column v-if="isAdmin" type="selection" width="44" reserve-selection />

      <el-table-column label="店铺" prop="shop_name" width="120">
        <template #default="{ row }">
          <span class="daily-sheet-code">{{ row.shop_name }}</span>
        </template>
      </el-table-column>

      <el-table-column label="运营" width="100" prop="operator_name" />

      <el-table-column label="组" width="88">
        <template #default="{ row }">
          <span v-if="row.team">{{ row.team }}</span>
          <span v-else class="ads-remark">未归组</span>
        </template>
      </el-table-column>

      <el-table-column label="NAS 目录" min-width="320">
        <template #default="{ row }">
          <div class="ads-folder">
            <span v-if="row.resolved_folder" class="ads-path">
              {{ row.resolved_folder }}
            </span>
            <span v-else class="ads-path ads-path--none">解析不出目录</span>
            <span
              class="ads-tag"
              :class="`ads-tag--${folderHint(row.folder_source).tone}`"
            >
              {{ folderHint(row.folder_source).text }}
            </span>
          </div>
        </template>
      </el-table-column>

      <el-table-column label="本地仓" width="196">
        <template #default="{ row }">
          <span class="daily-sheet-code">{{ widLabel(row) }}</span>
        </template>
      </el-table-column>

      <el-table-column label="最早可跑" width="110">
        <template #default="{ row }">
          <span v-if="row.earliest_run_at" class="ads-tag ads-tag--warning">
            {{ row.earliest_run_at }} 后
          </span>
          <span v-else class="ads-anytime">随时</span>
        </template>
      </el-table-column>

      <el-table-column label="备注" min-width="140">
        <template #default="{ row }">
          <span class="ads-remark">{{ row.remark || "—" }}</span>
        </template>
      </el-table-column>

      <el-table-column label="启用" width="86">
        <template #default="{ row }">
          <el-switch
            :model-value="row.enabled"
            :disabled="!isAdmin"
            @update:model-value="val => toggleEnabled(row, val as boolean)"
          />
        </template>
      </el-table-column>

      <el-table-column v-if="isAdmin" label="操作" width="160" align="right">
        <template #default="{ row }">
          <el-button link type="primary" :disabled="!row.enabled" @click="runOne(row)">
            跑
          </el-button>
          <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
          <el-button link type="danger" @click="remove(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>
    </template>

    <el-drawer
      v-model="drawerVisible"
      :title="editingId === null ? '新增店铺' : '编辑店铺'"
      size="460px"
    >
      <el-form label-position="top" class="ads-form">
        <el-form-item label="店铺">
          <el-input
            v-model="form.shop_name"
            placeholder="完整店铺码,如 DEMO-2E96-UK"
          />
        </el-form-item>

        <el-form-item label="运营">
          <el-select
            v-model="form.operator_name"
            filterable
            allow-create
            default-first-option
            placeholder="选或直接输入姓名"
            class="ads-form-full"
          >
            <el-option-group
              v-for="group in operatorGroups"
              :key="group.label"
              :label="group.label"
            >
              <el-option
                v-for="name in group.options"
                :key="name"
                :label="name"
                :value="name"
              />
            </el-option-group>
          </el-select>
          <div class="ads-help">
            按这个姓名查 nas_account 的个人目录;下拉里是 NAS 上有目录的人
          </div>
        </el-form-item>

        <el-form-item label="固定目录(选填)">
          <el-input
            v-model="form.folder_override"
            placeholder="\\192.0.2.1\i\亚马逊\amz\projects\DEMO-8CA8-DE"
          />
          <div class="ads-help">
            填了就不按运营查 NAS —— 只有放在公共目录、不在个人文件夹里的店铺才需要
          </div>
        </el-form-item>

        <el-form-item label="本地仓 wid">
          <el-select v-model="form.local_wid" class="ads-form-full" filterable>
            <el-option
              v-for="opt in widOptions"
              :key="opt.value"
              :label="opt.label"
              :value="opt.value"
            />
          </el-select>
          <div class="ads-help">
            本地仓库存和采购中两列按这个仓查;精铺组是 8905 演示业务组08,不是演示业务组07
          </div>
        </el-form-item>

        <el-form-item label="最早可跑时间(选填)">
          <el-time-select
            v-model="form.earliest_run_at"
            class="ads-form-full"
            start="00:00"
            end="23:30"
            step="00:30"
            placeholder="随时可跑"
            clearable
          />
          <div class="ads-help">
            留空 = 随时。加拿大站点(店铺码带 -CA)当天订单要
            {{ CA_EARLIEST }} 之后才齐,早跑会把不全的单量写进表
          </div>
        </el-form-item>

        <el-form-item label="回填哪几列(选填)">
          <el-input
            v-model="form.backfill_cols"
            placeholder="留空 = 全部(铺货组)"
          />
          <div class="ads-help">
            精铺组只回填 FBA 那几列:演示人员046
            <code>fba_stock,fba_reserved,fba_in_transit</code>,演示人员005
            <code>fba_stock,fba_reserved</code>。留空等于开放全部 ——
            会把运营自己维护的活公式(在途/本地库存那种 SUMIFS、VLOOKUP)写成静态数字
          </div>
        </el-form-item>

        <el-form-item label="工作表名(选填)">
          <el-input v-model="form.sheet_name" placeholder="日单量" />
          <div class="ads-help">
            留空按「日单量」找。精铺组演示人员004那套叫「日销明细表」
          </div>
        </el-form-item>

        <el-form-item label="文件名模式(选填)">
          <el-input
            v-model="form.file_pattern"
            placeholder="{shop}*单量明细表.xlsx|{shop}*明细表.xlsx"
          />
          <div class="ads-help">
            留空按默认两级规则找。多条用 | 隔开,按顺序命中第一条;{shop} 会换成店铺码
          </div>
        </el-form-item>

        <el-form-item label="销量口径">
          <el-radio-group v-model="form.sales_scope">
            <el-radio-button value="self">只本店</el-radio-button>
            <el-radio-button value="pan_eu">泛欧汇总</el-radio-button>
          </el-radio-group>
          <div class="ads-help">
            泛欧汇总 = 同前缀的欧洲各站点一起算(排除 -UK),欧洲泛欧仓的店铺用
          </div>
        </el-form-item>

        <el-form-item label="当天没订单时">
          <el-switch
            v-model="form.zero_fill"
            active-text="整列填 0"
            inactive-text="跳过不写"
          />
          <div class="ads-help">
            铺货组填 0(表要连续),精铺组跳过 —— 没单的那天不在表上留一列
          </div>
        </el-form-item>

        <el-form-item label="备注(选填)">
          <el-input v-model="form.remark" placeholder="交接说明、暂停原因等" />
        </el-form-item>

        <el-form-item label="状态">
          <el-switch
            v-model="form.enabled"
            active-text="启用"
            inactive-text="停用"
          />
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="drawerVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">
          保存
        </el-button>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
.ads-page {
  padding: 20px 24px 32px;
}

.ads-stat {
  font-size: 13.5px;
  color: var(--ink-muted);

  b {
    font-family: var(--font-mono);
    font-weight: 600;
    color: var(--ink-strong);
  }
}

.ads-stat--bad {
  color: var(--danger);
}

.ads-send-setting {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  white-space: nowrap;
  font-size: var(--text-reading);
  color: var(--ink-body);
}

.ads-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-bottom: 14px;
}

.ads-search {
  width: 220px;
}

.ads-filter {
  width: 160px;
}

.ads-selected {
  align-self: center;
  font-size: 13.5px;
  color: var(--ink-muted);
}

/* 操作靠右:两个 tab 的工具栏都是「筛选在左、操作在右」,切过去不会错位 */
.ads-toolbar-right {
  display: inline-flex;
  gap: 8px;
  margin-left: auto;
}

.ads-table {
  --el-table-border-color: var(--line);

  font-size: 13.5px;
}

.daily-sheet-code {
  font-family: var(--font-mono);
  font-size: var(--text-reading);
  color: var(--ink-strong);
}

.ads-folder {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;
}

.ads-path {
  font-family: var(--font-mono);
  font-size: 13px;
  color: var(--ink-body);
  overflow-wrap: anywhere;
}

.ads-path--none {
  font-family: var(--font-sans);
  color: var(--danger);
}

.ads-tag {
  flex-shrink: 0;
  padding: 1px 6px;
  font-size: 12px;
  border-radius: var(--radius-md);
}

.ads-tag--muted {
  color: var(--ink-muted);
  background: var(--surface-sunken);
}

.ads-tag--ok {
  color: var(--ink-muted);
  background: transparent;
}

.ads-tag--warning {
  color: var(--warning);
  background: color-mix(in srgb, var(--warning) 12%, transparent);
}

.ads-tag--danger {
  color: var(--danger);
  background: color-mix(in srgb, var(--danger) 12%, transparent);
}

.ads-remark {
  font-size: 13.5px;
  color: var(--ink-muted);
}

.ads-anytime {
  font-size: 13.5px;
  color: var(--ink-ghost, var(--ink-muted));
}

.ads-form {
  padding: 0 4px;
}

.ads-form-full {
  width: 100%;
}

.ads-help {
  margin-top: 4px;
  font-size: 13px;
  line-height: 1.5;
  color: var(--ink-muted);
}

@media (max-width: 720px) {
  .ads-page {
    padding: 16px 12px 24px;
  }

  .ads-search,
  .ads-filter {
    width: 100%;
  }
}
</style>
