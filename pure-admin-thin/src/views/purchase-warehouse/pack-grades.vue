<script setup lang="ts">
/**
 * 打包难度(产品评级)—— 批量补录老品。
 *
 * ## 这个页存在的理由
 *
 * 难度是质检时一个个填的,新流程 2026-08 才跑起来,库里只有个位数的行;
 * 而出库在发的 9000+ 个老品 SKU **一个都没有评级**。运营那份 BI 需求里
 * 「所有的产品统计时需按产品评级分类统计」出现了三次 —— 不把老品补上,
 * 那些图全是一根「未评级」的柱子。一个个填 9000 个不现实,所以走 Excel。
 *
 * ## 主流程只有一条:导出 → 填 → 导回来
 *
 * 按 STYLE.md §4.3「主操作只有一个,其它操作降噪」:两个主按钮在 toolbar,
 * 下面的表只是「填完看一眼对不对」,不是这一页的主角。
 */
import { ref, computed, onMounted } from "vue";
import { ElMessage } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import {
  listPackGrades,
  fetchGradeTemplate,
  importPackGrades,
  type PackGrade,
  type ImportResult
} from "@/api/warehouse-pack-grades";

defineOptions({ name: "WarehousePackGrades" });

const rows = ref<PackGrade[]>([]);
const loading = ref(false);
const keyword = ref("");

/** 导出取近多少天发过的 SKU。90 天是个起步值,货季长的可以调大 */
const days = ref(90);
const exporting = ref(false);
const importing = ref(false);
const fileInput = ref<HTMLInputElement>();

/** 上一次导入的结果 —— 停在页面上,别用 toast 一闪而过(错误要照着行号回表里改) */
const lastImport = ref<ImportResult | null>(null);

async function load() {
  loading.value = true;
  try {
    rows.value =
      (await listPackGrades(keyword.value.trim() || undefined)) ?? [];
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "加载失败");
  } finally {
    loading.value = false;
  }
}

const isEmpty = computed(() => !loading.value && rows.value.length === 0);

/**
 * 导出待填表。
 *
 * 🔴 导的是「**该填哪些**」不是「已经填了哪些」—— 已填的只有个位数,拿到手没法用。
 *    清单来自出库实际发过的货,**按发货次数倒序**:填了前 200 个就覆盖掉大部分
 *    出货量,统计立刻就有分类,不用等 9000 个填完。
 */
async function exportTemplate() {
  exporting.value = true;
  try {
    const blob = await fetchGradeTemplate(days.value);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `打包难度待填表-近${days.value}天.xlsx`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    ElMessage.success("已下载。在「打包难度」那一列填 1-10,填多少算多少");
  } catch (e: any) {
    ElMessage.error(`导出失败: ${e?.message || e}`);
  } finally {
    exporting.value = false;
  }
}

function pickFile() {
  fileInput.value?.click();
}

async function onFilePicked(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = ""; // 同一个文件改完再传一次也要能触发 change
  if (!file) return;

  importing.value = true;
  lastImport.value = null;
  try {
    const res = await importPackGrades(file);
    lastImport.value = res;
    if (res.failed) {
      ElMessage.warning(
        `写入 ${res.ok} 条,有 ${res.failed} 条没通过,见下面的清单`
      );
    } else {
      ElMessage.success(`写入 ${res.ok} 条,跳过 ${res.skipped} 条没填的`);
    }
    await load();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "导入失败");
  } finally {
    importing.value = false;
  }
}

onMounted(load);
</script>

<template>
  <div class="pg-page">
    <PageHeader
      title="打包难度"
      subtitle="产品评级 1-10 · 批量补录老品，BI 按它分类统计"
    >
      <el-button text :loading="loading" @click="load">刷新</el-button>
    </PageHeader>

    <!-- 主流程只有一条:导出 → 填 → 导回来。两个主按钮放同一条 toolbar -->
    <div class="pg-bar">
      <span class="pg-step">
        导出近
        <el-input-number
          v-model="days"
          :min="1"
          :max="3650"
          :controls="false"
          size="small"
          class="pg-days"
        />
        天发过的 SKU
      </span>
      <el-button type="primary" :loading="exporting" @click="exportTemplate">
        导出待填表
      </el-button>
      <span class="pg-arrow">→ 填「打包难度」列 →</span>
      <el-button :loading="importing" @click="pickFile">导入填好的表</el-button>
      <input
        ref="fileInput"
        type="file"
        accept=".xlsx"
        class="pg-file"
        @change="onFilePicked"
      />
      <span class="pg-sp" />
      <el-input
        v-model="keyword"
        placeholder="搜 SKU"
        clearable
        class="pg-search"
        @keyup.enter="load"
        @clear="load"
      />
    </div>

    <p class="pg-tip">
      表里<b>只填「打包难度」那一列</b>（1-10 的整数），填多少算多少 ——
      <b>留空的行不会被清空</b>。按发货次数排了序，从上往下填最划算。
    </p>

    <!-- 导入结果停在页面上,不用 toast:错误要照着行号回 Excel 里改 -->
    <div v-if="lastImport" class="pg-result">
      <div class="pg-nums">
        <span class="ok">写入 {{ lastImport.ok }}</span>
        <span>跳过 {{ lastImport.skipped }}（没填）</span>
        <span :class="{ bad: lastImport.failed > 0 }">
          没通过 {{ lastImport.failed }}
        </span>
      </div>
      <ul v-if="lastImport.errors.length" class="pg-errs">
        <li v-for="(e, i) in lastImport.errors" :key="i">{{ e }}</li>
        <li v-if="lastImport.failed > lastImport.errors.length" class="faint">
          还有 {{ lastImport.failed - lastImport.errors.length }} 条没列出来
        </li>
      </ul>
    </div>

    <div class="pg-table-wrap">
      <el-table
        v-loading="loading"
        :data="rows"
        class="pg-table"
        height="100%"
        size="default"
      >
        <el-table-column label="SKU" min-width="180">
          <template #default="{ row }">
            <span class="mono">{{ row.sku }}</span>
          </template>
        </el-table-column>

        <el-table-column label="打包难度" width="110" align="right">
          <template #default="{ row }">
            <span class="mono strong">{{ row.grade ?? "—" }}</span>
          </template>
        </el-table-column>

        <el-table-column label="备注" min-width="200">
          <template #default="{ row }">
            <span v-if="row.note">{{ row.note }}</span>
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <el-table-column label="谁填的" width="120">
          <template #default="{ row }">
            <span v-if="row.updated_by_name">{{ row.updated_by_name }}</span>
            <span v-else class="faint">—</span>
          </template>
        </el-table-column>

        <el-table-column label="更新时间" width="170">
          <template #default="{ row }">
            <span class="mono faint">
              {{ (row.updated_at || "").replace("T", " ").slice(0, 16) || "—" }}
            </span>
          </template>
        </el-table-column>

        <template #empty>
          <div v-if="isEmpty" class="pg-empty">
            还没有任何 SKU 填过难度。先「导出待填表」，填完导回来。
          </div>
        </template>
      </el-table>
    </div>
  </div>
</template>

<style scoped lang="scss">
.pg-page {
  display: flex;
  flex-direction: column;
  height: 100%;
  padding: 0 16px 16px;
}

/* 主流程那一条:导出 → 填 → 导入,顺序就是视觉顺序 */
.pg-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  padding: 12px 0;
}

.pg-step {
  display: flex;
  gap: 6px;
  align-items: center;
  font-size: 14px;
  color: var(--ink-body);
}

.pg-days {
  width: 68px;
}

.pg-arrow {
  font-size: 13.5px;
  color: var(--ink-muted);
}

.pg-sp {
  flex: 1;
}

.pg-search {
  width: 200px;
}

/* 原生 file input 藏起来,点击由上面那个按钮代理 */
.pg-file {
  display: none;
}

.pg-tip {
  padding: 10px 12px;
  margin: 0 0 12px;
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--ink-body);
  background: var(--surface-panel);
  border-radius: 8px;
}

/* 导入结果:停在页面上而不是 toast —— 错误要照着行号回 Excel 里改 */
.pg-result {
  padding: 10px 12px;
  margin-bottom: 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
}

.pg-nums {
  display: flex;
  gap: 16px;
  font-size: 14px;

  .ok {
    font-weight: 600;
    color: var(--success);
  }

  .bad {
    font-weight: 600;
    color: var(--danger);
  }
}

.pg-errs {
  max-height: 180px;
  padding-left: 18px;
  margin: 8px 0 0;
  overflow-y: auto;
  font-size: 13.5px;
  line-height: 1.8;
  color: var(--danger);
}

.pg-table-wrap {
  flex: 1;
  min-height: 0;
}

.pg-empty {
  padding: 28px 16px;
  font-size: 13.5px;
  color: var(--ink-muted);
}

.mono {
  font-family: var(--font-mono);
}

.strong {
  font-weight: 600;
  color: var(--ink-strong);
}

.faint {
  color: var(--ink-muted);
}
</style>
