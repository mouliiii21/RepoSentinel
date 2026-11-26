import { ArrowRight, MessageCircleQuestion } from "lucide-react";
import { motion } from "motion/react";
import { useState } from "react";
import { press, spring } from "../lib/motion";

interface Props {
  question: string;
  onAnswer: (answer: string) => void;
}

/** The agent's question. An answer starts a new run with the goal made clearer. */
export function ClarificationCard({ question, onAnswer }: Props) {
  const [answer, setAnswer] = useState("");
  return (
    <motion.form
      initial={{ opacity: 0, y: 14 }}
      animate={{ opacity: 1, y: 0 }}
      transition={spring}
      onSubmit={(event) => {
        event.preventDefault();
        if (answer.trim()) onAnswer(answer.trim());
      }}
      className="mt-4 rounded-2xl border border-accent/30 bg-accent-soft p-5"
    >
      <label htmlFor="answer" className="flex gap-3 text-sm leading-relaxed text-ink">
        <MessageCircleQuestion className="mt-0.5 size-4 shrink-0 text-accent" aria-hidden />
        {question}
      </label>
      <div className="mt-4 flex gap-2">
        <input
          id="answer"
          autoFocus
          value={answer}
          maxLength={500}
          onChange={(event) => setAnswer(event.target.value)}
          placeholder="https://github.com/owner/repo"
          className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink placeholder:text-faint"
        />
        <motion.button
          type="submit"
          whileTap={press}
          disabled={!answer.trim()}
          className="flex items-center gap-1.5 rounded-lg bg-accent px-3.5 text-sm font-semibold text-white disabled:opacity-35"
        >
          Answer
          <ArrowRight className="size-4" aria-hidden />
        </motion.button>
      </div>
    </motion.form>
  );
}
