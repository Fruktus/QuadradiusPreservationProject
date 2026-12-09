import { Permanent_Marker } from 'next/font/google';
import type { ReactNode } from 'react';

const marker = Permanent_Marker({ weight: '400', subsets: ['latin'] });

// Torn paper: all four edges are ragged. Seeded, so the server and the browser draw the same shape
const rng = (() => {
  let a = 0x51ed;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
})();

const tearPolygon = (() => {
  const steps = (n: number) => Array.from({ length: n + 1 }, (_, i) => (i / n) * 100);
  const top = steps(26).map((x) => `${x.toFixed(1)}% ${(rng() * 4).toFixed(1)}px`);
  const right = steps(4).slice(1, -1).map((y) => `calc(100% - ${(rng() * 3).toFixed(1)}px) ${y.toFixed(1)}%`);
  const bottom = steps(26).reverse().map((x) => `${x.toFixed(1)}% calc(100% - ${(rng() * 4).toFixed(1)}px)`);
  const left = steps(4).reverse().slice(1, -1).map((y) => `${(rng() * 3).toFixed(1)}px ${y.toFixed(1)}%`);
  return `polygon(${[...top, ...right, ...bottom, ...left].join(', ')})`;
})();

type TapeProps = {
  children: ReactNode;
  // Placement and tilt are the caller's job, e.g. "absolute -bottom-3 -right-3 -rotate-[8deg]".
  className?: string;
};

export default function Tape({ children, className = '' }: TapeProps) {
  return (
    <div className={`pointer-events-none ${className}`}>
      <div className="px-4 py-1.5 sm:px-5 sm:py-2" style={{ clipPath: tearPolygon, background: '#b8ae86' }}>
        <span
          className={`${marker.className} inline-block rotate-1 whitespace-nowrap text-base leading-tight text-[#262214] sm:text-lg`}
        >
          {children}
        </span>
      </div>
    </div>
  );
}
