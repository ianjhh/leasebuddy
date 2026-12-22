import React from "react";
import { FileText, ArrowRight } from "lucide-react";

interface SampleLeaseCardProps {
  onOpen: () => void;
}

// For visitors without a lease at hand. The sample goes through the same
// pipeline as an upload, and its questions are answered live.
export function SampleLeaseCard({ onOpen }: SampleLeaseCardProps) {
  return (
    <button
      onClick={onOpen}
      className="group w-full max-w-xl mx-auto glass-panel rounded-2xl p-5 mb-4 flex items-center gap-4 text-left transition-colors hover:border-primary/50"
    >
      <div className="p-3 bg-primary/20 rounded-lg text-primary flex-shrink-0">
        <FileText className="w-6 h-6" />
      </div>
      <div className="flex-1 min-w-0">
        <p className="font-semibold">Try it with a sample lease</p>
        <p className="text-sm text-gray-400">16 pages, already processed. Ask it anything.</p>
      </div>
      <ArrowRight className="w-5 h-5 text-gray-400 transition-transform group-hover:translate-x-1 group-hover:text-white" />
    </button>
  );
}
