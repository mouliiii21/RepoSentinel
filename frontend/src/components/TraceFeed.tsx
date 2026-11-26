import { ArrowDown } from "lucide-react";
import { AnimatePresence, LayoutGroup, motion, useReducedMotion } from "motion/react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { fade, press, spring } from "../lib/motion";
import { isLive, type FeedItem, type RunPhase } from "../state/runReducer";
import { EventCard } from "./EventCard";
import { ToolCallCard } from "./ToolCallCard";

const NEAR_BOTTOM_PX = 96;

interface Props {
  feed: FeedItem[];
  phase: RunPhase;
  /** Shown after the last card, for example a clarification question. */
  children?: ReactNode;
}

/** The live trace. It follows new events until the reader scrolls up to look at an older one. */
export function TraceFeed({ feed, phase, children }: Props) {
  const scroller = useRef<HTMLDivElement>(null);
  const [following, setFollowing] = useState(true);
  const reduced = useReducedMotion();

  const jump = useCallback(
    (smooth: boolean) => {
      const element = scroller.current;
      element?.scrollTo({
        top: element.scrollHeight,
        behavior: smooth && !reduced ? "smooth" : "instant",
      });
    },
    [reduced],
  );

  useEffect(() => {
    if (following) jump(true);
  }, [feed, children, following, jump]);

  const onScroll = () => {
    const element = scroller.current;
    if (!element) return;
    const distance = element.scrollHeight - element.scrollTop - element.clientHeight;
    if (distance < NEAR_BOTTOM_PX) setFollowing(true);
  };
  // Only the reader's own input stops the feed from following. Reacting to every scroll event would
  // mistake the smooth scroll of the feed itself for the reader scrolling away.
  const onReaderScroll = () => {
    const element = scroller.current;
    if (!element) return;
    const distance = element.scrollHeight - element.scrollTop - element.clientHeight;
    if (distance > NEAR_BOTTOM_PX) setFollowing(false);
  };

  return (
    <div className="relative min-h-0 flex-1">
      <div
        ref={scroller}
        onScroll={onScroll}
        onWheel={(event) => event.deltaY < 0 && setFollowing(false)}
        onTouchMove={onReaderScroll}
        onKeyUp={onReaderScroll}
        tabIndex={0}
        role="log"
        aria-label="Live trace"
        className="h-full overflow-y-auto overscroll-contain rounded-xl pr-2 pb-6 max-lg:max-h-[70dvh]"
      >
        <LayoutGroup>
          <ol className="flex flex-col gap-2.5">
            {feed.map((item) => (
              <motion.li
                key={item.seq}
                initial={{ opacity: 0, y: 12 }}
                animate={{ opacity: 1, y: 0 }}
                transition={spring}
              >
                {item.kind === "tool" ? (
                  <ToolCallCard item={item} />
                ) : (
                  <EventCard event={item.event} />
                )}
              </motion.li>
            ))}
          </ol>
        </LayoutGroup>
        {children}
        {isLive(phase) && <Thinking />}
      </div>
      <AnimatePresence>
        {!following && (
          <motion.button
            type="button"
            initial={{ opacity: 0, y: 8, x: "-50%" }}
            animate={{ opacity: 1, y: 0, x: "-50%", transition: spring }}
            exit={{ opacity: 0, y: 8, x: "-50%", transition: fade }}
            whileTap={press}
            onClick={() => setFollowing(true)}
            className="absolute bottom-4 left-1/2 flex items-center gap-1.5 rounded-full border border-line bg-surface px-3.5 py-1.5 text-xs font-medium text-ink shadow-float"
          >
            <ArrowDown className="size-3.5" aria-hidden />
            Jump to latest
          </motion.button>
        )}
      </AnimatePresence>
    </div>
  );
}

function Thinking() {
  return (
    <div className="flex items-center gap-1.5 px-4 pt-4" aria-label="The agent is working">
      {[0, 1, 2].map((index) => (
        <motion.span
          key={index}
          className="size-1.5 rounded-full bg-accent"
          animate={{ opacity: [0.2, 1, 0.2] }}
          transition={{ duration: 1.2, repeat: Infinity, delay: index * 0.18 }}
        />
      ))}
    </div>
  );
}
