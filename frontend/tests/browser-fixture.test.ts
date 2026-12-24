import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { expect, it } from 'vitest';

it('browser fixture cleanup requires a current run claim and never deletes foreign shared counters', () => {
  const root = fileURLToPath(new URL('../../', import.meta.url));
  const script = [
    'import time, asyncio, sys',
    'from uvicorn import Config',
    'from tools.day21_server import LOCAL_TLS_LOOP',
    "assert sys.platform != 'win32' or Config('unused',loop=LOCAL_TLS_LOOP).get_loop_factory() is asyncio.SelectorEventLoop",
    'from backend.tests.browser_harness import owned_cleanup_keys',
    'from backend.app.auth.service import rate_key',
    "prefix='fictional-browser-ui-'+'a'*32+'-'",
    "email=prefix+'1@example.com'",
    "account=rate_key('login','account',email)",
    "peer=rate_key('login','peer','127.0.0.1')",
    "claim={'prefix':prefix,'created':time.time()}",
    "assert owned_cleanup_keys(prefix,[email],{account:1,peer:1},claim)=={account,peer}",
    "assert owned_cleanup_keys(prefix,[],{},claim)==set()",
    "owner='11111111-1111-4111-8111-111111111111'",
    "reauth=rate_key('reauth','account',owner)",
    "reauth_peer=rate_key('reauth','peer','127.0.0.1')",
    "assert owned_cleanup_keys(prefix,[email],{reauth:2,reauth_peer:2},claim,[owner])=={reauth,reauth_peer}",
    "for rows,owners in [({reauth:2,reauth_peer:2},[]),({reauth:1,reauth_peer:2},[owner]),({reauth:2,reauth_peer:1},[owner])]:",
    ' try: owned_cleanup_keys(prefix,[email],rows,claim,owners)',
    ' except ValueError: pass',
    ' else: raise AssertionError("Unproven owner UUID reauth cleanup accepted.")',
    'for emails,rows,proof in [([], {peer:1},claim),([email],{account:1,peer:2},claim),([email],{account:1,peer:1},{}),([email],{account:1,peer:1},{**claim,"created":0})]:',
    ' try: owned_cleanup_keys(prefix,emails,rows,proof)',
    ' except ValueError: pass',
    ' else: raise AssertionError("Unproven shared cleanup accepted.")',
  ].join('\n');
  const result = spawnSync(root + '.venv/Scripts/python.exe', ['-B', '-c', script], { cwd: root, encoding: 'utf8', windowsHide: true });
  expect(result.status, 'Pure cleanup ownership checks must pass without opening a database').toBe(0);
});
