const prefix = '/api/browser/auth/';
export const recoveryProxyPattern = '^/api/browser/auth/(?:verification(?:/request|/confirm)?|recovery/(?:request|reset))$';
export function recoveryPathAllowed(method: string | undefined, path: string): boolean {
  return method === 'GET' && path === prefix + 'verification' || method === 'POST' && ['verification/request', 'verification/confirm', 'recovery/request', 'recovery/reset'].some(suffix => path === prefix + suffix);
}
