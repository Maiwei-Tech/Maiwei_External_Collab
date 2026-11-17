/*
 * AI 选品「初筛评分」引擎 —— 把选品从凭感觉变成可打分的多维模型。
 * 思路源自两篇选品方法论(多维加权 + 明确门槛 + 风险红旗一票否决)。
 * 只用竞品列表已有的免费信号(月销/评论数/价格/BestSeller/标题),利润在「算毛利」后单独看。
 * 暴露 window.SelectionScore;CONFIG 可调(门槛/权重)。
 */
(function () {
  "use strict";

  var CONFIG = {
    // 三维权重(利润需 1688 成本,算毛利后单独呈现,不进初筛分)
    weights: { demand: 0.35, competition: 0.40, price: 0.25 },
    // 价格甜点带(本币):甜点=满分,可接受=次之,过低=价格战,过高=转化低
    priceSweet: { lo: 15, hi: 60, okLo: 10, okHi: 80 },
    // 评论门槛(越低=壁垒越低=机会越大),对齐文章「首页评论中位<500」
    reviewBarrier: { excellent: 100, good: 500, mid: 2000 },
    // 月销档
    demandSales: { weak: 50, ok: 300, strong: 1500 },
    grade: { strong: 75, good: 60, mid: 40 } // 推荐等级阈值
  };

  // 风险红旗:标题命中即一票否决(对齐文章排除清单 + 一票否决)
  var VETO_PATTERNS = [
    { re: /\b(battery|batteries|lithium|rechargeable)\b/i, tag: "电池" },
    { re: /\b(liquid|spray|oil|lotion|shampoo|serum|cream|gel)\b/i, tag: "液体" },
    { re: /\b(powder|powdered)\b/i, tag: "粉状" },
    { re: /\b(supplement|vitamin|pill|capsule|medicine|medical)\b/i, tag: "保健/药品" },
    { re: /\b(edible|grocery|dietary|perishable|foodstuff)\b/i, tag: "食品" },
    { re: /\b(FDA|CE\s*certified|certification required)\b/i, tag: "强制认证" },
    { re: /电池|锂电|液体|喷雾|粉末|保健|药品|食品|婴儿|儿童|医疗/i, tag: "敏感品类" }
  ];

  function parseSales(v) {
    if (v == null) return null;
    if (typeof v === "number") return v;
    var s = String(v).toLowerCase().replace(/,/g, "");
    var m = s.match(/([\d.]+)\s*([km]?)\+?/);
    if (!m) return null;
    var n = parseFloat(m[1]);
    if (!isFinite(n)) return null;
    if (m[2] === "k") n *= 1000;
    else if (m[2] === "m") n *= 1e6;
    return n;
  }
  function parseNum(v) {
    if (v == null) return null;
    if (typeof v === "number") return isFinite(v) ? v : null;
    var s = String(v).replace(/[^\d.]/g, "");
    return s ? parseFloat(s) : null;
  }
  function clamp(x) { return Math.max(0, Math.min(100, x)); }

  function riskScan(title) {
    var t = String(title || "");
    var flags = [];
    VETO_PATTERNS.forEach(function (p) { if (p.re.test(t)) flags.push(p.tag); });
    // 去重
    flags = flags.filter(function (v, i) { return flags.indexOf(v) === i; });
    return { veto: flags.length > 0, flags: flags };
  }

  function demandScore(p) {
    var sales = parseSales(p.salesVolume);
    if (sales != null) {
      var d = CONFIG.demandSales;
      if (sales <= d.weak) return 30;
      if (sales <= d.ok) return 60;
      if (sales <= d.strong) return 90;
      return 100;
    }
    var nr = parseNum(p.numRatings); // 无月销时用评论数兜底估需求
    if (nr == null) return 50;
    if (nr <= 20) return 25;
    if (nr <= 200) return 60;
    if (nr <= 1000) return 85;
    return 100;
  }

  function competitionScore(p) {
    // 越低竞争 → 越高分(机会越大)
    var nr = parseNum(p.numRatings);
    var b = CONFIG.reviewBarrier;
    var s;
    if (nr == null) s = 60;
    else if (nr < b.excellent) s = 95;
    else if (nr < b.good) s = 75;
    else if (nr < b.mid) s = 45;
    else s = 20;
    if (p.isBestSeller) s -= 12; // 头部 BestSeller 更难挤进去
    return clamp(s);
  }

  function priceScore(p) {
    var pr = parseNum(p.price);
    if (pr == null) return 50;
    var c = CONFIG.priceSweet;
    if (pr >= c.lo && pr <= c.hi) return 100;
    if (pr >= c.okLo && pr <= c.okHi) return 65;
    if (pr < c.okLo) return 30; // 太低易价格战
    return 35; // 太高转化低
  }

  function gradeOf(score, veto) {
    if (veto) return { label: "不推荐·红旗", cls: "veto" };
    var g = CONFIG.grade;
    if (score >= g.strong) return { label: "强烈推荐", cls: "strong" };
    if (score >= g.good) return { label: "值得考虑", cls: "good" };
    if (score >= g.mid) return { label: "谨慎评估", cls: "mid" };
    return { label: "不推荐", cls: "low" };
  }

  function scoreCompetitor(p) {
    p = p || {};
    var risk = riskScan(p.title);
    var d = demandScore(p), c = competitionScore(p), pr = priceScore(p);
    var w = CONFIG.weights;
    var raw = d * w.demand + c * w.competition + pr * w.price;
    var score = Math.round(risk.veto ? Math.min(raw, 35) : raw); // 红旗压到 ≤35
    // 红海闸门:评论门槛极高(竞争分≤25)→ 封顶「谨慎评估」,避免高需求/好价掩盖红海
    if (!risk.veto && c <= 25) score = Math.min(score, 50);
    return {
      score: score,
      grade: gradeOf(score, risk.veto),
      dims: { demand: Math.round(d), competition: Math.round(c), price: Math.round(pr) },
      risk: risk
    };
  }

  // ===== 关键词方向级「立项池」打分(近似;无 SellerSprite,用 RapidAPI 竞品聚合)=====
  function mean(a) { return a.length ? a.reduce(function (x, y) { return x + y; }, 0) / a.length : null; }
  function median(a) {
    if (!a.length) return null;
    var s = a.slice().sort(function (x, y) { return x - y; });
    var m = Math.floor(s.length / 2);
    return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
  }

  function aggregateMarket(items) {
    items = items || [];
    var prices = [], sales = [], reviews = [], ratings = [], best = 0;
    items.forEach(function (p) {
      var pr = parseNum(p.price); if (pr != null) prices.push(pr);
      var sv = parseSales(p.salesVolume); if (sv != null) sales.push(sv);
      var nr = parseNum(p.numRatings); if (nr != null) reviews.push(nr);
      var rt = parseNum(p.rating); if (rt != null) ratings.push(rt);
      if (p.isBestSeller) best++;
    });
    return {
      count: items.length,
      totalSales: sales.reduce(function (a, b) { return a + b; }, 0),
      salesKnown: sales.length,
      avgPrice: mean(prices),
      priceLo: prices.length ? Math.min.apply(null, prices) : null,
      priceHi: prices.length ? Math.max.apply(null, prices) : null,
      medReviews: median(reviews),
      avgRating: mean(ratings),
      bestSellerPct: items.length ? Math.round(100 * best / items.length) : 0
    };
  }

  var KW = {
    weights: { demand: 0.35, competition: 0.40, price: 0.25 },
    demandTotalSales: { weak: 500, ok: 3000, strong: 15000 }, // 抽样竞品月销合计
    reviewBarrier: { excellent: 150, good: 600, mid: 2500 },    // 评论门槛中位(越低机会越大)
    grade: { strong: 78, good: 60, mid: 42 }
  };
  function kwDemand(s) {
    if (s.salesKnown >= 2 && s.totalSales > 0) {
      var t = KW.demandTotalSales;
      if (s.totalSales <= t.weak) return 35;
      if (s.totalSales <= t.ok) return 65;
      if (s.totalSales <= t.strong) return 90;
      return 100;
    }
    if (s.medReviews != null) return s.medReviews >= 200 ? 80 : 55; // 无月销→评论体量近似
    return 50;
  }
  function kwCompetition(s) {
    var nr = s.medReviews, b = KW.reviewBarrier, x;
    if (nr == null) x = 60;
    else if (nr < b.excellent) x = 95;
    else if (nr < b.good) x = 72;
    else if (nr < b.mid) x = 45;
    else x = 20;
    if (s.bestSellerPct >= 40) x -= 12;
    return clamp(x);
  }
  function kwPrice(s) {
    var pr = s.avgPrice; if (pr == null) return 50;
    var c = CONFIG.priceSweet;
    if (pr >= c.lo && pr <= c.hi) return 100;
    if (pr >= c.okLo && pr <= c.okHi) return 65;
    if (pr < c.okLo) return 30;
    return 35;
  }
  function kwVerdict(score, veto) {
    if (veto) return { label: "拒绝·红旗", cls: "veto" };
    var g = KW.grade;
    if (score >= g.strong) return { label: "建议立项", cls: "strong" };
    if (score >= g.good) return { label: "小批测试", cls: "good" };
    if (score >= g.mid) return { label: "谨慎观望", cls: "mid" };
    return { label: "拒绝", cls: "low" };
  }
  function scoreKeyword(keyword, items) {
    items = items || [];
    var s = aggregateMarket(items);
    var risk = riskScan(keyword); // 关键词自身命中即否决
    if (!risk.veto && items.length) {
      // 竞品标题:只有「多数」命中同一风险标签才升级为否决,避免单条 food-safe/tea towel 误杀整方向
      var tally = {}, sampled = Math.min(items.length, 8);
      for (var i = 0; i < sampled; i++) {
        riskScan(items[i].title).flags.forEach(function (f) { tally[f] = (tally[f] || 0) + 1; });
      }
      var maj = Object.keys(tally).filter(function (f) { return tally[f] >= Math.ceil(sampled / 2); });
      if (maj.length) risk = { veto: true, flags: maj };
    }
    if (s.count === 0) return { score: 0, verdict: { label: "待补数据", cls: "low" }, summary: s, dims: null, risk: { veto: false, flags: [] } };
    var d = kwDemand(s), c = kwCompetition(s), pr = kwPrice(s);
    var w = KW.weights;
    var raw = d * w.demand + c * w.competition + pr * w.price;
    var score = Math.round(risk.veto ? Math.min(raw, 35) : raw);
    if (!risk.veto && c <= 25) score = Math.min(score, 50); // 红海闸门
    return { score: score, verdict: kwVerdict(score, risk.veto), summary: s, dims: { demand: Math.round(d), competition: Math.round(c), price: Math.round(pr) }, risk: risk };
  }

  window.SelectionScore = {
    CONFIG: CONFIG,
    KW: KW,
    scoreCompetitor: scoreCompetitor,
    scoreKeyword: scoreKeyword,
    aggregateMarket: aggregateMarket,
    riskScan: riskScan,
    parseSales: parseSales
  };
})();
