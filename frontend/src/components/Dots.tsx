// A 5x5 dot matrix. One grid; the order the dots light in says which work is going on.
const ORDER = {
  sweep: (x: number) => x,
  ring: (x: number, y: number) => Math.abs(x - 2) + Math.abs(y - 2),
  diagonal: (x: number, y: number) => (x + y) % 5,
};
export function Dots({ order }: { order: keyof typeof ORDER }) {
  return (
    <span className="dots" aria-hidden="true">
      {Array.from({ length: 25 }, (_, i) => <i key={i} style={{ animationDelay: `${ORDER[order](i % 5, Math.floor(i / 5)) * 0.12}s` }} />)}
    </span>
  );
}
