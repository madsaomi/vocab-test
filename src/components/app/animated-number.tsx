"use client";

import { useReducedMotion } from "motion/react";
import { SlidingNumber } from "@/components/animate-ui/primitives/texts/sliding-number";

/**
 * Rolls a number up from zero when it scrolls into view (Animate UI Sliding Number).
 * Screen readers get the final value once; with reduced motion the number is shown as is.
 */
export function AnimatedNumber({ value, className }: { value: number; className?: string }) {
  const reduceMotion = useReducedMotion();
  if (reduceMotion || !Number.isFinite(value)) return <span className={className}>{value}</span>;
  return <span className={className}>
    <span className="sr-only">{value}</span>
    <SlidingNumber aria-hidden="true" number={value} fromNumber={0} inView inViewOnce />
  </span>;
}
