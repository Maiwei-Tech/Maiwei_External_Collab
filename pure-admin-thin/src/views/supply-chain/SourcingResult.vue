<script setup lang="ts">
import { computed } from "vue";
import type { Asset, Candidate, Requirements } from "@/api/supply-chain";
import {
  candidateMeasurements,
  displayValue,
  editableRequirements,
  requirementLabels,
  requirementNoteLabel,
  safeExternalUrl,
  type RequirementMode
} from "./logic";
import AssetImage from "./AssetImage.vue";
const props = defineProps<{
  candidate: Candidate;
  requirements: Requirements;
  entryMode: RequirementMode;
  assets: Asset[];
}>();
const emit = defineEmits<{ openAsset: [asset: Asset] }>();
const measurements = computed(() => candidateMeasurements(props.candidate));
const requirementsView = computed(() =>
  editableRequirements(props.requirements, props.entryMode)
);
const evidence = computed(() =>
  props.assets.filter(asset =>
    props.candidate.evidence_asset_ids?.includes(asset.id)
  )
);
const photos = computed(() =>
  props.assets.filter(asset =>
    props.candidate.photo_asset_ids?.includes(asset.id)
  )
);
</script>

<template>
  <section class="sc-result" aria-label="供应商方案与产品需求">
    <div class="sc-result-heading">
      <div>
        <strong>{{
          candidate.components?.length
            ? "多供应商组合采购方案"
            : displayValue(candidate.supplier_name)
        }}</strong
        ><span v-if="!candidate.components?.length" class="sc-muted">{{
          displayValue(candidate.platform)
        }}</span>
      </div>
      <a
        v-if="safeExternalUrl(candidate.url)"
        :href="safeExternalUrl(candidate.url)"
        target="_blank"
        rel="noopener noreferrer"
        class="sc-link"
        >查看采购链接</a
      >
    </div>
    <div class="sc-result-commercial">
      <div>
        <span class="sc-muted">{{
          candidate.components?.length
            ? "整套含物流成本（每套）"
            : "含物流成本（每件）"
        }}</span
        ><strong
          >{{ displayValue(candidate.price) }}
          <small>{{ candidate.currency }}</small></strong
        >
      </div>
      <div v-if="!candidate.components?.length">
        <span class="sc-muted">起订量</span
        ><strong>{{ displayValue(candidate.moq) }} <small>件</small></strong>
      </div>
      <div v-if="!candidate.components?.length">
        <span class="sc-muted">交期</span
        ><strong
          >{{ displayValue(candidate.lead_days) }} <small>天</small></strong
        >
      </div>
    </div>
    <section
      v-for="(part, index) in candidate.components || []"
      :key="index"
      class="sc-result-evidence"
    >
      <h4>采购子品 {{ index + 1 }} · {{ part.product_name }}</h4>
      <dl class="sc-facts">
        <dt>供应商</dt>
        <dd>
          {{ displayValue(part.supplier_name) }} ·
          {{ displayValue(part.platform) }}
        </dd>
        <dt>采购规格</dt>
        <dd>{{ displayValue(part.sku_spec) }}</dd>
        <dt>单价 × 每套用量</dt>
        <dd>
          {{ displayValue(part.product_price) }} 元 × {{ part.quantity }} 件
        </dd>
        <dt>起订量／交期</dt>
        <dd>
          {{ displayValue(part.moq) }} 件／{{ displayValue(part.lead_days) }} 天
        </dd>
        <dt>采购链接</dt>
        <dd>
          <a
            v-if="safeExternalUrl(part.url)"
            :href="safeExternalUrl(part.url)"
            target="_blank"
            rel="noopener noreferrer"
            class="sc-link"
            >{{ part.url }}</a
          ><span v-else>未提供</span>
        </dd>
      </dl>
    </section>
    <div class="sc-result-comparison">
      <section>
        <h4>运营产品需求</h4>
        <dl class="sc-facts">
          <template
            v-for="key in [
              requirementNoteLabel(entryMode),
              ...requirementLabels
            ]"
            :key="key"
          >
            <dt>{{ key }}</dt>
            <dd>{{ displayValue(requirementsView[key]) }}</dd>
          </template>
        </dl>
      </section>
      <section>
        <h4>供应商规格与测量</h4>
        <dl class="sc-facts">
          <dt>采购商品规格</dt>
          <dd>{{ displayValue(candidate.sku_spec) }}</dd>
          <template
            v-if="
              candidate.product_price != null ||
              candidate.purchase_freight != null
            "
          >
            <dt>
              {{
                candidate.components?.length
                  ? "整套商品成本（不含物流）"
                  : "商品单价（不含物流）"
              }}
            </dt>
            <dd>
              {{ displayValue(candidate.product_price) }}
              {{ candidate.currency }} /
              {{ candidate.components?.length ? "套" : "件" }}
            </dd>
            <dt>采购物流费</dt>
            <dd>
              {{ displayValue(candidate.purchase_freight) }}
              {{ candidate.currency }} /
              {{ candidate.components?.length ? "套" : "件" }}
            </dd>
          </template>
          <template v-for="item in measurements" :key="item.label">
            <dt>{{ item.label }}长 × 宽 × 高</dt>
            <dd class="sc-measure-value">{{ item.dimensions }}</dd>
            <dt>{{ item.weightLabel }}</dt>
            <dd class="sc-measure-value">{{ item.weight }}</dd>
          </template>
          <dt>测量依据</dt>
          <dd>{{ displayValue(candidate.measure_source) }}</dd>
          <dt>供应商备注</dt>
          <dd>{{ displayValue(candidate.notes) }}</dd>
        </dl>
      </section>
    </div>
    <section v-if="photos.length" class="sc-result-evidence">
      <h4>
        实拍图 <span class="sc-muted">{{ photos.length }} 张</span>
      </h4>
      <div v-for="asset in photos" :key="asset.id" class="sc-evidence">
        <AssetImage :asset-id="asset.id" :alt="asset.filename" />
        <el-button text @click="emit('openAsset', asset)">{{
          asset.filename
        }}</el-button>
      </div>
    </section>
    <section class="sc-result-evidence">
      <h4>
        报价与测量凭证 <span class="sc-muted">{{ evidence.length }} 份</span>
      </h4>
      <div v-for="asset in evidence" :key="asset.id" class="sc-evidence">
        <AssetImage
          v-if="asset.mime.startsWith('image/')"
          :asset-id="asset.id"
          :alt="asset.filename"
        />
        <el-button text @click="emit('openAsset', asset)">{{
          asset.filename
        }}</el-button>
        <span v-if="asset.is_historical" class="sc-muted">历史凭证</span>
      </div>
      <p v-if="!evidence.length" class="sc-muted">未提供凭证</p>
    </section>
  </section>
</template>
