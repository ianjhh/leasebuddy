import React from "react";
import { Loader2 } from "lucide-react";

export function ServerNotice({ state }: { state: "waking" | "offline" }) {
  return (
    <div
      role="status"
      className="w-full max-w-xl mx-auto mb-4 px-4 py-3 rounded-xl border border-white/15 text-sm text-gray-300 flex items-center justify-center gap-3"
    >
      {state === "waking" ? (
        <>
          <Loader2 className="w-4 h-4 text-primary animate-spin flex-shrink-0" />
          <span>Starting the server. This can take about a minute.</span>
        </>
      ) : (
        <span>The server isn&apos;t responding. Please try again later.</span>
      )}
    </div>
  );
}
