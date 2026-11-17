<script setup lang="ts">
import { computed } from "vue";
import type { DimensionCount } from "../logic/units";
import {
  PREVIEW_CANVAS,
  calculateDimensionPreview,
  type Point
} from "../logic/dimensionPreview";

const props = defineProps<{
  values: readonly number[];
  dimensionCount: DimensionCount;
  unitSymbol: string;
}>();

const geometry = computed(() =>
  calculateDimensionPreview(props.values, props.dimensionCount)
);
const rectangle = computed(() => {
  const value = geometry.value;
  return value?.kind === "rectangle" ? value : null;
});
const cuboid = computed(() => {
  const value = geometry.value;
  return value?.kind === "cuboid" ? value : null;
});
const activeValues = computed(() =>
  props.values.slice(0, props.dimensionCount)
);

function formatValue(value: number) {
  return Number.isFinite(value) ? Number(value.toFixed(6)).toString() : "";
}

function polygonPoints(points: Point[]) {
  return points.map(point => `${point.x},${point.y}`).join(" ");
}

const accessibleLabel = computed(() => {
  if (!geometry.value) return "尺寸比例图：请输入有效尺寸";
  const values = activeValues.value.map(formatValue);
  if (props.dimensionCount === 2) {
    return `二维比例示意：长 ${values[0]}、宽 ${values[1]} ${props.unitSymbol}`;
  }
  return `三维比例示意：长 ${values[0]}、宽 ${values[1]}、高 ${values[2]} ${props.unitSymbol}`;
});

const rectangleLabels = computed(() => {
  const shape = rectangle.value;
  if (!shape) return null;
  return {
    length: {
      x: shape.x + shape.width / 2,
      y: Math.min(PREVIEW_CANVAS.height - 7, shape.y + shape.height + 18)
    },
    width: {
      x: Math.max(10, shape.x - 11),
      y: shape.y + shape.height / 2
    }
  };
});

const cuboidLabels = computed(() => {
  const shape = cuboid.value;
  if (!shape) return null;
  const front = shape.front;
  const top = shape.top;
  return {
    length: {
      x: (front[2]!.x + front[3]!.x) / 2,
      y: Math.min(PREVIEW_CANVAS.height - 7, front[2]!.y + 18)
    },
    width: {
      x: Math.max(10, front[0]!.x - 11),
      y: (front[0]!.y + front[3]!.y) / 2
    },
    height: {
      x: (top[0]!.x + top[1]!.x) / 2 - 5,
      y: (top[0]!.y + top[1]!.y) / 2 - 6
    }
  };
});
</script>

<template>
  <section class="dp" aria-label="尺寸比例预览">
    <div class="dp-head">
      <span>尺寸比例</span>
      <em>{{ dimensionCount }}D</em>
    </div>

    <div class="dp-stage" :class="{ empty: !geometry }">
      <svg
        v-if="geometry"
        data-testid="dimension-preview-svg"
        :viewBox="`0 0 ${PREVIEW_CANVAS.width} ${PREVIEW_CANVAS.height}`"
        role="img"
        :aria-label="accessibleLabel"
      >
        <title>{{ accessibleLabel }}</title>

        <g v-if="rectangle" class="dp-shape">
          <rect
            data-testid="dimension-preview-rectangle"
            :x="rectangle.x"
            :y="rectangle.y"
            :width="rectangle.width"
            :height="rectangle.height"
            rx="2"
          />
          <text
            v-if="rectangleLabels"
            class="dp-label"
            :x="rectangleLabels.length.x"
            :y="rectangleLabels.length.y"
            text-anchor="middle"
          >
            长 {{ formatValue(activeValues[0]!) }} {{ unitSymbol }}
          </text>
          <text
            v-if="rectangleLabels"
            class="dp-label"
            :x="rectangleLabels.width.x"
            :y="rectangleLabels.width.y"
            text-anchor="middle"
            :transform="`rotate(-90 ${rectangleLabels.width.x} ${rectangleLabels.width.y})`"
          >
            宽 {{ formatValue(activeValues[1]!) }} {{ unitSymbol }}
          </text>
        </g>

        <g v-if="cuboid" class="dp-shape dp-cuboid">
          <polygon
            data-testid="dimension-preview-top"
            class="dp-face dp-face-top"
            :points="polygonPoints(cuboid.top)"
          />
          <polygon
            data-testid="dimension-preview-side"
            class="dp-face dp-face-side"
            :points="polygonPoints(cuboid.side)"
          />
          <polygon
            data-testid="dimension-preview-front"
            class="dp-face dp-face-front"
            :points="polygonPoints(cuboid.front)"
          />
          <text
            v-if="cuboidLabels"
            class="dp-label"
            :x="cuboidLabels.length.x"
            :y="cuboidLabels.length.y"
            text-anchor="middle"
          >
            长 {{ formatValue(activeValues[0]!) }} {{ unitSymbol }}
          </text>
          <text
            v-if="cuboidLabels"
            class="dp-label"
            :x="cuboidLabels.width.x"
            :y="cuboidLabels.width.y"
            text-anchor="middle"
            :transform="`rotate(-90 ${cuboidLabels.width.x} ${cuboidLabels.width.y})`"
          >
            宽 {{ formatValue(activeValues[1]!) }} {{ unitSymbol }}
          </text>
          <text
            v-if="cuboidLabels"
            class="dp-label"
            :x="cuboidLabels.height.x"
            :y="cuboidLabels.height.y"
            text-anchor="middle"
          >
            高 {{ formatValue(activeValues[2]!) }} {{ unitSymbol }}
          </text>
        </g>
      </svg>

      <span v-else class="dp-empty">输入有效尺寸后生成比例图</span>
    </div>

    <p class="dp-caption">比例示意 · 非屏幕真实尺寸</p>
  </section>
</template>

<style scoped lang="scss">
.dp {
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: color-mix(
    in srgb,
    var(--surface-sunken) 32%,
    var(--surface-panel)
  );
}

.dp-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 38px;
  padding: 0 13px;
  border-bottom: 1px solid var(--line);

  span {
    color: var(--ink-strong);
    font-size: var(--text-sm);
    font-weight: 700;
  }

  em {
    padding: 2px 7px;
    color: var(--brand-600);
    font-family: var(--font-mono);
    font-size: var(--text-xs);
    font-style: normal;
    font-weight: 700;
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
    border: 1px solid color-mix(in srgb, var(--brand-600) 22%, var(--line));
    border-radius: 999px;
  }
}

.dp-stage {
  display: grid;
  place-items: center;
  min-height: 214px;
  padding: 7px 13px;
  background-image:
    linear-gradient(
      to right,
      color-mix(in srgb, var(--line) 45%, transparent) 1px,
      transparent 1px
    ),
    linear-gradient(
      to bottom,
      color-mix(in srgb, var(--line) 45%, transparent) 1px,
      transparent 1px
    );
  background-size: 20px 20px;

  &.empty {
    min-height: 176px;
  }

  svg {
    display: block;
    width: min(100%, 480px);
    height: 200px;
    overflow: visible;
  }
}

.dp-shape {
  color: var(--brand-600);
  filter: drop-shadow(
    0 5px 7px color-mix(in srgb, var(--ink-strong) 18%, transparent)
  );

  rect,
  polygon {
    vector-effect: non-scaling-stroke;
    stroke: currentColor;
    stroke-width: 1.5;
    stroke-linejoin: round;
  }

  rect,
  .dp-face-front {
    fill: color-mix(in srgb, var(--brand-600) 12%, var(--surface-panel));
  }

  .dp-face-top {
    fill: color-mix(in srgb, var(--brand-600) 7%, var(--surface-panel));
  }

  .dp-face-side {
    fill: color-mix(in srgb, var(--brand-600) 18%, var(--surface-panel));
  }
}

.dp-label {
  fill: var(--ink-muted);
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  font-weight: 700;
  filter: none;
}

.dp-empty {
  color: var(--ink-muted);
  font-size: var(--text-sm);
}

.dp-caption {
  margin: 0;
  padding: 8px 13px 10px;
  color: var(--ink-muted);
  font-size: var(--text-sm);
  text-align: center;
  border-top: 1px solid var(--line);
}

@media (max-width: 640px) {
  .dp-stage {
    min-height: 190px;
    padding-inline: 6px;

    svg {
      height: 176px;
    }
  }
}
</style>
