import { useEffect, useRef, useState } from 'react';

import { clampQuantity } from '../domain';

interface QuantityControlProps {
  quantity: number;
  stock: number;
  onChange: (quantity: number) => void;
}

interface Warning {
  text: string;
  sequence: number;
}

const WARNING_DURATION_MS = 2000;

export function QuantityControl({ quantity, stock, onChange }: QuantityControlProps) {
  const max = Math.max(stock, 1);
  const disabled = stock === 0;
  // The text draft is local: clamping is reported immediately and must survive
  // the parent re-render caused by onChange.
  const [draft, setDraft] = useState(String(quantity));
  const [warning, setWarning] = useState<Warning | null>(null);
  const warningSequence = useRef(0);

  // A sequence number restarts the timer even when two consecutive violations
  // produce the same message (e.g. 999 then 888).
  const showWarning = (text: string) => {
    warningSequence.current += 1;
    setWarning({ text, sequence: warningSequence.current });
  };
  const clearWarning = () => setWarning(null);

  useEffect(() => {
    if (!warning) return;
    const timer = window.setTimeout(clearWarning, WARNING_DURATION_MS);
    return () => window.clearTimeout(timer);
  }, [warning?.sequence]);

  // Re-synchronise only when the selected SKU/stock changes, not when our own
  // clamp callback updates the quantity prop.
  useEffect(() => {
    setDraft(String(quantity));
    clearWarning();
    // quantity is deliberately excluded: it already equals draft after typing.
  }, [stock]); // eslint-disable-line react-hooks/exhaustive-deps

  const handleChange = (raw: string) => {
    const digits = raw.replace(/\D/g, '');
    const hasNonDigit = digits.length !== raw.length;
    if (!digits) {
      setDraft('');
      if (raw) showWarning('Only digits are allowed');
      else clearWarning();
      return;
    }
    const parsed = Number(digits);
    if (!Number.isFinite(parsed) || parsed > max) {
      // Keep the clamped value visible; only the warning is transient.
      setDraft(String(max));
      showWarning(`Maximum ${max} available`);
      onChange(max);
      return;
    }
    if (parsed < 1) {
      setDraft('1');
      showWarning('Minimum 1');
      onChange(1);
      return;
    }
    setDraft(digits);
    if (hasNonDigit) showWarning('Only digits are allowed');
    else clearWarning();
    onChange(parsed);
  };

  return (
    <div className={`quantity-control${warning ? ' invalid' : ''}`}>
      <label htmlFor="quantity">Quantity</label>
      <input
        id="quantity"
        type="text"
        inputMode="numeric"
        pattern="[0-9]*"
        autoComplete="off"
        value={draft}
        disabled={disabled}
        aria-invalid={warning ? true : undefined}
        aria-describedby={warning ? 'quantity-hint quantity-warning' : 'quantity-hint'}
        onChange={(event) => handleChange(event.target.value)}
        onBlur={() => {
          if (!draft) {
            setDraft(String(quantity));
            clearWarning();
            return;
          }
          setDraft(String(clampQuantity(Number(draft), stock)));
        }}
      />
      <span id="quantity-hint" className="quantity-hint">
        {disabled ? 'None available' : `Max ${stock}`}
      </span>
      {warning && (
        <p id="quantity-warning" className="quantity-warning" role="alert">
          {warning.text}
        </p>
      )}
    </div>
  );
}
