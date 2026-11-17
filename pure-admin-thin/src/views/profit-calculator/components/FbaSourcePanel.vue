<script setup lang="ts">
import { computed, ref } from "vue";
import {
  getMarketTierRows,
  type CalculationResult,
  type WeightMode
} from "../calculator";
import lowImg from "@/assets/fba-rates/eu-fba-lowprice.png";
import stdImg from "@/assets/fba-rates/eu-fba-standard.png";
import frLowImg from "@/assets/fba-rates/fr-fba-lowprice.jpg";
import frStdImg from "@/assets/fba-rates/fr-fba-standard.jpg";

const props = defineProps<{ result: CalculationResult }>();

const viewerOpen = ref(false);
function openViewer() {
  viewerOpen.value = true;
}

const ev = computed(() => props.result.evidence);
const isManual = computed(() => ev.value.fbaSource === "manual");

const sourceImg = computed(() => {
  const key = ev.value.sourceKey;
  if (!key) return null;
  if (ev.value.market === "FR")
    return key.endsWith("low") ? frLowImg : frStdImg;
  return key.endsWith("low") ? lowImg : stdImg;
});

// 计算器的 UK 列 = 英国£;EU 列 = 德国(欧洲整合服务)€
const colLabel = computed(() =>
  ev.value.market === "UK"
    ? "英国(£)"
    : ev.value.market === "FR"
      ? "法国(€)"
      : "德国(€)"
);

const programLabel = (p: string) => (p === "low-price" ? "低价档" : "标准档");
const weightModeLabel = (m: WeightMode) =>
  m === "chargeable" ? "计费重" : "实重";

function money(v: number) {
  return `${props.result.currencySymbol}${v.toFixed(2)}`;
}
function dims(d: { lengthCm: number; widthCm: number; heightCm: number }) {
  return `${d.lengthCm}×${d.widthCm}×${d.heightCm}`;
}

// CA/AU 内置档位表
const tierRows = computed(() => getMarketTierRows(ev.value.market));
const hasLowColumn = computed(() =>
  tierRows.value.some(r => r.lowFee !== undefined)
);
const isMatchedRow = (r: { sizeName: string; tierName: string }) =>
  r.sizeName === ev.value.sizeName && r.tierName === ev.value.tierName;

const thresholdText = computed(() => {
  const e = ev.value;
  const cmp = e.requestedProgram === "low-price" ? "≤" : ">";
  return `售价 ${money(e.priceLocal)} ${cmp} 门槛 ${money(e.thresholdLocal)} → ${programLabel(
    e.requestedProgram
  )}`;
});
</script>

<template>
  <section class="fba-source">
    <div class="src-head">
      <span class="src-title">计费依据</span>
      <span class="src-sub">尾程配送费（FBA）怎么算出来的</span>
    </div>

    <!-- 手动覆盖:不展示自动档信息 -->
    <div v-if="isManual" class="src-manual">
      已使用手动尾程配送费 ·
      {{ money(result.fbaFeeLocal) }}（自动费率表未参与计算）
      <span class="src-manual-hint">(以下自动档依据已停用)</span>
    </div>

    <template v-else>
      <!-- 档位判定 -->
      <dl class="src-facts">
        <div class="fact">
          <dt>匹配档位</dt>
          <dd>
            {{ ev.sizeName }} {{ ev.tierName }}
            <span class="fact-fee">{{ money(ev.feeLocal) }}</span>
          </dd>
        </div>
        <div class="fact">
          <dt>档别判定</dt>
          <dd>
            {{ thresholdText }}
            <span v-if="ev.isFallback" class="fact-flag"
              >低价超档 · 按标准档估算</span
            >
          </dd>
        </div>
        <div class="fact">
          <dt>计费重依据</dt>
          <dd>
            <strong>{{ weightModeLabel(ev.weightMode) }}</strong>
            {{ ev.billableWeightKg.toFixed(3) }} kg
            <span class="fact-aux">
              实重 {{ ev.actualWeightKg.toFixed(3) }} · 体积重
              {{ ev.volumeWeightKg.toFixed(3) }}(÷{{ ev.dimensionalDivisor }})
            </span>
          </dd>
        </div>
      </dl>

      <!-- 资料源:UK/EU 官方截图(读 英国£ / 德国€ 两列) -->
      <div v-if="ev.hasOfficialSource && sourceImg" class="src-doc">
        <img
          :src="sourceImg"
          class="src-img"
          alt="Amazon FBA 欧洲费用价目表"
          @click="openViewer"
        />
        <p class="src-cite">
          来源:Amazon FBA 欧洲费用价目表 · 2026-04-17 生效 · 读
          <strong>{{ colLabel }}</strong> 列 · 命中
          <strong
            >{{ ev.sizeName }} {{ ev.tierName }}
            {{ money(ev.feeLocal) }}</strong
          >
          <span class="src-cite-hint">点击放大看清</span>
        </p>
        <p v-if="ev.market === 'FR'" class="src-cite">
          法国使用独立FR列基础费；未含燃油/物流附加费、仓储及其他附加项。
          <a
            href="https://m.media-amazon.com/images/G/02/sell/images/260410-FBA-Rate-Card-FR.pdf"
            target="_blank"
            rel="noopener noreferrer"
            >官方费率与脚注</a
          >
        </p>
      </div>

      <!-- 资料源:CA/AU 内置档位表 -->
      <div v-else class="src-builtin">
        <p class="src-builtin-note">
          内置档位表(非官方截图,待补{{
            result.evidence.market === "CA" ? "加拿大" : "澳洲"
          }}官方价目表)
        </p>
        <div class="src-table-wrap">
          <table class="src-table">
            <thead>
              <tr>
                <th>档位</th>
                <th>尺寸上限 cm</th>
                <th>重量上限</th>
                <th>计费</th>
                <th class="num">标准费</th>
                <th v-if="hasLowColumn" class="num">低价费</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="(r, i) in tierRows"
                :key="i"
                :class="{ matched: isMatchedRow(r) }"
              >
                <td>{{ r.sizeName }} {{ r.tierName }}</td>
                <td class="mono">{{ dims(r.maxDims) }}</td>
                <td class="mono">≤{{ r.maxWeightKg }} kg</td>
                <td>{{ weightModeLabel(r.weightMode) }}</td>
                <td class="num">{{ money(r.standardFee) }}</td>
                <td v-if="hasLowColumn" class="num">
                  {{ r.lowFee !== undefined ? money(r.lowFee) : "—" }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-if="result.evidence.market === 'CA'" class="src-builtin-foot">
          低价档(售价 &lt; CAD 14)在标准费基础上统一减 CAD 0.80。
        </p>
      </div>
    </template>

    <el-image-viewer
      v-if="viewerOpen && sourceImg"
      :url-list="[sourceImg]"
      teleported
      hide-on-click-modal
      @close="viewerOpen = false"
    />
  </section>
</template>

<style scoped lang="scss">
.fba-source {
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.src-head {
  display: flex;
  gap: 10px;
  align-items: baseline;
  padding: 8px 12px;
  border-bottom: 1px solid var(--line);
}

.src-title {
  color: var(--ink-strong);
  font-size: var(--text-base);
  font-weight: 700;
}

.src-sub {
  color: var(--ink-faint);
  font-size: var(--text-sm);
}

.src-manual {
  padding: 14px;
  color: var(--warning);
  font-size: var(--text-base);
  font-weight: 600;
}

.src-manual-hint {
  color: var(--ink-faint);
  font-weight: 400;
}

.src-facts {
  margin: 0;
  padding: 4px 0;
}

.fact {
  display: grid;
  grid-template-columns: 80px minmax(0, 1fr);
  gap: 10px;
  padding: 6px 12px;
  border-bottom: 1px solid var(--line);

  dt {
    color: var(--ink-muted);
    font-size: var(--text-sm);
  }

  dd {
    margin: 0;
    color: var(--ink-body);
    font-size: var(--text-base);
    line-height: 1.5;

    strong {
      color: var(--ink-strong);
    }
  }
}

.fact-fee {
  margin-left: 6px;
  color: var(--brand-600);
  font-family: var(--font-mono);
  font-weight: 700;
}

.fact-flag {
  display: inline-block;
  margin-left: 6px;
  padding: 1px 7px;
  color: var(--warning);
  font-size: var(--text-xs);
  background: color-mix(in srgb, var(--warning) 12%, var(--surface-panel));
  border-radius: var(--radius-sm);
}

.fact-aux {
  display: block;
  margin-top: 2px;
  color: var(--ink-faint);
  font-family: var(--font-mono);
  font-size: var(--text-sm);
}

.src-doc {
  padding: 10px 12px;
}

.src-img {
  display: block;
  width: auto;
  height: auto;
  max-width: 100%;
  max-height: 400px;
  background: var(--ink-0);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  cursor: zoom-in;
  transition: border-color 0.15s ease;

  &:hover {
    border-color: color-mix(in srgb, var(--brand-600) 40%, var(--line));
  }
}

.src-cite {
  margin: 8px 0 0;
  color: var(--ink-muted);
  font-size: var(--text-sm);
  line-height: 1.5;

  strong {
    color: var(--ink-strong);
  }
}

.src-cite-hint {
  margin-left: 6px;
  color: var(--brand-600);
}

.src-builtin {
  padding: 10px 12px;
}

.src-builtin-note {
  margin: 0 0 8px;
  color: var(--ink-faint);
  font-size: var(--text-sm);
}

.src-table-wrap {
  max-height: 268px;
  overflow: auto;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
}

.src-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--text-sm);

  th,
  td {
    padding: 7px 10px;
    text-align: left;
    border-bottom: 1px solid var(--line);
  }

  thead th {
    position: sticky;
    top: 0;
    z-index: 1;
    color: var(--ink-muted);
    font-weight: 600;
    background: var(--surface-sunken);
  }

  tbody td {
    color: var(--ink-body);
  }

  .num {
    text-align: right;
  }

  .mono {
    font-family: var(--font-mono);
    color: var(--ink-muted);
  }

  tbody tr.matched {
    background: color-mix(in srgb, var(--brand-600) 9%, var(--surface-panel));

    td {
      color: var(--ink-strong);
      font-weight: 600;
    }
  }
}

.src-builtin-foot {
  margin: 8px 0 0;
  color: var(--ink-faint);
  font-size: var(--text-sm);
}
</style>
