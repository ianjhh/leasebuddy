"use client";

import React, { useState } from "react";
import { ThumbsDown, ThumbsUp } from "lucide-react";
import { sendFeedback } from "@/lib/api";
import { AnswerTrace } from "@/lib/types";
import { cn } from "./ui/Button";

function describe(trace: AnswerTrace): string {
  const parts = [
    `${(trace.total_ms / 1000).toFixed(1)} s`,
    `${trace.model_calls} model ${trace.model_calls === 1 ? "call" : "calls"}`,
  ];
  if (trace.cost_usd > 0) parts.push(`$${trace.cost_usd.toFixed(4)}`);
  return parts.join(" · ");
}

// What an answer took, and a way to rate it.
export function AnswerDetails({ trace }: { trace: AnswerTrace }) {
  const [rating, setRating] = useState<boolean | null>(null);

  const rate = async (helpful: boolean) => {
    const previous = rating;
    setRating(helpful);
    try {
      await sendFeedback(trace.id, helpful);
    } catch {
      setRating(previous);
    }
  };

  const button = (helpful: boolean, label: string, Icon: typeof ThumbsUp) => (
    <button
      onClick={() => rate(helpful)}
      aria-label={label}
      aria-pressed={rating === helpful}
      title={label}
      className={cn(
        "p-1 rounded transition-colors hover:text-white",
        rating === helpful ? "text-primary" : "text-gray-400",
      )}
    >
      <Icon className="w-3.5 h-3.5" />
    </button>
  );

  return (
    <div className="mt-3 flex items-center justify-between gap-4 text-xs text-gray-400">
      <span>{describe(trace)}</span>
      <span className="flex items-center gap-1">
        {button(true, "Helpful", ThumbsUp)}
        {button(false, "Not helpful", ThumbsDown)}
      </span>
    </div>
  );
}
