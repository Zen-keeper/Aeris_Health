import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const css = readFileSync(new URL('../styles.css', import.meta.url), 'utf8');

test('layout is responsive: three columns collapse below 760px', () => {
  assert.ok(css.includes('grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr) minmax(0, 0.8fr)'));
  assert.ok(css.includes('@media (max-width: 760px)'));
  assert.ok(css.includes('.pdp { grid-template-columns: 1fr'));
});

test('focus is visible and interactive targets stay comfortable on phones', () => {
  assert.ok(css.includes(':focus-visible'));
  assert.ok(css.includes('outline: 3px solid #2b6cb0'));
  assert.ok(css.includes('.option-button { min-width: 56px; }'));
});
