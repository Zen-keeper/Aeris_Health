import type { Product, Sku } from '../types';

/** Mirrors the seeded backend fixture; Sage/L is absent and Graphite/L is empty. */
export function makeProduct(priceById: Record<string, number> = {}): Product {
  const colours = ['graphite', 'sand', 'sage'] as const;
  const sizes = ['xs', 's', 'm', 'l'] as const;
  const stock: Record<string, number> = {
    'graphite-l': 0,
    'sand-m': 1,
  };

  const skus: Sku[] = [];
  for (const colour of colours) {
    for (const size of sizes) {
      if (colour === 'sage' && size === 'l') continue;
      const id = `${colour}-${size}`;
      const label = colour[0].toUpperCase() + colour.slice(1);
      skus.push({
        id,
        sku: `AES-TE-${id}`,
        name: `${label} / ${size.toUpperCase()}`,
        optionValues: { colour, size },
        priceMinor: priceById[id] ?? 3900,
        availableQuantity: stock[id] ?? 5,
        image: `/images/tee-${colour}.svg`,
      });
    }
  }

  return {
    id: 'aeris-tee-001',
    name: 'Aeris Everyday Tee',
    description: 'A mid-weight everyday tee in three washed colours.',
    currency: 'USD',
    options: [
      {
        id: 'colour',
        name: 'Colour',
        values: colours.map((value) => ({ value, label: value[0].toUpperCase() + value.slice(1) })),
      },
      {
        id: 'size',
        name: 'Size',
        values: sizes.map((value) => ({ value, label: value.toUpperCase() })),
      },
    ],
    skus,
  };
}
