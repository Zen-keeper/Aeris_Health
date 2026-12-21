interface AddToCartButtonProps {
  canAdd: boolean;
  adding: boolean;
  onClick: () => void;
}

export function AddToCartButton({ canAdd, adding, onClick }: AddToCartButtonProps) {
  return (
    <button
      type="button"
      className="add-button"
      onClick={onClick}
      disabled={!canAdd || adding}
      aria-busy={adding}
    >
      {adding ? 'Adding…' : 'Add to cart'}
    </button>
  );
}
