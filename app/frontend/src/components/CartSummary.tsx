import { formatMoney } from '../domain';
import type { Cart } from '../types';

interface CartSummaryProps {
  cart: Cart;
  currency: string;
  clearing: boolean;
  onClear: () => void;
}

export function CartSummary({ cart, currency, clearing, onClear }: CartSummaryProps) {
  return (
    <aside className="cart-summary" aria-label="Cart summary">
      <h2>Cart ({cart.totalItemCount})</h2>
      {cart.items.length === 0 ? (
        <p className="muted">Your cart is empty.</p>
      ) : (
        <ul>
          {cart.items.map((item) => (
            <li key={item.skuId}>
              <span>{item.name}</span>
              <span>
                {item.quantity} × {formatMoney(item.unitPriceMinor, currency)}
              </span>
            </li>
          ))}
        </ul>
      )}
      <p className="subtotal">
        Subtotal <strong>{formatMoney(cart.subtotalMinor, currency)}</strong>
      </p>
      <button
        type="button"
        className="clear-button"
        onClick={onClear}
        disabled={cart.items.length === 0 || clearing}
        aria-busy={clearing}
      >
        {clearing ? 'Clearing…' : 'Clear cart'}
      </button>
    </aside>
  );
}
