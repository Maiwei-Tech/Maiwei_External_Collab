interface Storage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

type Exclusive = <T>(name: string, action: () => T) => Promise<T>;

const browserLock: Exclusive = (name, action) => {
  if (!navigator.locks) {
    return Promise.reject(
      new Error(
        "当前入口不支持安全点歌，请使用 HTTPS 入口和新版 Chrome 或 Edge"
      )
    );
  }
  return navigator.locks.request(name, action);
};

export function requestKeys(
  storage: Storage,
  username: string,
  exclusive = browserLock
) {
  const namespace = `jukebox:pending:${encodeURIComponent(username)}:`;
  return {
    get(songId: string): Promise<string> {
      const slot = namespace + encodeURIComponent(songId);
      return exclusive(slot, () => {
        const value = storage.getItem(slot);
        if (value) {
          if (!/^[a-f0-9-]{36}$/.test(value))
            throw new Error("点歌请求记录无法读取，请联系管理员核对后恢复");
          return value;
        }
        const key = crypto.randomUUID();
        storage.setItem(slot, key);
        return key;
      });
    },
    accepted(songId: string, key: string): Promise<void> {
      const slot = namespace + encodeURIComponent(songId);
      return exclusive(slot, () => {
        if (storage.getItem(slot) === key) storage.setItem(slot, "");
      });
    }
  };
}
