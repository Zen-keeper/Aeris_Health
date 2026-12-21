import './setup-node';

import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';

import {
  ANALYTICS_EVENT_TYPE,
  resetAnalyticsSink,
  setAnalyticsSink,
  trackEvent,
  type AnalyticsEvent,
} from '../analytics';

afterEach(() => {
  resetAnalyticsSink();
});

test('trackEvent emits a typed view_item payload', () => {
  const events: AnalyticsEvent[] = [];
  setAnalyticsSink((event) => events.push(event));

  trackEvent('view_item', {
    currency: 'USD',
    value: 39,
    items: [{ item_id: 'graphite-xs', item_name: 'Graphite / XS', price: 39 }],
  });

  assert.equal(events.length, 1);
  const event = events[0];
  assert.equal(event.event, 'view_item');
  assert.ok(!Number.isNaN(Date.parse(event.timestamp)));
  if (event.event === 'view_item') {
    assert.equal(event.params.items[0].item_id, 'graphite-xs');
  }
});

test('the default sink dispatches an in-page event without a network request', () => {
  const originalFetch = globalThis.fetch;
  let fetched = false;
  globalThis.fetch = (async () => {
    fetched = true;
    return new Response('{}');
  }) as typeof fetch;
  const seen: AnalyticsEvent[] = [];
  const listener = (event: Event) => {
    seen.push((event as CustomEvent<AnalyticsEvent>).detail);
  };
  window.addEventListener(ANALYTICS_EVENT_TYPE, listener);
  try {
    trackEvent('add_to_cart', {
      currency: 'USD',
      value: 78,
      items: [{ item_id: 'graphite-xs', item_name: 'Graphite / XS', quantity: 2 }],
    });
    assert.equal(seen.length, 1);
    assert.equal(seen[0].event, 'add_to_cart');
    assert.equal(fetched, false);
  } finally {
    window.removeEventListener(ANALYTICS_EVENT_TYPE, listener);
    globalThis.fetch = originalFetch;
  }
});

test('analytics payloads contain only catalogue fields, never credentials or PII', () => {
  const events: AnalyticsEvent[] = [];
  setAnalyticsSink((event) => events.push(event));

  trackEvent('select_item', {
    currency: 'USD',
    item_list_id: 'aeris-tee-001',
    item_list_name: 'Aeris Everyday Tee',
    interaction_type: 'colour',
    items: [{ item_name: 'Aeris Everyday Tee', item_variant: 'Colour=graphite' }],
  });

  const serialized = JSON.stringify(events);
  for (const marker of ['Idempotency', 'token', 'password', 'email', 'authorization']) {
    assert.equal(serialized.toLowerCase().includes(marker.toLowerCase()), false);
  }
});
