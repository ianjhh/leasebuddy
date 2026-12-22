import React from "react";

// The last one isn't in most leases, which shows that LeaseBuddy says so
// instead of guessing.
const QUESTIONS = [
  "How much is the security deposit, and when do I get it back?",
  "What happens if I pay rent late?",
  "Can I end the lease early, and what does it cost?",
  "Is there a swimming pool?",
];

interface SuggestedQuestionsProps {
  onSelect: (question: string) => void;
  disabled?: boolean;
}

export function SuggestedQuestions({ onSelect, disabled }: SuggestedQuestionsProps) {
  return (
    <div className="flex flex-wrap gap-2 ml-11 animate-fade-in">
      {QUESTIONS.map((question) => (
        <button
          key={question}
          onClick={() => onSelect(question)}
          disabled={disabled}
          className="px-3 py-2 rounded-xl text-sm text-left text-gray-300 border border-white/15 hover:border-primary/60 hover:text-white transition-colors disabled:opacity-50"
        >
          {question}
        </button>
      ))}
    </div>
  );
}
