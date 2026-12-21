import { isValuePossible } from '../domain';
import type { Product } from '../types';

interface OptionSelectorProps {
  product: Product;
  selection: Record<string, string>;
  onSelect: (dimensionId: string, value: string) => void;
}

/** Renders every option dimension; impossible values are disabled, not hidden. */
export function OptionSelector({ product, selection, onSelect }: OptionSelectorProps) {
  return (
    <div className="options">
      {product.options.map((option) => (
        <fieldset className="option-group" key={option.id}>
          <legend>{option.name}</legend>
          <div className="option-values">
            {option.values.map((value) => {
              const selected = selection[option.id] === value.value;
              const possible = isValuePossible(product, option.id, value.value, selection);
              const suffix = possible ? '' : ', unavailable with current selection';
              return (
                <button
                  type="button"
                  key={value.value}
                  className={`option-button${selected ? ' selected' : ''}`}
                  aria-pressed={selected}
                  disabled={!possible && !selected}
                  aria-label={`${option.name} ${value.label}${suffix}`}
                  onClick={() => onSelect(option.id, value.value)}
                >
                  {value.label}
                </button>
              );
            })}
          </div>
        </fieldset>
      ))}
    </div>
  );
}
