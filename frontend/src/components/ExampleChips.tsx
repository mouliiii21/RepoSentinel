import { motion } from "motion/react";
import { item, lift, list, press } from "../lib/motion";

const EXAMPLES = [
  {
    label: "A Python library",
    goal: "Audit https://github.com/pallets/itsdangerous for code quality and security issues and suggest the top fixes.",
  },
  {
    label: "A TypeScript library",
    goal: "Audit https://github.com/sindresorhus/ky for code quality, hardcoded secrets and risky dependencies.",
  },
  {
    label: "One folder of Django",
    goal: "Find security problems in the django/utils folder of https://github.com/django/django.",
  },
  {
    label: "A vague goal",
    goal: "Audit my project for bugs.",
  },
];

export function ExampleChips({ onPick }: { onPick: (goal: string) => void }) {
  return (
    <motion.ul
      variants={list}
      initial="hidden"
      animate="show"
      className="flex flex-wrap justify-center gap-2"
      aria-label="Example goals"
    >
      {EXAMPLES.map(({ label, goal }) => (
        <motion.li key={label} variants={item}>
          <motion.button
            type="button"
            whileHover={lift}
            whileTap={press}
            onClick={() => onPick(goal)}
            className="rounded-full border border-line bg-subtle px-3.5 py-1.5 text-[0.8125rem] text-ink-2 transition-colors hover:border-line-strong hover:text-ink"
          >
            {label}
          </motion.button>
        </motion.li>
      ))}
    </motion.ul>
  );
}
