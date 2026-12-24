import { describe, expect, it } from 'vitest';
import { localHostAllowed, parseLocalHttps, securityHeaders } from '../dev/local-https';

describe('local HTTPS boundary', () => {
  it('does not activate HTTPS/auth proxy implicitly for the HTTP demo', () => {
    expect(parseLocalHttps({})).toBeNull();
  });
  it('accepts only an explicit localhost HTTPS origin and loopback backend port', () => {
    expect(parseLocalHttps({ STOCKTRACKER_HTTPS: '1' })).toEqual({ origin: 'https://localhost:5173', port: 5173, backendPort: 8000 });
    expect(parseLocalHttps({ STOCKTRACKER_HTTPS: '1', STOCKTRACKER_HTTPS_ORIGIN: 'https://localhost:5175', STOCKTRACKER_BACKEND_PORT: '8001' })?.backendPort).toBe(8001);
  });
  it.each(['http://localhost:5173', 'https://evil.invalid:5173', 'https://localhost:5173/path', 'https://user@localhost:5173', 'https://localhost:5173?x=1', 'https://localhost:5173#x', 'https://localhost:443', 'https://localhost:99999'])('rejects unsafe development origin %s', origin => {
    expect(() => parseLocalHttps({ STOCKTRACKER_HTTPS: '1', STOCKTRACKER_HTTPS_ORIGIN: origin })).toThrow('Local HTTPS');
  });
  it.each(['0', '80', '8000/evil', '65536', 'NaN'])('rejects invalid upstream port %s', port => {
    expect(() => parseLocalHttps({ STOCKTRACKER_HTTPS: '1', STOCKTRACKER_BACKEND_PORT: port })).toThrow('Local HTTPS');
  });
  it('requires explicit same-origin referrers, per-response CSP nonce and no unsafe script execution', () => {
    const headers = securityHeaders('abcdefghijklmnopqrstuvwx', 'https://localhost:5173');
    expect(headers['Referrer-Policy']).toBe('same-origin');
    expect(headers['Content-Security-Policy']).toContain("'nonce-abcdefghijklmnopqrstuvwx'");
    expect(headers['Content-Security-Policy']).not.toMatch(/unsafe-inline|unsafe-eval/);
    expect(headers['Content-Security-Policy']).toContain('frame-ancestors');
    expect(headers['Content-Security-Policy']).toContain('wss://localhost:5173');
    expect(headers['X-Content-Type-Options']).toBe('nosniff');
  });
});


describe('HTTP/1 Host and HTTP/2 authority', () => {
  it('accepts only the exact configured host and port on either protocol', () => {
    expect(localHostAllowed({ host: 'localhost:5173' }, 'localhost:5173')).toBe(true);
    expect(localHostAllowed({ ':authority': 'localhost:5173' }, 'localhost:5173')).toBe(true);
  });
  it.each([{}, { host: 'localhost' }, { host: 'localhost:5174' }, { host: 'evil.invalid:5173' }, { host: ['localhost:5173'] }, { host: 'localhost:5173', ':authority': 'evil.invalid:5173' }])('rejects missing, ambiguous or foreign hosts %j', headers => {
    expect(localHostAllowed(headers, 'localhost:5173')).toBe(false);
  });
});
