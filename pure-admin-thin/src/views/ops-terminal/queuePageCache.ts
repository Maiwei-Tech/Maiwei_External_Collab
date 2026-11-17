/** Bounded, session-memory cache. Scope includes owner, mutation revision and day. */
export class QueuePageCache<T> {
  private scope = "";
  private entries = new Map<string, { value: T; loadedAt: number }>();
  private ttl: number;
  private capacity: number;

  constructor(ttl = 5 * 60_000, capacity = 20) {
    this.ttl = ttl;
    this.capacity = capacity;
  }

  clear() {
    this.entries.clear();
  }

  private useScope(scope: string) {
    if (scope !== this.scope) {
      this.clear();
      this.scope = scope;
    }
  }

  get(scope: string, key: string, now = Date.now()) {
    this.useScope(scope);
    const entry = this.entries.get(key);
    if (!entry) return null;
    if (now - entry.loadedAt >= this.ttl) {
      this.entries.delete(key);
      return null;
    }
    this.entries.delete(key);
    this.entries.set(key, entry);
    return { value: structuredClone(entry.value), loadedAt: entry.loadedAt };
  }

  set(scope: string, key: string, value: T, now = Date.now()) {
    this.useScope(scope);
    this.entries.delete(key);
    this.entries.set(key, { value: structuredClone(value), loadedAt: now });
    while (this.entries.size > this.capacity) {
      this.entries.delete(this.entries.keys().next().value!);
    }
  }
}
