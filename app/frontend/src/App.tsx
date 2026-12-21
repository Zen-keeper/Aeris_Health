import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import {
  addToCart,
  ApiError,
  clearCart,
  fetchCart,
  fetchProduct,
  newIdempotencyKey,
} from './api';
import { trackEvent } from './analytics';
import { clampQuantity, formatMoney, resolveSku, variantLabel } from './domain';
import type { Cart, Product } from './types';
import { EMPTY_CART } from './types';
import { AddToCartButton } from './components/AddToCartButton';
import { CartSummary } from './components/CartSummary';
import { Feedback, type FeedbackMessage } from './components/Feedback';
import { OptionSelector } from './components/OptionSelector';
import { ProductGallery } from './components/ProductGallery';
import { QuantityControl } from './components/QuantityControl';

const PRODUCT_ID = 'aeris-tee-001';

type LoadState = 'loading' | 'ready' | 'error';

export default function App() {
  const [product, setProduct] = useState<Product | null>(null);
  const [cart, setCart] = useState<Cart>(EMPTY_CART);
  const [loadState, setLoadState] = useState<LoadState>('loading');
  const [loadError, setLoadError] = useState('');
  const [selection, setSelection] = useState<Record<string, string>>({});
  const [quantity, setQuantity] = useState(1);
  const [adding, setAdding] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [feedback, setFeedback] = useState<FeedbackMessage | null>(null);

  // A guard ref (not just disabled UI) makes double-submission impossible even
  // if two click events fire before React re-renders.
  const inFlight = useRef(false);
  const clearInFlight = useRef(false);
  const keyRef = useRef<string | null>(null);
  const productController = useRef<AbortController | null>(null);
  const viewedRef = useRef(false);
  const reportedAddRef = useRef<string | null>(null);

  const loadProduct = useCallback(async (silent = false) => {
    productController.current?.abort();
    const controller = new AbortController();
    productController.current = controller;
    if (!silent) setLoadState('loading');
    try {
      const data = await fetchProduct(PRODUCT_ID, controller.signal);
      if (controller.signal.aborted) return;
      setProduct(data);
      setLoadState('ready');
      setLoadError('');
      // One view per mounted page; silent refetches after a mutation are not views.
      if (!viewedRef.current && data.skus.length > 0) {
        viewedRef.current = true;
        const representative = data.skus[0];
        trackEvent('view_item', {
          currency: data.currency,
          value: representative.priceMinor / 100,
          items: [
            {
              item_id: representative.id,
              item_name: data.name,
              item_variant: variantLabel(data, representative.optionValues),
              price: representative.priceMinor / 100,
            },
          ],
        });
      }
    } catch (error) {
      if (controller.signal.aborted) return;
      setLoadError(error instanceof Error ? error.message : 'Unable to load product');
      setLoadState('error');
    }
  }, []);

  const loadCart = useCallback(async () => {
    try {
      setCart(await fetchCart());
    } catch {
      // Keep the last known cart; a failed refresh must not fabricate an empty one.
    }
  }, []);

  useEffect(() => {
    void loadProduct();
    void loadCart();
    return () => productController.current?.abort();
  }, [loadProduct, loadCart]);

  const resolution = useMemo(
    () => (product ? resolveSku(product, selection) : null),
    [product, selection],
  );
  const stock =
    resolution && resolution.kind !== 'unavailable' ? resolution.sku.availableQuantity : 0;
  // Derive the effective value during render so a refetched stock change is
  // reflected immediately, before the state-syncing effect below runs.
  const safeQuantity = clampQuantity(quantity, stock);

  // Re-clamp after a refetch changes stock, so the cart never sends an invalid quantity.
  useEffect(() => {
    setQuantity((current) => clampQuantity(current, stock));
  }, [stock]);

  const selectionComplete = Boolean(
    product && product.options.every((option) => selection[option.id]),
  );

  const handleSelect = (dimensionId: string, value: string) => {
    if (selection[dimensionId] === value) return;
    const next = { ...selection, [dimensionId]: value };
    setSelection(next);
    setFeedback(null);
    const nextStock = product ? resolveSku(product, next) : null;
    const available =
      nextStock && nextStock.kind !== 'unavailable' ? nextStock.sku.availableQuantity : 0;
    setQuantity((current) => clampQuantity(current, available));

    // Variant selection is a catalogue interaction, not a purchase signal.
    if (product) {
      const sku = nextStock && nextStock.kind !== 'unavailable' ? nextStock.sku : null;
      trackEvent('select_item', {
        currency: product.currency,
        item_list_id: product.id,
        item_list_name: product.name,
        interaction_type: dimensionId,
        items: [
          {
            ...(sku ? { item_id: sku.id, price: sku.priceMinor / 100 } : {}),
            item_name: product.name,
            item_variant: variantLabel(product, sku ? sku.optionValues : next),
          },
        ],
      });
    }
  };

  const handleAdd = async () => {
    if (inFlight.current || clearInFlight.current) return;
    if (!resolution || resolution.kind !== 'available') return;
    inFlight.current = true;
    setAdding(true);
    setFeedback(null);
    keyRef.current ??= newIdempotencyKey();
    try {
      const intentKey = keyRef.current;
      const result = await addToCart(resolution.sku.id, safeQuantity, intentKey);
      setCart(result.cart);
      // Report once per add intent. A lost response retried with the same key
      // still produces exactly one event; a duplicate click never produces two.
      if (intentKey && reportedAddRef.current !== intentKey && product) {
        reportedAddRef.current = intentKey;
        trackEvent('add_to_cart', {
          currency: product?.currency ?? 'USD',
          value: (resolution.sku.priceMinor * safeQuantity) / 100,
          items: [
            {
              item_id: resolution.sku.id,
              item_name: resolution.sku.name,
              item_variant: variantLabel(product, resolution.sku.optionValues),
              price: resolution.sku.priceMinor / 100,
              quantity: safeQuantity,
            },
          ],
        });
      }
      // A new user action gets a new key; a retry of this action keeps the key.
      keyRef.current = null;
      setFeedback({
        kind: 'success',
        text: `Added ${safeQuantity} × ${resolution.sku.name} to your cart.`,
      });
      // Recover from newer stock or a stale cart without a full page refresh.
      await Promise.all([loadProduct(true), loadCart()]);
    } catch (error) {
      const failure = error instanceof ApiError ? error : null;
      setFeedback({
        kind: 'error',
        text: failure?.message ?? 'Could not add to cart. Please try again.',
      });
      if (failure?.code === 'E_INSUFFICIENT_STOCK' || (failure?.status ?? 0) >= 500) {
        void loadProduct(true);
      }
    } finally {
      inFlight.current = false;
      setAdding(false);
    }
  };

  const handleClear = async () => {
    if (clearInFlight.current || inFlight.current || cart.totalItemCount === 0) return;
    clearInFlight.current = true;
    setClearing(true);
    setFeedback(null);
    try {
      const result = await clearCart();
      setCart(result.cart);
      setFeedback({
        kind: 'success',
        text: `Cart cleared. ${result.restoredItemCount} item(s) returned to stock.`,
      });
      // Stock may have been returned for a previously unavailable SKU.
      await Promise.all([loadProduct(true), loadCart()]);
    } catch (error) {
      const failure = error instanceof ApiError ? error : null;
      setFeedback({
        kind: 'error',
        text: failure?.message ?? 'Could not clear the cart. Please try again.',
      });
      // Reconcile with the server instead of trusting a failed local mutation.
      void loadCart();
      void loadProduct(true);
    } finally {
      clearInFlight.current = false;
      setClearing(false);
    }
  };

  const currency = product?.currency ?? 'USD';
  const image =
    resolution && resolution.kind !== 'unavailable'
      ? resolution.sku.image
      : (product?.skus[0]?.image ?? '');

  return (
    <div className="page">
      <header className="topbar">
        <span className="brand">Aeris</span>
        <span className="cart-count" aria-label={`Cart contains ${cart.totalItemCount} items`}>
          Cart ({cart.totalItemCount})
        </span>
      </header>

      <main>
        {loadState === 'loading' && (
          <div className="state-panel" role="status">
            Loading product…
          </div>
        )}

        {loadState === 'error' && (
          <div className="state-panel" role="alert">
            <p>{loadError}</p>
            <button type="button" onClick={() => void loadProduct()}>
              Retry
            </button>
          </div>
        )}

        {loadState === 'ready' && product && (
          <div className="pdp">
            <div className="media">
              <ProductGallery image={image} name={product.name} />
            </div>

            <div className="details">
              <h1>{product.name}</h1>
              <p className="description">{product.description}</p>

              <OptionSelector product={product} selection={selection} onSelect={handleSelect} />

              <div className="selection-status" aria-live="polite">
                {!resolution || !selectionComplete ? (
                  <p>Select a colour and size to see price and availability.</p>
                ) : resolution.kind === 'unavailable' ? (
                  <p className="unavailable">That combination is not available.</p>
                ) : resolution.kind === 'out_of_stock' ? (
                  <p className="unavailable">
                    {formatMoney(resolution.sku.priceMinor, currency)} — Out of stock
                  </p>
                ) : (
                  <p className="in-stock">
                    <strong>{formatMoney(resolution.sku.priceMinor, currency)}</strong> — In
                    stock ({resolution.sku.availableQuantity} available)
                  </p>
                )}
              </div>

              <QuantityControl
                quantity={safeQuantity}
                stock={stock}
                onChange={setQuantity}
              />
              <AddToCartButton
                canAdd={resolution?.kind === 'available'}
                adding={adding}
                onClick={() => void handleAdd()}
              />
              <Feedback feedback={feedback} />
            </div>

            <CartSummary
              cart={cart}
              currency={currency}
              clearing={clearing}
              onClear={() => void handleClear()}
            />
          </div>
        )}
      </main>
    </div>
  );
}
