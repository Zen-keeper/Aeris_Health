/** Wire types mirroring the FastAPI contract in app/README.md. */

export interface OptionValue {
  value: string;
  label: string;
}

export interface OptionDimension {
  id: string;
  name: string;
  values: OptionValue[];
}

export interface Sku {
  id: string;
  sku: string;
  name: string;
  optionValues: Record<string, string>;
  priceMinor: number;
  availableQuantity: number;
  image: string;
}

export interface Product {
  id: string;
  name: string;
  description: string;
  currency: string;
  options: OptionDimension[];
  skus: Sku[];
}

export interface CartItem {
  skuId: string;
  quantity: number;
  unitPriceMinor: number;
  lineTotalMinor: number;
  name: string;
  image: string;
}

export interface Cart {
  items: CartItem[];
  totalItemCount: number;
  subtotalMinor: number;
}

export interface AddToCartResponse {
  item: CartItem;
  cart: Cart;
  remainingStock: number;
  quantityAdded: number;
  replayed: boolean;
}

export interface ClearCartResponse {
  cart: Cart;
  restoredItemCount: number;
}

export interface ErrorEnvelope {
  error: {
    code: string;
    message: string;
    details?: Record<string, unknown>;
  };
}

export const EMPTY_CART: Cart = { items: [], totalItemCount: 0, subtotalMinor: 0 };
