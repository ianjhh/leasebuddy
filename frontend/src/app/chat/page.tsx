import { Suspense } from "react";
import { ChatView } from "./ChatView";

// The lease is in the query string (/chat?lease=<id>) rather than the path, so
// that a static export can serve this one page for every lease.
export default function ChatPage() {
  return (
    <Suspense>
      <ChatView />
    </Suspense>
  );
}
