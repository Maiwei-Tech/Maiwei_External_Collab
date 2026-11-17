interface Controller {
  destroy(): void;
}

interface MountOptions {
  element: HTMLElement;
  url: string;
  height: number;
  getAssertion(): Promise<string>;
  onError(error: Error): void;
}

export interface JukeboxSdk {
  mount(options: MountOptions): Controller;
}

export function connectJukebox(options: {
  element: HTMLElement;
  checkStatus(signal: AbortSignal): Promise<unknown>;
  getTicket(signal: AbortSignal): Promise<string>;
  loadSdk(): Promise<JukeboxSdk>;
  onError(error: unknown): void;
}) {
  const scope = new AbortController();
  let controller: Controller | undefined;
  const ready = (async () => {
    try {
      await options.checkStatus(scope.signal);
      if (scope.signal.aborted) return;
      const sdk = await options.loadSdk();
      if (scope.signal.aborted) return;
      controller = sdk.mount({
        element: options.element,
        url: "/music/join?sso=1",
        height: 720,
        async getAssertion() {
          scope.signal.throwIfAborted();
          const assertion = await options.getTicket(scope.signal);
          scope.signal.throwIfAborted();
          return assertion;
        },
        onError: error => {
          if (!scope.signal.aborted) options.onError(error);
        }
      });
    } catch (error) {
      if (!scope.signal.aborted) options.onError(error);
    }
  })();
  return {
    ready,
    destroy() {
      scope.abort();
      controller?.destroy();
      controller = undefined;
    }
  };
}
