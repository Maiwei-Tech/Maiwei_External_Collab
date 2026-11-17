/*
 * BI 视觉 tokens 的 JS 入口（2026-09-24）。
 *
 * ECharts 用 canvas 绘制，读不到 CSS var()，所以图表取色一律走 BI.color(name)，
 * 与 css/style.css 顶部 :root 的 --bi-* 变量同源：
 *   BI.color('sales')          → 销售额（蓝）
 *   BI.color('profit')         → 利润（红）
 *   BI.color('units')          → 销量（绿）
 *   BI.color('good' | 'bad' | 'warn' | 'ink-3' | 'line' …)
 *   BI.color('sales', 0.3)     → 带透明度的 rgba，用于面积渐变
 *   BI.tints('sales', 5)       → 同色系 5 档深浅（饼图 / 环形图按块着色）
 *
 * BI.tone(delta, higherIsBetter) 按「好坏色」判断一次变化是变好还是变差：
 *   越高越好的指标（默认）上升 = 'good'；越低越好的指标（ACOS / 退款率）上升 = 'bad'；0 = 'flat'。
 */
(function () {
    var FALLBACK = {
        'bg': '#f4f5f7', 'panel': '#ffffff', 'sunken': '#f1f3f6', 'line': '#e5e8ed', 'line-strong': '#d5d9e0',
        'ink': '#14181f', 'ink-2': '#3a4152', 'ink-3': '#5e6472', 'ink-4': '#8b93a3',
        'brand': '#4338ca',
        'sales': '#3b82f6', 'sales-ink': '#1d4ed8',
        'profit': '#ef4444', 'profit-ink': '#dc2626',
        'units': '#10b981', 'units-ink': '#047857',
        'good': '#16a34a', 'good-ink': '#15803d',
        'warn': '#d97706', 'warn-ink': '#b45309',
        'bad': '#dc2626', 'bad-ink': '#b91c1c',
        'info': '#2563eb'
    };

    function read(name) {
        var value = '';
        try {
            value = getComputedStyle(document.documentElement).getPropertyValue('--bi-' + name).trim();
        } catch (e) {
            value = '';
        }
        return value || FALLBACK[name] || '';
    }

    function withAlpha(color, alpha) {
        var m = /^#([0-9a-f]{6})$/i.exec(color);
        if (!m) return color;
        var n = parseInt(m[1], 16);
        return 'rgba(' + ((n >> 16) & 255) + ',' + ((n >> 8) & 255) + ',' + (n & 255) + ',' + alpha + ')';
    }

    function color(name, alpha) {
        var c = read(name);
        return alpha == null ? c : withAlpha(c, alpha);
    }

    // 同一指标拆成多块（如「销售额按国家」的环形图）时用同色系深浅：第 0 块最深，越往后越浅（最多向白混 62%）
    function tints(name, count) {
        var m = /^#([0-9a-f]{6})$/i.exec(read(name));
        var n = Math.max(1, count || 1);
        var out = [];
        for (var i = 0; i < n; i++) {
            var t = n === 1 ? 0 : (i / (n - 1)) * 0.62;
            if (!m) { out.push(read(name)); continue; }
            var v = parseInt(m[1], 16);
            var rgb = [(v >> 16) & 255, (v >> 8) & 255, v & 255].map(function (c) { return Math.round(c + (255 - c) * t); });
            out.push('rgb(' + rgb.join(',') + ')');
        }
        return out;
    }

    function tone(delta, higherIsBetter) {
        var d = Number(delta);
        if (!isFinite(d) || d === 0) return 'flat';
        var better = higherIsBetter === false ? d < 0 : d > 0;
        return better ? 'good' : 'bad';
    }

    window.BI = { color: color, tints: tints, tone: tone };

    // ECharts 默认文字 12px 偏小：注册 'bi' 主题，把坐标轴 / 图例 / 提示框的默认字号提一档，
    // 并让没指定主题的 echarts.init 默认用它。图表配置里显式写了 fontSize 的地方仍以图表为准。
    if (window.echarts && typeof window.echarts.registerTheme === 'function' && !window.echarts.__biTheme) {
        var axisText = function () {
            return { axisLabel: { fontSize: 13.5 }, nameTextStyle: { fontSize: 13.5 } };
        };
        window.echarts.registerTheme('bi', {
            textStyle: { fontSize: 13.5 },
            legend: { textStyle: { fontSize: 14 } },
            tooltip: { textStyle: { fontSize: 14 } },
            categoryAxis: axisText(),
            valueAxis: axisText(),
            logAxis: axisText(),
            timeAxis: axisText()
        });
        var rawInit = window.echarts.init;
        window.echarts.init = function (dom, theme, opts) {
            return rawInit.call(window.echarts, dom, theme == null ? 'bi' : theme, opts);
        };
        window.echarts.__biTheme = true;
    }
})();
