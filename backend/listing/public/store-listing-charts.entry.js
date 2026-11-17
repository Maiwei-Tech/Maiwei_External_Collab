// Build with backend/listing/build_store_listing_charts.cjs; uses the existing ECharts 6 dependency.
import { init, use } from 'echarts/core';
import { BarChart } from 'echarts/charts';
import { GridComponent, TooltipComponent, LegendComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';

use([BarChart, GridComponent, TooltipComponent, LegendComponent, CanvasRenderer]);
let chart, host, rows = [], resizeObserver;
const darkMedia = matchMedia('(prefers-color-scheme: dark)');
const reducedMedia = matchMedia('(prefers-reduced-motion: reduce)');

function draw() {
  if (!chart || !host) return;
  const styles = getComputedStyle(document.documentElement);
  const color = name => styles.getPropertyValue(name).trim();
  chart.setOption({
    animation: false,
    color: [color('--color-accent'), color('--color-text-sec')],
    textStyle: { fontSize: 14, color: color('--color-text') },
    grid: { left: 56, right: 16, top: 44, bottom: 45 },
    legend: { top: 0, selectedMode: false, textStyle: { fontSize: 14, color: color('--color-text') } },
    tooltip: {
      trigger: 'axis', axisPointer: { type: 'shadow' }, renderMode: 'richText',
      backgroundColor: color('--color-bg-elevated'), borderColor: color('--color-border-strong'),
      textStyle: { fontSize: 14, color: color('--color-text') },
      formatter: params => {
        const row = rows[params[0]?.dataIndex];
        return row ? [`${row.month}${row.isPartial ? (row.isCurrent ? '（尚未结束）' : '（启用部分月）') : ''}`,
          ...params.map(item => `${item.seriesName}：${item.value} 条`)].join('\n') : '';
      }
    },
    xAxis: { type: 'category', data: rows.map(row => row.month),
      axisTick: { show: false }, axisLine: { lineStyle: { color: color('--color-border-strong') } },
      axisLabel: { hideOverlap: true, fontSize: 14, color: color('--color-text-sec') } },
    yAxis: { type: 'value', minInterval: 1,
      axisLabel: { fontSize: 14, color: color('--color-text-sec') },
      splitLine: { lineStyle: { color: color('--color-border') } } },
    series: [['erp_submit', 'ERP提交'], ['amazon_backend', '未匹配 ERP 创建回执']].map(([code, name]) => ({
      name, type: 'bar', barMaxWidth: 36,
      data: rows.map(row => ({ value: row.counts[code], itemStyle: { opacity: row.isPartial ? 0.65 : 1 } }))
    }))
  }, true);
  chart.resize();
}
function dispose() {
  resizeObserver?.disconnect(); resizeObserver = null;
  chart?.dispose(); chart = null; host = null;
}
const themeObserver = new MutationObserver(draw);
themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'data-theme', 'style'] });
darkMedia.addEventListener('change', draw);
reducedMedia.addEventListener('change', draw);
window.addEventListener('pagehide', event => {
  if (event.persisted) return;
  dispose(); themeObserver.disconnect();
  darkMedia.removeEventListener('change', draw);
  reducedMedia.removeEventListener('change', draw);
});
window.StoreListingCharts = {
  dispose,
  render(element, months) {
    if (host !== element) {
      dispose(); host = element; chart = init(host);
      resizeObserver = new ResizeObserver(() => chart?.resize()); resizeObserver.observe(host);
    }
    rows = months; draw();
  }
};
window.dispatchEvent(new Event('store-listing-charts-ready'));
