export const PAGE_SIZE = 20;

interface Props {
  total: number;
  offset: number;
  onChange: (offset: number) => void;
}

export default function Pager({ total, offset, onChange }: Props) {
  if (total <= PAGE_SIZE) return null;
  const last = Math.min(offset + PAGE_SIZE, total);
  return (
    <nav className="flex items-center gap-3 text-sm" aria-label="Pagination">
      <button
        className="underline disabled:opacity-40"
        disabled={offset === 0}
        onClick={() => onChange(Math.max(0, offset - PAGE_SIZE))}
      >
        Previous
      </button>
      <span>
        {offset + 1}-{last} of {total}
      </span>
      <button
        className="underline disabled:opacity-40"
        disabled={last >= total}
        onClick={() => onChange(offset + PAGE_SIZE)}
      >
        Next
      </button>
    </nav>
  );
}