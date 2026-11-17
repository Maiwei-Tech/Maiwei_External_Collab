import type { ComputedRef, InjectionKey } from "vue";

/** MetricGrid 告诉里面的 MetricCard「我是 plain」,卡片就不再各自画一个小框 */
export const metricGridPlainKey: InjectionKey<ComputedRef<boolean>> = Symbol(
  "portal-metric-grid-plain"
);
