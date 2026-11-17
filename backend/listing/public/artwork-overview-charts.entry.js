// Build with backend/listing/build_overview_charts.cjs; uses the existing ECharts 6 dependency.
import { init, use } from 'echarts/core';
import { LineChart, BarChart } from 'echarts/charts';
import { GridComponent, TooltipComponent, LegendComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';

use([LineChart, BarChart, GridComponent, TooltipComponent, LegendComponent, CanvasRenderer]);
let chart, host, periods, observer, periodType;
let distributionChart, distributionObserver, distributionRows, onDistributionClick;
const media = matchMedia('(prefers-color-scheme: dark)');
function draw() {
  if (!chart || !periods) return;
  const styles = getComputedStyle(document.documentElement);
  const color = name => styles.getPropertyValue(name).trim();
  const rows = [...periods].reverse();
  chart.resize();
  chart.setOption({
    animation: false,
    color: [color('--color-accent'), color('--color-text-sec')],
    grid: { left: 50, right: 20, top: 45, bottom: 30 },
    legend: { top: 0, textStyle: { color: color('--color-text-sec'), fontSize: 14 } },
    tooltip: { trigger: 'axis', renderMode: 'richText', backgroundColor: color('--color-bg-elevated'),
      textStyle: { color: color('--color-text'), fontSize: 14 },
      formatter: params => [rows[params[0].dataIndex].start + ' ～ ' + rows[params[0].dataIndex].end,
        ...params.map(p => `${p.seriesName}：${p.value} SKU`)].join('\n') },
    xAxis: { type: 'category', data: rows.map(p => periodType==='month'?`${p.start.slice(0,4)}年${p.start.slice(5,7)}月`:p.start), boundaryGap: false,
      axisLine: { lineStyle: { color: color('--color-border-strong') } }, axisTick: { show: false },
      axisLabel: { color: color('--color-text-sec'), fontSize: 14, hideOverlap: true } },
    yAxis: { type: 'value', minInterval: 1, axisLabel: { color: color('--color-text-sec'), fontSize: 14 },
      splitLine: { lineStyle: { color: color('--color-border') } } },
    series: [
      { name: '提交', type: 'line', data: rows.map(p => p.submitted), symbolSize: 6 },
      { name: '完成', type: 'line', data: rows.map(p => p.completed), symbolSize: 6, lineStyle: { type: 'dashed' } }
    ]
  }, true);
}
function drawDistribution() {
  if (!distributionChart || !distributionRows) return;
  // Formatters belong to this render, including resize before the next option update.
  const rows = distributionRows;
  const styles=getComputedStyle(document.documentElement), color=name=>styles.getPropertyValue(name).trim();
  const series=[['unassigned','待分配','--color-text-tertiary'],['pending','已分配未完成','--color-accent'],['returned','退回补资料','--color-warning']];
  distributionChart.setOption({animation:false,
    grid:{left:85,right:62,top:44,bottom:30},
    legend:{top:0,data:series.map(s=>s[1]),selectedMode:false,textStyle:{fontSize:14,color:color('--color-text-sec')}},
    tooltip:{trigger:'axis',axisPointer:{type:'shadow'},renderMode:'richText',backgroundColor:color('--color-bg-elevated'),textStyle:{fontSize:14,color:color('--color-text')},
      formatter:params=>[params[0].name,...params.filter(p=>p.seriesId!=='total').map(p=>`${p.seriesName}：${p.value} SKU`)].join('\n')},
    xAxis:{type:'value',minInterval:1,axisLabel:{fontSize:14,color:color('--color-text-sec')},splitLine:{lineStyle:{color:color('--color-border')}}},
    yAxis:{type:'category',inverse:true,data:rows.map(p=>p.name),axisTick:{show:false},axisLine:{show:false},axisLabel:{fontSize:14,color:color('--color-text')}},
    series:[...series.map(([id,name,token])=>({id,name,type:'bar',stack:'current',barMaxWidth:24,
      itemStyle:{color:color(token)},
      label:{show:true,position:'inside',fontSize:14,fontWeight:600,
        color:id==='returned'?color('--color-text'):color('--color-bg-elevated'),
        formatter:p=>p.value>0?String(p.value):''},labelLayout:{hideOverlap:true},
      data:rows.map(p=>p[id])})),
      {id:'total',name:'合计',type:'bar',stack:'current',silent:true,barMaxWidth:24,
        tooltip:{show:false},data:rows.map(()=>0),
        label:{show:true,position:'right',distance:8,fontSize:14,fontWeight:600,color:color('--color-text'),
          formatter:p=>{const row=rows[p.dataIndex];const total=row.unassigned+row.pending+row.returned;return total?String(total):'';}}}],
    graphic:rows.length?[]:[{type:'text',left:'center',top:'middle',style:{text:'暂无匹配人员',fill:color('--color-text-sec'),fontSize:14}}]
  },true);
  distributionChart.resize();
}
function redrawAll() { draw(); drawDistribution(); }
media.addEventListener('change', redrawAll);
window.addEventListener('pagehide', event => {
  if (event.persisted) return;
  observer?.disconnect(); chart?.dispose(); chart = null;
  distributionObserver?.disconnect(); distributionChart?.dispose(); distributionChart=null;
  media.removeEventListener('change', redrawAll);
});
window.ArtworkOverviewCharts = {
  distribution(element, rows, onClick) {
    element.style.height=`${Math.max(250,rows.length*34+80)}px`;
    if(!distributionChart) {
      distributionChart=init(element); distributionObserver=new ResizeObserver(()=>distributionChart?.resize()); distributionObserver.observe(element);
      distributionChart.on('click',params=>{if(params.componentType==='series'&&params.value>0) onDistributionClick?.(params.seriesId,distributionRows[params.dataIndex].name);});
    }
    distributionRows=rows; onDistributionClick=onClick; drawDistribution();
  },
  render(element, data, period) {
    if (!chart) {
      host = element; chart = init(host);
      observer = new ResizeObserver(() => chart?.resize()); observer.observe(host);
    }
    periods = data; periodType=period; draw();
  }
};
