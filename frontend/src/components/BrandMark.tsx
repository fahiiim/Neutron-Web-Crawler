/** Neutron's mark: a nucleus and the neutron leaving it. */
export function BrandMark({ className = "brand-mark" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true">
      <circle cx="10" cy="14" r="9" fill="currentColor" />
      <circle cx="20.5" cy="3.5" r="3" fill="var(--pastel)" />
    </svg>
  );
}
