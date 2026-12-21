/** The only module that knows about HTTP. UI code consumes typed functions. */

import type {
  AddToCartResponse,
  Cart,
  ClearCartResponse,
  ErrorEnvelope,
  Product,
} from './types';

export interface ApiFailure {
  code: string;
  message: string;
  status: number;
  details?: Record<string, unknown>;
}

/** Error object carrying a stable backend code instead of a raw response. */
export class ApiError extends Error implements ApiFailure {
  readonly code: string;
  readonly status: number;
  readonly details?: Record<string, unknown>;

  constructor(failure: ApiFailure) {
    super(failure.message);
    this.name = 'ApiError';
    this.code = failure.code;
    this.status = failure.status;
    this.details = failure.details;
  }
}

/** crypto.randomUUID is unavailable in some test runtimes; keep a safe fallback. */
export function newIdempotencyKey(): string {
  const uuid = globalThis.crypto?.randomUUID?.();
  if (uuid) return uuid;
  return `idem-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

async function readError(response: Response): Promise<ApiFailure> {
  let body: ErrorEnvelope | null = null;
  try {
    body = (await response.json()) as ErrorEnvelope;
  } catch {
    // A gateway may return HTML; fall back to a generic, non-leaking message.
  }
  return {
    code: body?.error?.code ?? 'E_NETWORK',
    message: body?.error?.message ?? `Request failed (HTTP ${response.status})`,
    status: response.status,
    details: body?.error?.details,
  };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: { Accept: 'application/json', ...init?.headers },
    });
  } catch {
    // Network failure is reported uniformly so the UI can offer a retry.
    throw new ApiError({ code: 'E_NETWORK', message: 'Cannot reach the server', status: 0 });
  }
  if (!response.ok) throw new ApiError(await readError(response));
  return (await response.json()) as T;
}

export function fetchProduct(id: string, signal?: AbortSignal): Promise<Product> {
  return request<Product>(`/api/products/${encodeURIComponent(id)}`, { signal });
}

export function fetchCart(signal?: AbortSignal): Promise<Cart> {
  return request<Cart>('/api/cart', { signal });
}

export function addToCart(
  skuId: string,
  quantity: number,
  idempotencyKey: string,
  signal?: AbortSignal,
): Promise<AddToCartResponse> {
  return request<AddToCartResponse>('/api/cart/items', {
    method: 'POST',
    signal,
    headers: {
      'Content-Type': 'application/json',
      'Idempotency-Key': idempotencyKey,
    },
    body: JSON.stringify({ skuId, quantity }),
  });
}

/** Empty the cart; the server restores every reserved unit in the same request. */
export function clearCart(signal?: AbortSignal): Promise<ClearCartResponse> {
  return request<ClearCartResponse>('/api/cart', { method: 'DELETE', signal });
}
