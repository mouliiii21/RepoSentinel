import { useEffect, useRef } from "react";

interface Node {
  x: number;
  y: number;
  vx: number;
  vy: number;
  r: number;
}

const LINK_PX = 128;
const POINTER_PX = 180;
const INK = "14, 23, 38";
const EMERALD = "16, 185, 129";

/**
 * The live wallpaper: a slow network of nodes that leans toward the pointer and links to it.
 * It sizes itself to the window and its pixel ratio, thins out on small screens, pauses when the
 * tab is hidden, and draws a single still frame for readers who ask for reduced motion.
 * `active` speeds the network up a little while an audit is running.
 */
export function LiveBackdrop({ active = false }: { active?: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const activeRef = useRef(active);
  activeRef.current = active;

  useEffect(() => {
    const element = canvas.current;
    const context = element?.getContext("2d");
    if (!element || !context) return;

    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const pointer = { x: -9999, y: -9999, tx: -9999, ty: -9999 };
    let nodes: Node[] = [];
    let width = 0;
    let height = 0;
    let frame = 0;
    let sweep = 0;

    const resize = () => {
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      width = window.innerWidth;
      height = window.innerHeight;
      element.width = Math.round(width * ratio);
      element.height = Math.round(height * ratio);
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      const count = Math.min(120, Math.max(28, Math.round((width * height) / 16000)));
      nodes = Array.from({ length: count }, (_, index) => nodes[index] ?? spawn());
    };

    const spawn = (): Node => ({
      x: Math.random() * width,
      y: Math.random() * height,
      vx: (Math.random() - 0.5) * 0.22,
      vy: (Math.random() - 0.5) * 0.22,
      r: Math.random() * 1.2 + 0.9,
    });

    const draw = () => {
      context.clearRect(0, 0, width, height);
      const speed = activeRef.current ? 2.2 : 1;
      pointer.x += (pointer.tx - pointer.x) * 0.12;
      pointer.y += (pointer.ty - pointer.y) * 0.12;

      for (const node of nodes) {
        if (!reduced) {
          node.x += node.vx * speed;
          node.y += node.vy * speed;
          const dx = pointer.x - node.x;
          const dy = pointer.y - node.y;
          const distance = Math.hypot(dx, dy);
          if (distance < POINTER_PX && distance > 1) {
            // Lean gently toward the pointer, as if the sentinel were paying attention.
            node.x += (dx / distance) * 0.35;
            node.y += (dy / distance) * 0.35;
          }
          if (node.x < -20) node.x = width + 20;
          if (node.x > width + 20) node.x = -20;
          if (node.y < -20) node.y = height + 20;
          if (node.y > height + 20) node.y = -20;
        }
      }

      for (let i = 0; i < nodes.length; i++) {
        const a = nodes[i]!;
        for (let j = i + 1; j < nodes.length; j++) {
          const b = nodes[j]!;
          const distance = Math.hypot(a.x - b.x, a.y - b.y);
          if (distance > LINK_PX) continue;
          const near = Math.hypot((a.x + b.x) / 2 - pointer.x, (a.y + b.y) / 2 - pointer.y);
          const strength = 1 - distance / LINK_PX;
          context.strokeStyle =
            near < POINTER_PX
              ? `rgba(${EMERALD}, ${0.38 * strength})`
              : `rgba(${INK}, ${0.07 * strength})`;
          context.lineWidth = 1;
          context.beginPath();
          context.moveTo(a.x, a.y);
          context.lineTo(b.x, b.y);
          context.stroke();
        }
      }

      for (const node of nodes) {
        const distance = Math.hypot(node.x - pointer.x, node.y - pointer.y);
        const lit = distance < POINTER_PX;
        if (lit) {
          context.strokeStyle = `rgba(${EMERALD}, ${0.32 * (1 - distance / POINTER_PX)})`;
          context.beginPath();
          context.moveTo(node.x, node.y);
          context.lineTo(pointer.x, pointer.y);
          context.stroke();
        }
        context.fillStyle = lit ? `rgba(${EMERALD}, 0.85)` : `rgba(${INK}, 0.2)`;
        context.beginPath();
        context.arc(node.x, node.y, lit ? node.r + 0.8 : node.r, 0, Math.PI * 2);
        context.fill();
      }

      // While an audit runs, a soft scan line sweeps down the page.
      if (activeRef.current && !reduced) {
        sweep = (sweep + 1.4) % (height + 200);
        const gradient = context.createLinearGradient(0, sweep - 120, 0, sweep);
        gradient.addColorStop(0, `rgba(${EMERALD}, 0)`);
        gradient.addColorStop(1, `rgba(${EMERALD}, 0.07)`);
        context.fillStyle = gradient;
        context.fillRect(0, sweep - 120, width, 120);
      }

      if (!reduced) frame = requestAnimationFrame(draw);
    };

    const onMove = (event: PointerEvent) => {
      if (event.pointerType === "touch") return;
      pointer.tx = event.clientX;
      pointer.ty = event.clientY;
      if (pointer.x < -9000) {
        pointer.x = pointer.tx;
        pointer.y = pointer.ty;
      }
    };
    const onLeave = () => {
      pointer.tx = -9999;
      pointer.ty = -9999;
      pointer.x = -9999;
      pointer.y = -9999;
    };
    const onVisibility = () => {
      cancelAnimationFrame(frame);
      if (!document.hidden && !reduced) frame = requestAnimationFrame(draw);
    };
    const onResize = () => {
      resize();
      if (reduced) draw();
    };

    resize();
    draw();
    window.addEventListener("resize", onResize);
    window.addEventListener("pointermove", onMove, { passive: true });
    document.documentElement.addEventListener("pointerleave", onLeave);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("resize", onResize);
      window.removeEventListener("pointermove", onMove);
      document.documentElement.removeEventListener("pointerleave", onLeave);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  return (
    <div className="backdrop" aria-hidden>
      <span className="orb orb-a" />
      <span className="orb orb-b" />
      <span className="orb orb-c" />
      <canvas ref={canvas} />
      <div className="veil" />
    </div>
  );
}
