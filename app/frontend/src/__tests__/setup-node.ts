/** Minimal DOM environment for Node's built-in test runner. */

import { JSDOM } from 'jsdom';

const dom = new JSDOM('<!doctype html><html><body></body></html>', {
  url: 'http://localhost/',
  pretendToBeVisual: true,
});

const { window } = dom;

Object.assign(globalThis, {
  window,
  document: window.document,
  HTMLElement: window.HTMLElement,
  Element: window.Element,
  Node: window.Node,
  Event: window.Event,
  CustomEvent: window.CustomEvent,
  MouseEvent: window.MouseEvent,
  KeyboardEvent: window.KeyboardEvent,
  getComputedStyle: window.getComputedStyle.bind(window),
  requestAnimationFrame: (callback: FrameRequestCallback) =>
    window.setTimeout(() => callback(Date.now()), 0),
  cancelAnimationFrame: (id: number) => window.clearTimeout(id),
  IS_REACT_ACT_ENVIRONMENT: true,
});

// Node 22 exposes a read-only navigator global; replace it explicitly.
Object.defineProperty(globalThis, 'navigator', {
  value: window.navigator,
  configurable: true,
});
