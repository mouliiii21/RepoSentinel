import { Check, ChevronDown, Zap } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { fade, spring } from "../lib/motion";
import type { FaultInfo } from "../types/events";

interface Props {
  faults: FaultInfo[];
  value: string | null;
  onChange: (mode: string | null) => void;
}

/** A listbox for choosing which failure to inject, with each one explained. */
export function FaultSelector({ faults, value, onChange }: Props) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const id = useId();
  const options: { mode: string | null; description: string }[] = [
    { mode: null, description: "Run the audit without interference." },
    ...faults,
  ];
  const selected = options.findIndex((option) => option.mode === value);

  useEffect(() => {
    if (!open) return;
    const close = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    window.addEventListener("pointerdown", close);
    return () => window.removeEventListener("pointerdown", close);
  }, [open]);

  const show = () => {
    setActive(Math.max(selected, 0));
    setOpen(true);
  };
  const choose = (index: number) => {
    onChange(options[index]?.mode ?? null);
    setOpen(false);
  };
  const onKeyDown = (event: KeyboardEvent) => {
    const move = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (event.key === "Escape" && open) setOpen(false);
    else if (move && !open) show();
    else if (move) setActive((active + move + options.length) % options.length);
    else if (open && (event.key === "Enter" || event.key === " ")) choose(active);
    else return;
    event.preventDefault();
  };

  return (
    <div ref={root} className="relative">
      <p id={`${id}-label`} className="label mb-2">
        Inject a failure
      </p>
      <button
        type="button"
        role="combobox"
        aria-expanded={open}
        aria-controls={`${id}-list`}
        aria-labelledby={`${id}-label`}
        aria-activedescendant={open ? `${id}-${active}` : undefined}
        onClick={() => (open ? setOpen(false) : show())}
        onKeyDown={onKeyDown}
        className="flex w-full items-center gap-2.5 rounded-lg border border-line bg-subtle px-3 py-2.5 text-left text-sm transition-colors hover:border-line-strong"
      >
        <Zap className={`size-4 ${value ? "text-medium" : "text-faint"}`} aria-hidden />
        <span className={value ? "font-mono text-[0.8125rem] text-ink" : "text-ink-2"}>
          {value ?? "None"}
        </span>
        <motion.span animate={{ rotate: open ? 180 : 0 }} transition={spring} className="ml-auto">
          <ChevronDown className="size-4 text-muted" aria-hidden />
        </motion.span>
      </button>
      <AnimatePresence>
        {open && (
          <motion.ul
            id={`${id}-list`}
            role="listbox"
            aria-labelledby={`${id}-label`}
            initial={{ opacity: 0, y: -6, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1, transition: spring }}
            exit={{ opacity: 0, y: -4, transition: fade }}
            className="absolute inset-x-0 top-full z-20 mt-2 max-h-60 origin-top overflow-y-auto rounded-xl border border-line bg-surface p-1.5 shadow-float"
          >
            {options.map((option, index) => (
              <li
                key={option.mode ?? "none"}
                id={`${id}-${index}`}
                role="option"
                aria-selected={index === selected}
                onPointerEnter={() => setActive(index)}
                onClick={() => choose(index)}
                className={`flex cursor-pointer gap-3 rounded-lg px-3 py-2 ${
                  index === active ? "bg-subtle" : ""
                }`}
              >
                <Check
                  className={`mt-0.5 size-4 shrink-0 text-accent ${index === selected ? "" : "invisible"}`}
                  aria-hidden
                />
                <span>
                  <span className="block font-mono text-[0.8125rem] text-ink">
                    {option.mode ?? "none"}
                  </span>
                  <span className="block text-xs leading-relaxed text-muted">
                    {option.description}
                  </span>
                </span>
              </li>
            ))}
          </motion.ul>
        )}
      </AnimatePresence>
    </div>
  );
}
