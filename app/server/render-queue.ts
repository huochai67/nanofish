export class RenderQueue {
  private readonly concurrency: number;
  private readonly maxPending: number;
  private readonly pending = new Set<() => void>();
  private active = 0;

  constructor(concurrency: number, maxPending: number) {
    this.concurrency = concurrency;
    this.maxPending = maxPending;
  }

  // Reject expired callers immediately, but keep active slots until cleanup finishes.
  run<T>(signal: AbortSignal, task: () => Promise<T>): Promise<T> | null {
    if (this.active >= this.concurrency && this.pending.size >= this.maxPending) {
      return null;
    }

    if (signal.aborted) return Promise.reject(signal.reason);
    const { promise, resolve, reject } = Promise.withResolvers<T>();
    const cancel = () => {
      this.pending.delete(start);
      reject(signal.reason);
    };
    const start = async () => {
      this.active++;
      try {
        resolve(await task());
      } catch (error) {
        reject(error);
      } finally {
        signal.removeEventListener("abort", cancel);
        this.active--;
        const next = this.pending.values().next().value;
        if (next) {
          this.pending.delete(next);
          next();
        }
      }
    };

    signal.addEventListener("abort", cancel, { once: true });
    if (this.active < this.concurrency) void start();
    else this.pending.add(start);
    return promise;
  }
}
