/**
 * 输入即查的控制器 —— 防抖 + 取消在途 + 乱序兜底 + 输入法 + 最少字符数。
 *
 * 🔴 **为什么单独抽一个纯 TS 模块**:这几条纪律里最要命的是**竞态**,
 * 而竞态是「两个请求乱序返回」才暴露的时序问题 —— 写在 .vue 里就只能靠
 * 「某个字符串在不在文件里」来守,而那种断言**改坏了不会红**(本仓库反复栽过:
 * 标识符在文件里出现不止一处,删掉真正那处照样全绿)。
 * 抽出来之后可以用 `node:test` 真跑一遍:让旧请求晚于新请求 resolve,
 * 断言屏幕上留下的是**新**的那个。
 *
 * 四条纪律,每条都对应一个真会踩的坑:
 *
 *   ① 防抖挡不住竞态。防抖只推迟发起,挡不住已经在路上的慢请求。
 *      输 `PO2608` 时 `PO260` 那次因网络抖动晚回来,就会把结果盖回旧的 ——
 *      现象是「输得越快,结果越旧」。所以 **AbortController 与防抖两个都要**,
 *      再加一道 `seq` 序号兜底(abort 本身也可能来不及,尤其是响应已在解析中)。
 *
 *   ② 中文输入法。拼音输入过程中每敲一个字母都会触发 input,
 *      要靠 compositionstart/compositionend 把这一段圈掉;
 *      iOS 上 compositionend 可能晚于 input,所以 end 时要**再排一次**用最终值查。
 *
 *   ③ 最少字符数。输一个 `P` 会命中所有 PO —— 那不是搜索,是把全表倒出来,
 *      而且每敲一下倒一次。
 *
 *   ④ 出错**不清空已有结果**。把「网络出错」显示成「查不到」是两件事。
 */

export interface InstantSearchOptions<T> {
  /** 真正去查的人。**必须把 signal 透传给 fetch/axios**,否则取消不掉 */
  fetcher: (q: string, signal: AbortSignal) => Promise<T>;
  /** 命中(含空结果)时回调 —— 只有**最新那次**会走到这里 */
  onResult: (data: T, q: string) => void;
  /** 出错(不含"被自己取消")时回调 */
  onError: (err: unknown, q: string) => void;
  /** 查询串被清空时回调 —— 页面通常回到默认列表 */
  onCleared: () => void;
  /** 字数不够时回调,`msg` 为空串表示这个提示该收起来 */
  onTooShort: (msg: string, need: number) => void;
  /** 忙/闲。`stale` 为真表示屏幕上是旧结果、新的在路上 */
  onBusy: (busy: boolean) => void;
  /** 防抖毫秒。默认 300 —— 低于 200 现场每个字都发,高于 400 人会觉得卡 */
  debounceMs?: number;
  /** 最少字符数。默认 2;后端返回体里的 min_chars 可以随时覆盖它 */
  minChars?: number;
}

export class InstantSearch<T> {
  private opts: Required<Pick<InstantSearchOptions<T>, "debounceMs">> &
    InstantSearchOptions<T>;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private inflight: AbortController | null = null;
  /** 单调递增的请求序号 —— abort 的兜底:只有最新那次允许写屏 */
  private seq = 0;
  private composing = false;
  private minChars: number;
  private latest = "";

  constructor(opts: InstantSearchOptions<T>) {
    this.opts = { debounceMs: 300, ...opts };
    this.minChars = opts.minChars ?? 2;
  }

  /** 后端说了算 —— 前端不写死一个数 */
  setMinChars(n: number) {
    if (typeof n === "number" && n > 0) this.minChars = n;
  }

  /** 输入框的值变了 */
  input(v: string) {
    this.latest = v;
    this.clearTimer();
    this.cancelActive();
    // 🔴 拼音输入中不查 —— 输「板号」两个字会打出十几次请求
    if (this.composing) return;
    this.schedule();
  }

  compositionStart() {
    this.composing = true;
    this.clearTimer();
    this.cancelActive();
  }

  /**
   * 🔴 iOS 上 compositionend 可能**晚于** input,此刻传进来的才是最终值。
   * 所以这里要接受一个可选的 v 并**再排一次**,不能只把标志位放掉就完事。
   */
  compositionEnd(v?: string) {
    this.composing = false;
    if (typeof v === "string") this.latest = v;
    this.input(this.latest);
  }

  /** 点「查」或回车 —— 不等防抖 */
  flush(v?: string, options: { allowShort?: boolean } = {}) {
    if (typeof v === "string") this.latest = v;
    this.clearTimer();
    void this.run(options.allowShort === true);
  }

  /** 组件卸载时调 —— 别让定时器和在途请求活过页面 */
  dispose() {
    this.clearTimer();
    this.cancelActive();
  }

  private cancelActive() {
    this.inflight?.abort();
    this.inflight = null;
    this.seq++;
    this.opts.onBusy(false);
  }

  private clearTimer() {
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = undefined;
    }
  }

  private schedule() {
    this.clearTimer();
    this.timer = setTimeout(() => void this.run(), this.opts.debounceMs);
  }

  private async run(allowShort = false) {
    const q = (this.latest || "").trim();
    this.cancelActive();

    if (!q) {
      // 清空 → 回默认列表。**在途的也要掐掉**,否则它回来会把列表盖成搜索结果
      this.inflight?.abort();
      this.inflight = null;
      this.seq++;
      this.opts.onTooShort("", this.minChars);
      this.opts.onBusy(false);
      this.opts.onCleared();
      return;
    }

    if (q.length < this.minChars && !allowShort) {
      // 不发请求,但要说清楚为什么没动静 —— 静默不查会被读成「查不到」
      const need = this.minChars - q.length;
      this.opts.onTooShort(`再输 ${need} 个字符就开始查`, need);
      return;
    }
    this.opts.onTooShort("", 0);

    // ① 先掐在途的,再发新的
    this.inflight?.abort();
    const ctrl = new AbortController();
    this.inflight = ctrl;
    const mine = ++this.seq;

    this.opts.onBusy(true);
    try {
      const data = await this.opts.fetcher(q, ctrl.signal);
      // ② 序号兜底:更新的那次已经发出去了,这次的结果一律丢掉
      if (mine !== this.seq) return;
      this.opts.onResult(data, q);
    } catch (err) {
      if (ctrl.signal.aborted || isCanceled(err)) return; // 自己取消的,不是错
      if (mine !== this.seq) return;
      this.opts.onError(err, q);
    } finally {
      if (mine === this.seq) {
        this.inflight = null;
        this.opts.onBusy(false);
      }
    }
  }
}

/** axios 取消时抛的是 `CanceledError`(code=ERR_CANCELED),不是 DOMException */
function isCanceled(err: unknown): boolean {
  const e = err as { name?: string; code?: string } | null;
  return !!e && (e.name === "AbortError" || e.code === "ERR_CANCELED");
}
