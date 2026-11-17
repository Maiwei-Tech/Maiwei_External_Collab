/* MWScan —— 仓库现场 H5 各页共用的条码解码器。
 *
 * 为什么有这个文件:收货/质检/入库/工作台 5 个页面原本各抄了一份「BarcodeDetector 探针 +
 * ZXing 兜底 + 解码循环」,共 5 份。要换解码引擎就得改 5 遍,迟早漂。这里收成一份。
 *
 * ── 两条路径 ──────────────────────────────────────────────────────────
 *   ① 原生 BarcodeDetector(安卓 Chrome 带 GMS = 底层 ML Kit)—— 现场实测最强,优先用。
 *   ② zxing-wasm(ZXing-C++ 编译的 WebAssembly)—— iOS 全部浏览器 + 无 GMS 的国产内核走这条。
 *
 * ── 为什么兜底从 @zxing/browser 换成 zxing-wasm(2026-08-21)──────────
 * 拿生产库里 28 张**真实面单照**(其中 8 张是 no_source='manual',即工人当场扫不出、
 * 只好手输的失败现场原图)做对照,同一批图、同一台机:
 *
 *     @zxing/browser(纯 JS,原兜底)      解出  7/28
 *     @zxing/browser + TRY_HARDER       解出 12/28   但失败帧 10ms → 150ms
 *     zxing-wasm                        解出 19/28   失败帧恒定 7-30ms
 *
 * 两张工人真的扫不出的快递单(韵达 79026574501031 / 极兔 JT3174160686838)只有 wasm 解得出。
 *
 * 🔴 顺带记下**试过但无效**的两条,别再走回头路:
 *   · TRY_HARDER:只多救「面单竖着放」,但失败帧从 10ms 涨到 150ms。扫码时绝大多数帧都是
 *     失败帧,等于把解码频率压到 1/15,手机上只会更慢。已否决。
 *   · 提摄像头分辨率:拿真实照片做过降采样阶梯(1440/1080/900/720/560),
 *     **同一张照片降到 720 该解出的照样解出** —— 识别率与帧宽度基本无关。已否决。
 *
 * ── 离线约束 ──────────────────────────────────────────────────────────
 * 内网访问不到 CDN,wasm 必须自托管。文件在 ./zxing-wasm/ 下,locateFile 显式指过去;
 * 路径按**本脚本自身的 URL**算,不按页面 URL,免得各页目录层级不同就崩。
 */
(function (global) {
  'use strict';

  // 本脚本所在目录 —— dynamic import 和 wasm 都以它为基准
  var BASE = (function () {
    var s = document.currentScript && document.currentScript.src;
    return s ? s.replace(/[^/]*$/, '') : './lib/';
  })();

  // 两条路径解同一批码型。面单是 Code128 居多,QR 留着是因为部分快递面单印二维码。
  var FORMATS_NATIVE = ['code_128', 'code_39', 'ean_13', 'ean_8', 'upc_a', 'itf', 'codabar', 'qr_code'];
  var FORMATS_WASM = ['Code128', 'Code39', 'EAN-13', 'EAN-8', 'UPC-A', 'ITF', 'Codabar', 'QRCode'];

  /* 🔴 `'BarcodeDetector' in window` 判不出真假 —— 无 GMS 的国产 Chromium 内核
     (华为浏览器、小米自带浏览器等)同样暴露这个 API,但底层没有 Google 服务,
     detect() 每帧空跑:镜头亮着、激光闪着,永远扫不出(2026-08-19 华为/小米真机实测)。
     所以加载时拿一张内置条码真扫一次,扫得出才算原生可用。

     ⚠️ 探针必须是 **Code128**,不能用 QR:有的引擎 QR 出得来、1D 出不来,用 QR 探会
     误判成「原生可用」,然后每帧空跑还落不到 wasm 兜底 —— 那正是这次要修的病。
     图是仓库自己的 qc/barcode.py 编的,内容 20250819,无业务含义。 */
  var PROBE_PNG = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAMYAAAAwAQAAAABiKzj0AAAAMklEQVR42mP4///DeebD55mZz9j8sfnwmfmMzX/+A2fs//9hYsAFRmVGZUZlRmWGggwA/0kPubWAeLcAAAAASUVORK5CYII=';
  var PROBE_VALUE = '20250819';

  var engine = 'pending';        // pending | native | wasm | none
  var probePromise = null;       // 原生能力探测(只跑一次)
  var wasmPromise = null;        // wasm 模块加载(只跑一次)
  var detector = null;
  var busy = false;              // 防止上一帧还没解完又进来一帧

  /* ---------- 原生能力探测 ---------- */
  function nativeUsable() {
    if (probePromise) return probePromise;
    probePromise = (function () {
      try {
        if (!('BarcodeDetector' in global)) return Promise.resolve(false);
        var img = new Image();
        img.src = PROBE_PNG;
        var loaded = img.decode
          ? img.decode()
          : new Promise(function (ok, no) { img.onload = ok; img.onerror = no; });
        return loaded.then(function () {
          return new global.BarcodeDetector({ formats: ['code_128'] }).detect(img);
        }).then(function (codes) {
          // 不只看「有没有结果」,还要看**解得对不对** —— 解错说明引擎不可信
          return !!(codes && codes.length && (codes[0].rawValue || '').trim() === PROBE_VALUE);
        }).catch(function () { return false; });
      } catch (e) { return Promise.resolve(false); }
    })();
    return probePromise;
  }

  /* ---------- wasm 加载 ---------- */
  function loadWasm() {
    if (wasmPromise) return wasmPromise;
    wasmPromise = import(BASE + 'zxing-wasm/reader/index.js').then(function (m) {
      m.prepareZXingModule({
        overrides: {
          locateFile: function (path, prefix) {
            return path.slice(-5) === '.wasm' ? BASE + 'zxing-wasm/reader/' + path : prefix + path;
          }
        }
      });
      return m;
    }).catch(function (e) {
      wasmPromise = null;             // 允许下次重试(现场 wifi 抖动不该一次失败就永久残废)
      throw e;
    });
    return wasmPromise;
  }

  /* ---------- 抓帧 ---------- */
  // 画布复用 —— 每帧新建 canvas 在低端机上会明显掉帧
  var cv = null, ctx = null;
  function grabImageData(video) {
    var w = video.videoWidth, h = video.videoHeight;
    if (!w || !h) return null;
    if (!cv) {
      cv = document.createElement('canvas');
      try { ctx = cv.getContext('2d', { willReadFrequently: true }); }
      catch (e) { ctx = cv.getContext('2d'); }
    }
    if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
    ctx.drawImage(video, 0, 0, w, h);
    return ctx.getImageData(0, 0, w, h);
  }

  /* ---------- 对外 ---------- */

  /** 预热:页面加载就调。探原生 + 拉 wasm(1MB,现场 wifi 慢,别等到点扫码才开始下)。 */
  function warmup() {
    return nativeUsable().then(function (ok) {
      if (ok) { engine = 'native'; return 'native'; }
      return loadWasm().then(function () { engine = 'wasm'; return 'wasm'; },
                             function () { engine = 'none'; return 'none'; });
    });
  }

  /**
   * 解一帧。**永远 resolve**,不抛 —— 单帧解不出是常态,调用方只管循环。
   * @returns {Promise<string|null>} 解出的字符串,或 null
   */
  function normalizeCandidates(codes, native) {
    var found = Object.create(null);
    var names = {code128:'Code128', code39:'Code39', ean13:'EAN-13', ean8:'EAN-8',
      upca:'UPC-A', itf:'ITF', codabar:'Codabar', qrcode:'QRCode'};
    (codes || []).forEach(function (code) {
      var raw = String((native ? code.rawValue : code.text) || '').trim();
      if (!raw) return;
      var format = String(code.format || '').replace(/[-_]/g, '').toLowerCase();
      var box = code.boundingBox;
      var area = box ? Math.max(0, Number(box.width) * Number(box.height)) || 0 : 0;
      if (!found[raw] || area > found[raw].area)
        found[raw] = {raw:raw, format:names[format] || code.format || '', area:area};
    });
    return Object.keys(found).map(function (raw) { return found[raw]; });
  }

  /** Return every code from one frame. Business pages decide what each code means. */
  function decodeCandidates(video) {
    if (busy) return Promise.resolve([]);
    busy = true;
    return warmup().then(function (eng) {
      if (eng === 'native') {
        if (!detector) detector = new global.BarcodeDetector({ formats: FORMATS_NATIVE });
        return detector.detect(video).then(function (codes) {
          return normalizeCandidates(codes, true);
        });
      }
      if (eng === 'wasm') {
        var data = grabImageData(video);
        if (!data) return [];
        return loadWasm().then(function (m) {
          return m.readBarcodes(data, { formats: FORMATS_WASM });
        }).then(function (rs) {
          return normalizeCandidates(rs, false);
        });
      }
      return [];
    }).catch(function () { return []; })
      .then(function (v) { busy = false; return v; });
  }

  // Keep the original contract for board, shelf, exception and older scan pages.
  function decode(video) {
    return decodeCandidates(video).then(function (codes) {
      return codes.length ? codes[0].raw : null;
    });
  }

  /** 引擎还没定下来时是 'pending';给排障用(receive.html 的 dbg 会打)。 */
  function which() { return engine; }

  /** 两条路径都不可用 —— 调用方据此提示「请用手动录入」。 */
  function unavailable() { return engine === 'none'; }

  global.MWScan = { warmup: warmup, decode: decode, decodeCandidates: decodeCandidates,
    engine: which, unavailable: unavailable };
})(window);
