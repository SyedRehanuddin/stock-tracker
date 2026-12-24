import { expect, it } from 'vitest';
import { createRecoveryOperationGuard } from '../src/lib/recovery-operation';

it('aborts an invalidated pending response so it cannot restore a stale success notice', async () => {
  const guard = createRecoveryOperationGuard();
  const operation = guard.begin();
  let release!: () => void;
  const response = new Promise<void>(resolve => { release = resolve; });
  let notice = '';
  const pending = response.then(() => { if (!operation.signal.aborted) notice = 'stale success'; });
  expect(guard.invalidate()).toBe(true);
  release(); await pending;
  expect(operation.signal.aborted).toBe(true);
  expect(notice).toBe('');
});
it('an invalidated completion cannot finish a newer manual operation', () => {
  const guard = createRecoveryOperationGuard();
  const stale = guard.begin();
  guard.invalidate();
  const current = guard.begin();
  expect(guard.finish(stale.signal)).toBe(false);
  expect(current.signal.aborted).toBe(false);
  expect(guard.finish(current.signal)).toBe(true);
});
it('a confirmed reset can finish before its own session refresh without becoming ambiguous', () => {
  const guard = createRecoveryOperationGuard();
  const operation = guard.begin();
  expect(guard.finish(operation.signal)).toBe(true);
  expect(guard.invalidate()).toBe(false);
  expect(operation.signal.aborted).toBe(false);
});
