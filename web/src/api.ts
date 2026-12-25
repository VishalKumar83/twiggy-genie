export type { CartView, ChatEvent, OrderView, User } from './types';

/** Signed-in users rely on an HttpOnly cookie. Only throwaway guests keep a token here, for this tab. */
const GUEST = 'twiggy_guest';
export const guest = {
  get: () => sessionStorage.getItem(GUEST),
  set: (token: string | null) => (token ? sessionStorage.setItem(GUEST, token) : sessionStorage.removeItem(GUEST)),
};

/** Whether this browser signed in before. If not, the welcome page shows at once instead of waiting for the server. */
const RETURNING = 'twiggy_returning';
export const returning = {
  get: () => localStorage.getItem(RETURNING) === '1' || guest.get() !== null,
  set: (yes: boolean) => (yes ? localStorage.setItem(RETURNING, '1') : localStorage.removeItem(RETURNING)),
};

export class ApiError extends Error {
  constructor(message: string, public code: string, public status: number) { super(message); }
}

async function send(method: string, path: string, body?: unknown) {
  const token = guest.get();
  const res = await fetch(`/api${path}`, {
    method,
    headers: { ...(body !== undefined && { 'Content-Type': body instanceof Blob ? body.type : 'application/json' }), ...(token && { Authorization: `Bearer ${token}` }) },
    body: body === undefined || body instanceof Blob ? body : JSON.stringify(body),
  }).catch(() => { throw new ApiError('You seem to be offline. Check your connection and try again.', 'OFFLINE', 0); });
  if (res.ok) return res;
  const error = (await res.json().catch(() => null))?.error;
  throw new ApiError(error?.message ?? 'Something went wrong. Please try again.', error?.code ?? 'UNKNOWN', res.status);
}

export const api = async <T = any>(method: string, path: string, body?: unknown): Promise<T> => (await send(method, path, body)).json();

/** Reads a server-sent event stream. fetch is used because EventSource cannot POST or send a guest token. */
export async function stream<T>(method: string, path: string, body: unknown, onEvent: (event: T) => void) {
  const reader = (await send(method, path, body)).body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += value;
    const parts = buffer.split('\n\n');
    buffer = parts.pop()!;
    for (const p of parts) if (p.startsWith('data:')) onEvent(JSON.parse(p.slice(5)));
  }
}
