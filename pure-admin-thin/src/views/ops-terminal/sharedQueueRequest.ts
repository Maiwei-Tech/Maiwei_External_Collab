/** One bounded in-flight bundle; switching scope cancels obsolete work. */
export class SharedQueueRequest<T> {
  private pending?: {
    key: string;
    controller: AbortController;
    promise: Promise<T>;
  };

  cancel() {
    this.pending?.controller.abort();
    this.pending = undefined;
  }

  get(key: string, fetcher: (signal: AbortSignal) => Promise<T>) {
    if (this.pending?.key === key) return this.pending.promise;
    this.cancel();
    const controller = new AbortController();
    const promise = fetcher(controller.signal).finally(() => {
      if (this.pending?.controller === controller) this.pending = undefined;
    });
    this.pending = { key, controller, promise };
    return promise;
  }
}
