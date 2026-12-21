import assert from 'node:assert/strict';
import test from 'node:test';

import { clampQuantity, formatMoney, isValuePossible, resolveSku } from '../domain';
import { makeProduct } from './fixtures';

const product = makeProduct();

test('variant resolution finds a complete combination', () => {
  const result = resolveSku(product, { colour: 'graphite', size: 'm' });
  assert.equal(result.kind, 'available');
  if (result.kind === 'available') assert.equal(result.sku.id, 'graphite-m');
});

test('out-of-stock and impossible combinations are reported distinctly', () => {
  assert.equal(resolveSku(product, { colour: 'graphite', size: 'l' }).kind, 'out_of_stock');
  assert.equal(resolveSku(product, { colour: 'sage', size: 'l' }).kind, 'unavailable');
  assert.equal(resolveSku(product, { colour: 'graphite' }).kind, 'unavailable');
});

test('an impossible size is disabled once the conflicting colour is chosen', () => {
  assert.equal(isValuePossible(product, 'size', 'l', { colour: 'sage' }), false);
  assert.equal(isValuePossible(product, 'size', 'l', { colour: 'graphite' }), true);
});

test('quantity is clamped to 1..stock and handles invalid input', () => {
  assert.equal(clampQuantity(0, 5), 1);
  assert.equal(clampQuantity(99, 3), 3);
  assert.equal(clampQuantity(2.9, 5), 2);
  assert.equal(clampQuantity(Number.NaN, 5), 1);
});

test('money is formatted from integer minor units', () => {
  assert.equal(formatMoney(3900, 'USD'), '$39.00');
});
