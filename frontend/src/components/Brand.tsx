import { motion } from "motion/react";
import { softSpring } from "../lib/motion";

/** The eye mark on its emerald tile. Shared by the wordmark, the favicon and the design system. */
export function BrandMark({ className = "size-7" }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} fill="none" aria-hidden>
      <defs>
        <linearGradient id="brand-tile" x1="0" y1="0" x2="32" y2="32" gradientUnits="userSpaceOnUse">
          <stop stopColor="#10b981" />
          <stop offset="1" stopColor="#047857" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="9" fill="url(#brand-tile)" />
      <path
        d="M6.5 16c2.9-5 6-7.3 9.5-7.3s6.6 2.3 9.5 7.3c-2.9 5-6 7.3-9.5 7.3S9.4 21 6.5 16Z"
        stroke="#fff"
        strokeWidth="1.9"
      />
      <circle cx="16" cy="16" r="3.1" fill="#fff" />
    </svg>
  );
}

/** The wordmark. It shares a layoutId between the landing bar and the run header, so it travels between them. */
export function Brand({ onClick }: { onClick?: () => void }) {
  const mark = (
    <>
      <BrandMark />
      <span className="text-[0.9375rem] font-semibold tracking-tight text-ink">RepoSentinel</span>
    </>
  );
  return (
    <motion.div layoutId="brand" layout transition={softSpring} className="w-fit">
      {onClick ? (
        <button
          type="button"
          onClick={onClick}
          aria-label="RepoSentinel, start a new audit"
          className="flex items-center gap-2.5 rounded-lg"
        >
          {mark}
        </button>
      ) : (
        <span className="flex items-center gap-2.5">{mark}</span>
      )}
    </motion.div>
  );
}
