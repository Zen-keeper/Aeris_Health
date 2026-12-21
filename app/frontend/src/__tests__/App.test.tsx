import './setup-node';

import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import App from '../App';
import {
  resetAnalyticsSink,
  setAnalyticsSink,
  type AnalyticsEvent,
} from '../analytics';
import type { Cart, Product } from '../types';
import { EMPTY_CART } from '../types';
import { makeProduct } from './fixtures';

interface FetchCall {
  url: string;
  init?: RequestInit;
}

interface MockOptions {
  product?: Product;
  cart?: Cart;
  addStatus?: number;
  addBody?: unknown;
  failFirstProduct?: boolean;
  stockAfterAdd?: number;
  stockAfterClear?: number;
  addDelayMs?: number;
  clearDelayMs?: number;
  clearStatus?: number;
  clearBody?: unknown;
}

function reply(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function captureAnalytics(): AnalyticsEvent[] {
  const events: AnalyticsEvent[] = [];
  setAnalyticsSink((event) => events.push(event));
  return events;
}

function eventsOf<K extends AnalyticsEvent['event']>(
  events: AnalyticsEvent[],
  name: K,
): Extract<AnalyticsEvent, { event: K }>[] {
  return events.filter(
    (event): event is Extract<AnalyticsEvent, { event: K }> => event.event === name,
  );
}

function mockApi(options: MockOptions = {}): FetchCall[] {
  const calls: FetchCall[] = [];
  const product = options.product ?? makeProduct();
  let currentCart: Cart = options.cart ?? EMPTY_CART;
  let productLoads = 0;
  let cleared = false;

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });

    if (url.includes('/api/products/')) {
      productLoads += 1;
      if (options.failFirstProduct && productLoads === 1) {
        return reply(
          { error: { code: 'E_NETWORK', message: 'Cannot reach the server' } },
          503,
        );
      }
      if (cleared && options.stockAfterClear !== undefined) {
        const restored: Product = {
          ...product,
          skus: product.skus.map((sku) => ({
            ...sku,
            availableQuantity: options.stockAfterClear as number,
          })),
        };
        return reply(restored);
      }
      if (options.stockAfterAdd !== undefined && productLoads > 1) {
        const refreshed: Product = {
          ...product,
          skus: product.skus.map((sku) => ({
            ...sku,
            availableQuantity: options.stockAfterAdd as number,
          })),
        };
        return reply(refreshed);
      }
      return reply(product);
    }
    if (url === '/api/cart' && init?.method === 'DELETE') {
      if (options.clearDelayMs) {
        await new Promise((resolve) => setTimeout(resolve, options.clearDelayMs));
      }
      if (options.clearBody !== undefined) {
        return reply(options.clearBody, options.clearStatus ?? 500);
      }
      const restoredItemCount = currentCart.totalItemCount;
      cleared = true;
      currentCart = EMPTY_CART;
      return reply({ cart: currentCart, restoredItemCount });
    }
    if (url === '/api/cart' && init?.method !== 'POST') return reply(currentCart);
    if (url === '/api/cart/items') {
      // Simulate network latency so a double click lands while the first add is
      // still in flight — that is the window the UI guard must protect.
      if (options.addDelayMs) {
        await new Promise((resolve) => setTimeout(resolve, options.addDelayMs));
      }
      if (options.addBody !== undefined) {
        return reply(options.addBody, options.addStatus ?? 201);
      }
      const body = JSON.parse(String(init?.body)) as { skuId: string; quantity: number };
      const item = {
        skuId: body.skuId,
        quantity: body.quantity,
        unitPriceMinor: 3900,
        lineTotalMinor: 3900 * body.quantity,
        name: body.skuId,
        image: '/images/tee-graphite.svg',
      };
      currentCart = {
        items: [item],
        totalItemCount: body.quantity,
        subtotalMinor: item.lineTotalMinor,
      };
      return reply(
        {
          item,
          cart: currentCart,
          remainingStock: 3,
          quantityAdded: body.quantity,
          replayed: false,
        },
        options.addStatus ?? 201,
      );
    }
    return reply({ error: { code: 'E_NOT_FOUND', message: 'No route' } }, 404);
  }) as typeof fetch;

  return calls;
}

async function selectVariant(colour: string, size: string) {
  await userEvent.click(screen.getByRole('button', { name: `Colour ${colour}` }));
  await userEvent.click(screen.getByRole('button', { name: `Size ${size}` }));
}

async function openReadyPage() {
  render(<App />);
  await screen.findByRole('heading', { name: 'Aeris Everyday Tee' });
}

const originalFetch = globalThis.fetch;
afterEach(() => {
  cleanup();
  globalThis.fetch = originalFetch;
  resetAnalyticsSink();
});

test('product load failure is retryable', async () => {
  mockApi({ failFirstProduct: true });
  render(<App />);

  const alert = await screen.findByRole('alert');
  assert.ok((alert.textContent ?? '').includes('Cannot reach the server'));
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
  assert.ok(await screen.findByRole('heading', { name: 'Aeris Everyday Tee' }));
});

test('an impossible combination is disabled after the conflicting colour is chosen', async () => {
  mockApi();
  await openReadyPage();

  await userEvent.click(screen.getByRole('button', { name: 'Colour Sage' }));
  const sizeL = screen.getByRole('button', {
    name: 'Size L, unavailable with current selection',
  }) as HTMLButtonElement;
  assert.equal(sizeL.disabled, true);
});

test('add-to-cart is disabled for an out-of-stock SKU', async () => {
  mockApi();
  await openReadyPage();

  await selectVariant('Graphite', 'L');
  assert.equal(
    (screen.getByRole('button', { name: 'Add to cart' }) as HTMLButtonElement).disabled,
    true,
  );
  assert.ok((screen.getByText(/Out of stock/).textContent ?? '').includes('Out of stock'));
});

test('quantity is clamped when the selected SKU changes', async () => {
  mockApi();
  await openReadyPage();

  await selectVariant('Graphite', 'XS');
  const quantity = screen.getByLabelText('Quantity') as HTMLInputElement;
  fireEvent.change(quantity, { target: { value: '4' } });
  assert.equal(quantity.value, '4');

  await userEvent.click(screen.getByRole('button', { name: 'Colour Sand' }));
  await userEvent.click(screen.getByRole('button', { name: 'Size M' }));
  assert.equal(quantity.value, '1');
});

test('a rapid double click sends only one POST with an idempotency key', async () => {
  const calls = mockApi({ addDelayMs: 120 });
  await openReadyPage();
  await selectVariant('Graphite', 'M');

  await userEvent.dblClick(screen.getByRole('button', { name: 'Add to cart' }));

  const posts = calls.filter((call) => call.init?.method === 'POST');
  await waitFor(() => assert.equal(posts.length, 1));
  const headers = posts[0].init?.headers as Record<string, string>;
  assert.ok(headers['Idempotency-Key']);
});

test('success is announced and the cart count updates', async () => {
  mockApi();
  await openReadyPage();
  await selectVariant('Graphite', 'M');

  await userEvent.click(screen.getByRole('button', { name: 'Add to cart' }));

  const status = await screen.findByRole('status');
  assert.ok(
    (status.textContent ?? '').includes('Added 1 × Graphite / M to your cart.'),
  );
  assert.ok(screen.getByLabelText('Cart contains 1 items'));
});

test('insufficient stock from the server is announced as an error', async () => {
  mockApi({
    addStatus: 409,
    addBody: {
      error: { code: 'E_INSUFFICIENT_STOCK', message: 'Only 0 unit(s) are available' },
    },
  });
  await openReadyPage();
  await selectVariant('Graphite', 'M');

  await userEvent.click(screen.getByRole('button', { name: 'Add to cart' }));

  const alert = await screen.findByRole('alert');
  assert.ok((alert.textContent ?? '').includes('Only 0 unit(s) are available'));
});

test('newer stock is refreshed after a successful add without a page reload', async () => {
  mockApi({ stockAfterAdd: 2 });
  await openReadyPage();
  await selectVariant('Graphite', 'M');
  assert.ok((screen.getByText(/5 available/).textContent ?? '').includes('5 available'));

  await userEvent.click(screen.getByRole('button', { name: 'Add to cart' }));

  await waitFor(() => {
    assert.ok((screen.getByText(/2 available/).textContent ?? '').includes('2 available'));
  });
});

test('quantity accepts digits, clamps above stock with a red alert, and clears it on valid input', async () => {
  mockApi();
  await openReadyPage();
  await selectVariant('Graphite', 'XS');
  const input = screen.getByLabelText('Quantity') as HTMLInputElement;

  fireEvent.change(input, { target: { value: '3' } });
  assert.equal(input.value, '3');
  assert.equal(screen.queryByRole('alert'), null);

  fireEvent.change(input, { target: { value: '999' } });
  assert.equal(input.value, '5');
  assert.equal(input.getAttribute('aria-invalid'), 'true');
  assert.ok((screen.getByRole('alert').textContent ?? '').includes('Maximum 5 available'));

  fireEvent.change(input, { target: { value: '2' } });
  assert.equal(input.value, '2');
  assert.equal(input.getAttribute('aria-invalid'), null);
  assert.equal(screen.queryByRole('alert'), null);
});

test('a quantity warning fades after 2s while the clamped maximum remains visible', async () => {
  mockApi();
  await openReadyPage();
  await selectVariant('Graphite', 'XS');
  const input = screen.getByLabelText('Quantity') as HTMLInputElement;

  fireEvent.change(input, { target: { value: '999' } });
  assert.equal(input.value, '5');
  assert.ok((screen.getByRole('alert').textContent ?? '').includes('Maximum 5 available'));

  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 2100));
  });

  assert.equal(screen.queryByRole('alert'), null);
  assert.equal(input.value, '5');
  assert.equal(input.getAttribute('aria-invalid'), null);
});

test('quantity rejects non-digits and restores the last valid value on blur', async () => {
  mockApi();
  await openReadyPage();
  await selectVariant('Graphite', 'XS');
  const input = screen.getByLabelText('Quantity') as HTMLInputElement;

  fireEvent.change(input, { target: { value: '2' } });
  fireEvent.change(input, { target: { value: '2a' } });
  assert.equal(input.value, '2');
  assert.ok((screen.getByRole('alert').textContent ?? '').includes('Only digits are allowed'));

  fireEvent.change(input, { target: { value: 'abc' } });
  assert.equal(input.value, '');
  fireEvent.blur(input);
  assert.equal(input.value, '2');
  assert.equal(screen.queryByRole('alert'), null);
});

test('clearing the cart empties it, restores stock and is announced', async () => {
  const calls = mockApi({ stockAfterAdd: 3, stockAfterClear: 5 });
  await openReadyPage();
  await selectVariant('Graphite', 'M');
  await userEvent.click(screen.getByRole('button', { name: 'Add to cart' }));
  await waitFor(() => assert.ok(screen.getByLabelText('Cart contains 1 items')));

  await userEvent.click(screen.getByRole('button', { name: 'Clear cart' }));

  assert.ok(
    (screen.getByRole('status').textContent ?? '').includes(
      'Cart cleared. 1 item(s) returned to stock.',
    ),
  );
  assert.ok(screen.getByLabelText('Cart contains 0 items'));
  assert.ok((screen.getByText(/5 available/).textContent ?? '').includes('5 available'));
  assert.ok(
    calls.some((call) => call.url === '/api/cart' && call.init?.method === 'DELETE'),
  );
});

test('a rapid double click on Clear cart sends only one DELETE', async () => {
  const calls = mockApi({ addDelayMs: 20, clearDelayMs: 120 });
  await openReadyPage();
  await selectVariant('Graphite', 'M');
  await userEvent.click(screen.getByRole('button', { name: 'Add to cart' }));
  await waitFor(() => assert.ok(screen.getByLabelText('Cart contains 1 items')));

  await userEvent.dblClick(screen.getByRole('button', { name: 'Clear cart' }));

  const deletes = calls.filter(
    (call) => call.url === '/api/cart' && call.init?.method === 'DELETE',
  );
  await waitFor(() => assert.equal(deletes.length, 1));
});

test('a failed clear is announced and the cart is reconciled with the server', async () => {
  mockApi({
    cart: {
      items: [
        {
          skuId: 'graphite-m',
          quantity: 1,
          unitPriceMinor: 3900,
          lineTotalMinor: 3900,
          name: 'Graphite / M',
          image: '/images/tee-graphite.svg',
        },
      ],
      totalItemCount: 1,
      subtotalMinor: 3900,
    },
    clearStatus: 500,
    clearBody: { error: { code: 'E_INTERNAL', message: 'Unexpected error' } },
  });
  await openReadyPage();

  await userEvent.click(screen.getByRole('button', { name: 'Clear cart' }));

  assert.ok((screen.getByRole('alert').textContent ?? '').includes('Unexpected error'));
  assert.ok(screen.getByLabelText('Cart contains 1 items'));
});

test('view_item is emitted once on first successful load, not on refetches', async () => {
  const events = captureAnalytics();
  mockApi();
  await openReadyPage();
  assert.equal(eventsOf(events, 'view_item').length, 1);

  await selectVariant('Graphite', 'M');
  await userEvent.click(screen.getByRole('button', { name: 'Add to cart' }));
  await waitFor(() => assert.ok(screen.getByLabelText('Cart contains 1 items')));

  assert.equal(eventsOf(events, 'view_item').length, 1);
  const view = eventsOf(events, 'view_item')[0];
  assert.equal(view.params.currency, 'USD');
  assert.equal(view.params.items[0].item_id, 'graphite-xs');
  // Keep these equal to the payloads documented in app/README.md section 8.
  assert.equal(view.params.items[0].item_name, 'Aeris Everyday Tee');
  assert.equal(view.params.items[0].item_variant, 'Colour=graphite, Size=xs');
});

test('select_item fires only when an option value actually changes', async () => {
  const events = captureAnalytics();
  mockApi();
  await openReadyPage();

  await userEvent.click(screen.getByRole('button', { name: 'Colour Graphite' }));
  await userEvent.click(screen.getByRole('button', { name: 'Colour Graphite' }));
  assert.equal(eventsOf(events, 'select_item').length, 1);

  await userEvent.click(screen.getByRole('button', { name: 'Size M' }));
  const selections = eventsOf(events, 'select_item');
  assert.equal(selections.length, 2);
  assert.equal(selections[0].params.interaction_type, 'colour');
  assert.equal(selections[1].params.interaction_type, 'size');
  assert.equal(selections[1].params.item_list_id, 'aeris-tee-001');
  assert.equal(selections[1].params.items[0].item_variant, 'Colour=graphite, Size=m');
  assert.equal(selections[1].params.items[0].item_name, 'Aeris Everyday Tee');
  assert.equal(selections[1].params.items[0].item_id, 'graphite-m');
});

test('add_to_cart is emitted once per successful intent with no sensitive fields', async () => {
  const events = captureAnalytics();
  mockApi({ addDelayMs: 80 });
  await openReadyPage();
  await selectVariant('Graphite', 'M');

  await userEvent.dblClick(screen.getByRole('button', { name: 'Add to cart' }));
  await waitFor(() => assert.ok(screen.getByLabelText('Cart contains 1 items')));

  const adds = eventsOf(events, 'add_to_cart');
  assert.equal(adds.length, 1);
  assert.equal(adds[0].params.items[0].quantity, 1);
  assert.equal(adds[0].params.value, 39);
  assert.equal(adds[0].params.items[0].item_name, 'Graphite / M');
  assert.equal(adds[0].params.items[0].item_variant, 'Colour=graphite, Size=m');
  const serialized = JSON.stringify(events);
  assert.equal(serialized.includes('Idempotency'), false);
  assert.equal(serialized.toLowerCase().includes('token'), false);
});

test('a failed add emits no add_to_cart event', async () => {
  const events = captureAnalytics();
  mockApi({
    addStatus: 409,
    addBody: {
      error: { code: 'E_INSUFFICIENT_STOCK', message: 'Only 0 unit(s) are available' },
    },
  });
  await openReadyPage();
  await selectVariant('Graphite', 'M');

  await userEvent.click(screen.getByRole('button', { name: 'Add to cart' }));
  await screen.findByRole('alert');

  assert.equal(eventsOf(events, 'add_to_cart').length, 0);
});

test('incomplete selection shows guidance and keeps add and clear disabled', async () => {
  mockApi();
  await openReadyPage();

  assert.ok(
    (screen.getByText(/Select a colour and size/).textContent ?? '').includes(
      'Select a colour and size',
    ),
  );
  assert.equal(
    (screen.getByRole('button', { name: 'Add to cart' }) as HTMLButtonElement).disabled,
    true,
  );
  assert.equal(
    (screen.getByRole('button', { name: 'Clear cart' }) as HTMLButtonElement).disabled,
    true,
  );
});

test('an invalid combination is blocked with an accessible disabled state', async () => {
  mockApi();
  await openReadyPage();

  await userEvent.click(screen.getByRole('button', { name: 'Size L' }));

  // Sage/L has no SKU: the option is disabled, so the invalid combination
  // can never be submitted; the accessible name explains why.
  const sage = screen.getByRole('button', {
    name: 'Colour Sage, unavailable with current selection',
  }) as HTMLButtonElement;
  assert.equal(sage.disabled, true);
  assert.ok(
    (screen.getByText(/Select a colour and size/).textContent ?? '').includes(
      'Select a colour and size',
    ),
  );
  assert.equal(
    (screen.getByRole('button', { name: 'Add to cart' }) as HTMLButtonElement).disabled,
    true,
  );
});

test('price and image follow the resolved SKU without stale UI', async () => {
  mockApi({ product: makeProduct({ 'graphite-m': 4500 }) });
  await openReadyPage();
  const gallery = screen.getByRole('img', {
    name: 'Aeris Everyday Tee',
  }) as HTMLImageElement;
  assert.ok(gallery.src.includes('tee-graphite.svg'));

  await selectVariant('Graphite', 'M');
  assert.ok((screen.getByText(/\$45\.00/).textContent ?? '').includes('$45.00'));

  await userEvent.click(screen.getByRole('button', { name: 'Colour Sand' }));
  assert.ok((screen.getByText(/\$39\.00/).textContent ?? '').includes('$39.00'));
  assert.ok(gallery.src.includes('tee-sand.svg'));
});

test('add-to-cart shows an accessible in-progress state while the request is pending', async () => {
  mockApi({ addDelayMs: 250 });
  await openReadyPage();
  await selectVariant('Graphite', 'M');

  fireEvent.click(screen.getByRole('button', { name: 'Add to cart' }));

  const pending = await screen.findByRole('button', { name: 'Adding…' });
  assert.equal((pending as HTMLButtonElement).disabled, true);
  assert.equal(pending.getAttribute('aria-busy'), 'true');
  await waitFor(() => assert.ok(screen.getByLabelText('Cart contains 1 items')));
});

test('a validation failure from the server is announced and the cart is unchanged', async () => {
  mockApi({
    addStatus: 400,
    addBody: {
      error: { code: 'E_VALIDATION', message: 'quantity must be an integer' },
    },
  });
  await openReadyPage();
  await selectVariant('Graphite', 'M');

  await userEvent.click(screen.getByRole('button', { name: 'Add to cart' }));

  assert.ok(
    ((await screen.findByRole('alert')).textContent ?? '').includes(
      'quantity must be an integer',
    ),
  );
  assert.ok(screen.getByLabelText('Cart contains 0 items'));
});

test('option buttons expose their pressed state to assistive technology', async () => {
  mockApi();
  await openReadyPage();

  const graphite = screen.getByRole('button', { name: 'Colour Graphite' });
  assert.equal(graphite.getAttribute('aria-pressed'), 'false');

  await userEvent.click(graphite);

  assert.equal(
    screen.getByRole('button', { name: 'Colour Graphite' }).getAttribute('aria-pressed'),
    'true',
  );
});
