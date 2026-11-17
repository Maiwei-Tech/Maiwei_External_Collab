import type { App } from "vue";
import * as echarts from "echarts/core";
import {
  PieChart,
  BarChart,
  LineChart,
  RadarChart,
  // 关系图 —— 开发者网站地图(/dev/sitemap「关系」页签)用。
  // ⚠️ 它只有 'none' / 'force' / 'circular' 三种布局,**没有分层/DAG 布局**
  // (echarts 6.0.0 自带类型 shared.d.ts:5293 写死),所以那一页用 layout:'none' 自算坐标。
  // PROJECT_DOCUMENTATION.md §10.3 把关系图列为「业务看板不推荐」——那条仍然有效,
  // 这里是开发者工具页,画的是代码依赖不是业务指标,属于明示的例外。
  GraphChart
} from "echarts/charts";
import { CanvasRenderer, SVGRenderer } from "echarts/renderers";
import {
  GridComponent,
  TitleComponent,
  PolarComponent,
  RadarComponent,
  LegendComponent,
  GraphicComponent,
  ToolboxComponent,
  TooltipComponent,
  DataZoomComponent,
  VisualMapComponent,
  // ⚠️ Mark 系不注册会「静默不渲染」:逐日销量图的最高/最低标注(markPoint)、
  // FBA 断货灰底(markArea)、市场周期页的全年平均线(markLine)都依赖它们
  MarkPointComponent,
  MarkAreaComponent,
  MarkLineComponent,
  // v6 新增的缩略图/小地图,官方目前**只支持关系图系列**;网站地图放大后不迷路靠它
  ThumbnailComponent
} from "echarts/components";

const { use } = echarts;

use([
  PieChart,
  BarChart,
  LineChart,
  RadarChart,
  GraphChart,
  ThumbnailComponent,
  CanvasRenderer,
  SVGRenderer,
  GridComponent,
  TitleComponent,
  PolarComponent,
  RadarComponent,
  LegendComponent,
  GraphicComponent,
  ToolboxComponent,
  TooltipComponent,
  DataZoomComponent,
  VisualMapComponent,
  MarkPointComponent,
  MarkAreaComponent,
  MarkLineComponent
]);

/**
 * @description 按需引入echarts，具体看 https://echarts.apache.org/handbook/zh/basics/import/#%E5%9C%A8-typescript-%E4%B8%AD%E6%8C%89%E9%9C%80%E5%BC%95%E5%85%A5
 * @see 温馨提示：必须将 `$echarts` 添加到全局 `globalProperties` ，具体看 https://pure-admin-utils.netlify.app/hooks/useECharts/useECharts#%E4%BD%BF%E7%94%A8%E5%89%8D%E6%8F%90
 */
export function useEcharts(app: App) {
  app.config.globalProperties.$echarts = echarts;
}

export default echarts;
