import { animate, useReducedMotion } from "motion/react";
import { useEffect, useRef } from "react";

/** A number that counts up to its value. It writes to the DOM directly and never re-renders. */
export function AnimatedCounter({ value }: { value: number }) {
  const element = useRef<HTMLSpanElement>(null);
  const shown = useRef(0);
  const reduced = useReducedMotion();

  useEffect(() => {
    const write = (current: number) => {
      shown.current = current;
      if (element.current) element.current.textContent = Math.round(current).toLocaleString("en");
    };
    if (reduced) {
      write(value);
      return;
    }
    const controls = animate(shown.current, value, {
      duration: 0.5,
      ease: "easeOut",
      onUpdate: write,
    });
    return () => controls.stop();
  }, [value, reduced]);

  return <span ref={element} className="tabular-nums" aria-label={String(value)} />;
}
