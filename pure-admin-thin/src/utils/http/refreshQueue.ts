import type { PureHttpRequestConfig } from "./types.d";

type PendingRequest = {
  config: PureHttpRequestConfig;
  resolve: (config: PureHttpRequestConfig) => void;
  reject: (error: unknown) => void;
};

export class RefreshRequestQueue {
  private pending: PendingRequest[] = [];

  wait(config: PureHttpRequestConfig) {
    return new Promise<PureHttpRequestConfig>((resolve, reject) => {
      this.pending.push({ config, resolve, reject });
    });
  }

  resolve(token: string) {
    const pending = this.pending.splice(0);
    pending.forEach(({ config, resolve }) => {
      config.headers = config.headers || {};
      config.headers["Authorization"] = `Bearer ${token}`;
      resolve(config);
    });
  }

  reject(error: unknown) {
    const pending = this.pending.splice(0);
    pending.forEach(({ reject }) => reject(error));
  }
}
