import { describe, expect, it } from 'vitest';
import { createBrowserAuthClient, AuthError } from '../src/lib/browser-auth';
import { createAuthSession } from '../src/lib/auth-session';

const account = { id: '06f64a44-2504-44f0-8dce-de052dcb1f43', email: 'member@example.com', role: 'MEMBER', status: 'ACTIVE', created_at: '2026-10-19T10:00:00Z' };
const json = (data: unknown) => new Response(JSON.stringify(data), { headers: { 'Content-Type': 'application/json' } });
function setup() {
  const client = createBrowserAuthClient({ origin: () => 'https://localhost', transport: async path => json(String(path).endsWith('/csrf') ? { csrf_token: 'non-bearer-proof' } : account) });
  return createAuthSession(client);
}
describe('owner-read session rejection', () => {
  it('forgets identity synchronously when an owner request proves expiry', async () => {
    const session = setup(); await session.refresh();
    session.rejectRead(account.id, new AuthError('session-expired', 'Sign in again.'));
    expect(session.getSnapshot()).toMatchObject({ status: 'anonymous', account: null, checking: false });
    expect(session.getSnapshot().notice).toMatch(/signed out/);
  });
  it('requires an explicit session check after cookie boundary rejection', async () => {
    const session = setup(); await session.refresh();
    session.rejectRead(account.id, new AuthError('csrf', 'Security rejected.'));
    expect(session.getSnapshot()).toMatchObject({ status: 'unavailable', account: null, needsCheck: true });
  });
  it('does not let a stale foreign-owner request invalidate the current account', async () => {
    const session = setup(); await session.refresh();
    session.rejectRead('foreign-owner', new AuthError('session-expired', 'Expired.'));
    expect(session.getSnapshot()).toMatchObject({ status: 'authenticated', account });
  });
  it('does not sign a valid account out for an ordinary network failure', async () => {
    const session = setup(); await session.refresh();
    session.rejectRead(account.id, new AuthError('unavailable', 'Offline.'));
    expect(session.getSnapshot()).toMatchObject({ status: 'authenticated', account });
  });
});

it('invalidates a recognized owner immediately on a cross-tab session notice',async()=>{
  const session=setup();await session.refresh();
  const pending=session.sessionChanged();
  expect(session.getSnapshot()).toMatchObject({account:null,status:'checking',checking:true});
  await pending;
  expect(session.getSnapshot()).toMatchObject({account,status:'authenticated'});
});
it('a session notice supersedes an older in-flight identity response',async()=>{
  const second={...account,id:'06f64a44-2504-44f0-8dce-de052dcb1f44',email:'other@example.com'};
  let release!: (value: Response)=>void;
  const stale=new Promise<Response>(resolve=>{release=resolve;});
  const responses=[json({csrf_token:'first'}),json(account),json({csrf_token:'old'}),stale,json({csrf_token:'new'}),json(second)];
  const client=createBrowserAuthClient({origin:()=> 'https://localhost',transport:async()=>responses.shift()!});
  const session=createAuthSession(client);await session.refresh();
  const old=session.refresh();await new Promise(resolve=>setTimeout(resolve,0));
  await session.sessionChanged();
  release(json(account));await old;
  expect(session.getSnapshot()).toMatchObject({account:second,status:'authenticated',checking:false});
});
it('forgets the account after a password reset, asks for new cookies and never signs in by itself', async () => {
  const seen: string[] = [];
  const answers = [json({ csrf_token: 'before' }), json(account), json({ csrf_token: 'after' }), new Response('{}', { status: 401, headers: { 'Content-Type': 'application/json' } })];
  const session = createAuthSession(createBrowserAuthClient({ origin: () => 'https://localhost', transport: async path => { seen.push(String(path)); return answers.shift()!; } }));
  await session.refresh();
  expect(session.getSnapshot().account?.id).toBe(account.id);
  await session.recoveryCompleted();
  expect(session.getSnapshot()).toMatchObject({ status: 'anonymous', account: null, needsCheck: false });
  expect(session.getSnapshot().notice).toContain('Password saved');
  expect(session.getSnapshot().notice).not.toContain('Telegram');
  expect(seen.some(path => path.endsWith('/login'))).toBe(false);
});
