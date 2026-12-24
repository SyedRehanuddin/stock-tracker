/** A pending write belongs to one period of confirmed auth readiness. */
export function createRecoveryOperationGuard() {
  let current: AbortController | null = null;
  return {
    begin() { current?.abort(); current = new AbortController(); return current; },
    invalidate() {
      if (!current) return false;
      const interrupted = !current.signal.aborted;
      current.abort(); current = null;
      return interrupted;
    },
    finish(signal: AbortSignal) {
      if (current?.signal !== signal) return false;
      current = null;
      return true;
    },
  };
}
