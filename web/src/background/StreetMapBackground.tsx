import { useEffect, useRef } from "react";
import { mountStreetMap } from "./renderer";

/** Fixed, decorative GPS street map behind the page. Redraws only on scroll/resize. */
export function StreetMapBackground() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => (ref.current ? mountStreetMap(ref.current) : undefined), []);
  return (
    <canvas
      ref={ref}
      aria-hidden="true"
      data-testid="street-map"
      className="pointer-events-none fixed inset-0 z-0 h-full w-full"
    />
  );
}
