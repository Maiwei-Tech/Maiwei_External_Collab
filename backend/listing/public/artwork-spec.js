/* 铺货运营设计对接注意事项 —— 作图规范与套数计算规则(单一出处)
 *
 * ★ 为什么做成一个共用文件而不是两个页面各写一份:
 *   这套规则**运营和美工都要看,而且必须看到同一份**。套数怎么算是双方对账的
 *   共同依据 —— 运营按它设「要几套」,美工按它报「做了几套」,月底按它结绩效。
 *   两边各存一份的下场是改了一边忘了另一边,然后在月底对账时才发现口径分叉。
 *   所以规则只在这里写一次,artwork.html(美工端)与 products.html(运营端)
 *   都 <script src="/listing-app/artwork-spec.js"> 引它。
 *
 * ★ 来源:运营给的《铺货运营设计对接注意事项》表(2026-09-02 用户提供原表截图),
 *   逐条录入,**不做任何改写、不做「优化」**。规则是业务定的,这里只负责让它
 *   在两端都看得见;要改内容请运营给新版表,不要在代码里临场发挥。
 *
 * ★ 界定人按用户确认的负责人交接更新；金额仍保留 5元/张、50元/张。
 *   2026-09-21 派单与绩效管理统一交给刘佩琴，计套争议同步由她界定。
 *   它们是规则的一部分,抹掉就等于没写。
 */
(function (global) {
  'use strict';

  var ARTWORK_SPEC = {
    title: '铺货运营设计对接注意事项',
    source: '运营《铺货运营设计对接注意事项》表',
    // 出图标准
    standards: [
      {
        item: '主图要求',
        note: '主图共 6 张',
        rules: [
          '主图最好是白底',
          '产品如果带有别人的 logo,一定要去掉',
          '缺素材的时候找的别人家的图片不能直接翻转,改动幅度要大',
        ],
      },
      {
        item: '尺寸图',
        rules: ['尺寸图最好是白底', '产品尺寸换算成英寸表示'],
      },
      {
        item: '细节图',
        rules: ['把细节部分放到一张图', '具体表达方式自己定'],
      },
      {
        item: '场景图 ×2',
        rules: [
          '款式要一致,大小要符合,不能货不对板',
          '可以是有一张特写的场景图 / 可以看到人物全身的大场景图',
        ],
        emphasis: 0,   // 第 0 条在原表里是红字
      },
      {
        item: '多场景图 / 步骤图',
        rules: [
          '如果是功能型产品,可以标识功能 / 步骤',
          '优先以亚马逊参考链接为准',
        ],
      },
    ],
    // ★★ 套数怎么算 —— 这一段是运营与美工对账的共同依据
    counting: [
      '填写与上传均为实际套数；普通套图按 1:1 折算绩效。A+ 按任务所属业务线折算，转派美工不改变折算率',
      '精铺：普通 A+ 实际 1 套折算 1 套；高级 A+ 实际 1 套折算 1.5 套',
      '铺货：普通 A+ 实际 1 套折算 8 套；高级 A+ 实际 1 套折算 10 套',
      '出一套图即为 1 套,变体也计算为 1 套',
      '多一张尺寸图 / 多一张数量图的不算,计算为 1 套',
      '复杂 / AI 难以识别的图,以完成后 3 个月开单的实际作图时间来计算;' +
        '花费 50min 以上可以算作 2 套,有疑问找刘佩琴一起界定',
    ],
    // 改图
    revision: [
      '以上作图步骤没问题的、没有违反标准的情况,一律不改图',
      '根据亚马逊参考链接已经展示过的卖点,一律不改图',
      '要大改优化主图 / 2 张副图 / 全图的,算作优化,算 0.5 套',
      '未及时检查图片,完成以后 3 个月开单的图片修改算作优化',
    ],
    // 扣款与事故
    penalties: [
      {
        item: '质量扣款',
        amount: '5 元/张',
        desc: '因低级错误被运营投诉核实:图文不符 / 信息(材质、产品功能)不准确 / ' +
          '尺寸不符实际 / 白底不白 / 使用侵权素材、logo 但未导致链接被投诉、下架;' +
          '不能和竞品图片相似度太高(80% 以上)。意见不一致,找刘佩琴一起界定',
      },
      {
        item: '图片事故',
        amount: '50 元/张',
        desc: '因图片侵权(素材、logo 等)导致链接下架、投诉;' +
          '一个月侵权 3 次(3 个产品)以上,当月无任何绩效',
      },
    ],
  };

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  function ol(list, redIdx) {
    var h = '<ol style="margin:4px 0 0 18px;padding:0;line-height:1.75">';
    for (var i = 0; i < list.length; i++) {
      var red = (redIdx === i) ? ' style="color:#c0392b;font-weight:600"' : '';
      h += '<li' + red + '>' + esc(list[i]) + '</li>';
    }
    return h + '</ol>';
  }

  function buildHtml() {
    var s = ARTWORK_SPEC;
    var h = '';

    // ★ 套数计算放最前面 —— 这是双方最常查、也最容易吵的一段
    h += '<div style="border:2px solid #c0392b;border-radius:6px;padding:12px 14px;' +
      'margin-bottom:14px;background:#fff6f5">' +
      '<div style="font-weight:700;color:#c0392b;font-size:15px;margin-bottom:4px">' +
      '图片计算量(套数怎么算)</div>' + ol(s.counting) + '</div>';

    h += '<div style="border:1px solid #e6e6e6;border-radius:6px;padding:12px 14px;' +
      'margin-bottom:14px"><div style="font-weight:700;margin-bottom:4px">改图</div>' +
      ol(s.revision) + '</div>';

    h += '<div style="border:1px solid #e6e6e6;border-radius:6px;padding:12px 14px;' +
      'margin-bottom:14px"><div style="font-weight:700;margin-bottom:6px">出图标准</div>';
    for (var i = 0; i < s.standards.length; i++) {
      var st = s.standards[i];
      h += '<div style="margin-bottom:8px">' +
        '<span style="display:inline-block;min-width:104px;font-weight:600">' +
        esc(st.item) + '</span>' +
        (st.note ? '<span style="color:#888;font-size:12px">（' + esc(st.note) + '）</span>' : '') +
        ol(st.rules, st.emphasis) + '</div>';
    }
    h += '</div>';

    h += '<div style="border:1px solid #f0c8c0;border-radius:6px;padding:12px 14px;' +
      'background:#fffaf9"><div style="font-weight:700;margin-bottom:6px">扣款与事故</div>';
    for (var j = 0; j < s.penalties.length; j++) {
      var p = s.penalties[j];
      h += '<div style="margin-bottom:8px;line-height:1.7">' +
        '<span style="font-weight:600">' + esc(p.item) + '</span> ' +
        '<span style="color:#c0392b;font-weight:700">' + esc(p.amount) + '</span><br>' +
        '<span style="color:#555">' + esc(p.desc) + '</span></div>';
    }
    h += '</div>';

    h += '<div style="margin-top:12px;color:#999;font-size:12px">' +
      '来源:' + esc(s.source) + '。内容以运营发布的原表为准;' +
      '有疑问找美工主管刘佩琴界定。</div>';
    return h;
  }

  /* 弹窗。★ 自带遮罩与关闭,不依赖宿主页面的弹窗组件 ——
     两个页面的弹窗实现不一样,依赖谁都会在另一边坏掉。 */
  function showArtworkSpec() {
    var old = document.getElementById('artworkSpecMask');
    if (old) { old.remove(); }
    var mask = document.createElement('div');
    mask.id = 'artworkSpecMask';
    mask.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.45);' +
      'z-index:99999;display:flex;align-items:center;justify-content:center;padding:20px';
    var box = document.createElement('div');
    box.style.cssText = 'background:#fff;border-radius:10px;max-width:760px;width:100%;' +
      'max-height:86vh;overflow:auto;padding:18px 22px;box-shadow:0 10px 40px rgba(0,0,0,.25);' +
      'font-size:13px;color:#333';
    box.innerHTML =
      '<div style="display:flex;align-items:center;justify-content:space-between;' +
      'margin-bottom:12px">' +
      '<div style="font-size:17px;font-weight:700">' + esc(ARTWORK_SPEC.title) + '</div>' +
      '<button type="button" id="artworkSpecClose" style="border:none;background:#f0f0f0;' +
      'border-radius:6px;padding:5px 12px;cursor:pointer;font-size:13px">关闭</button>' +
      '</div>' + buildHtml();
    mask.appendChild(box);
    mask.addEventListener('click', function (e) {
      if (e.target === mask) { mask.remove(); }
    });
    document.body.appendChild(mask);
    var btn = document.getElementById('artworkSpecClose');
    if (btn) { btn.onclick = function () { mask.remove(); }; }
  }

  /* 一句话摘要,给「填套数」那种寸土寸金的地方当 tooltip 用 */
  function artworkSpecCountingTip() {
    return '套数怎么算:' + ARTWORK_SPEC.counting.join(';') + '。点「作图规范」看完整规则。';
  }

  global.ARTWORK_SPEC = ARTWORK_SPEC;
  global.showArtworkSpec = showArtworkSpec;
  global.artworkSpecCountingTip = artworkSpecCountingTip;
})(window);
