/** Shared motion presets. Springs for layout and entrances, short tweens for fades. */

import type { Transition, Variants } from "motion/react";

export const spring: Transition = { type: "spring", stiffness: 360, damping: 32 };
export const softSpring: Transition = { type: "spring", stiffness: 300, damping: 34 };
export const fade: Transition = { duration: 0.18, ease: "easeOut" };

/** A list whose children arrive one after the other. */
export const list: Variants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.05 } },
};

export const item: Variants = {
  hidden: { opacity: 0, y: 10 },
  show: { opacity: 1, y: 0, transition: spring },
  exit: { opacity: 0, y: -6, transition: fade },
};

/** Delay for a child of a long list, capped so that the whole list never takes over 400ms. */
export const staggerDelay = (index: number) => Math.min(index * 0.05, 0.3);

export const press = { scale: 0.97 };
export const lift = { y: -2 };
