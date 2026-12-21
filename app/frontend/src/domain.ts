/** Pure variant-resolution logic. No React, no HTTP — directly unit-testable. */

import type { Product, Sku } from './types';

export type SkuResolution =
  | { kind: 'unavailable' }
  | { kind: 'out_of_stock'; sku: Sku }
  | { kind: 'available'; sku: Sku };

/** Resolve a full selection to exactly one SKU, or report why it cannot be bought. */
export function resolveSku(
  product: Product,
  selection: Record<string, string>,
): SkuResolution {
  const sku = product.skus.find((item) =>
    product.options.every(
      (option) => item.optionValues[option.id] === selection[option.id],
    ),
  );
  if (!sku) return { kind: 'unavailable' };
  if (sku.availableQuantity <= 0) return { kind: 'out_of_stock', sku };
  return { kind: 'available', sku };
}

/**
 * Whether an option value can still lead to a real SKU given the other current
 * selections. Used to disable impossible combinations before they are chosen.
 */
export function isValuePossible(
  product: Product,
  dimensionId: string,
  value: string,
  selection: Record<string, string>,
): boolean {
  const candidate = { ...selection, [dimensionId]: value };
  return product.skus.some((sku) =>
    Object.entries(candidate).every(([key, chosen]) => sku.optionValues[key] === chosen),
  );
}

/** Keep the quantity inside 1..stock after the selected SKU changes. */
export function clampQuantity(quantity: number, stock: number): number {
  if (!Number.isFinite(quantity)) return 1;
  const upper = Math.max(1, Math.floor(stock));
  return Math.min(Math.max(Math.floor(quantity), 1), upper);
}

/** Stable, non-identifying catalogue label for analytics (e.g. "Colour=graphite, Size=M"). */
export function variantLabel(
  product: Product,
  values: Record<string, string>,
): string {
  return product.options
    .map((option) => (values[option.id] ? `${option.name}=${values[option.id]}` : option.name))
    .join(', ');
}

export function formatMoney(minor: number, currency: string): string {
  return new Intl.NumberFormat('en-US', { style: 'currency', currency }).format(minor / 100);
}
