"use client";

import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft, FileText, AlertCircle, ExternalLink, Trash2 } from "lucide-react";
import { useChat } from "@/hooks/useChat";
import { useServerConfig } from "@/hooks/useServerConfig";
import { SAMPLE_LEASE_URL, deleteLease, getLease } from "@/lib/api";
import { Lease } from "@/lib/types";
import { MessageBubble } from "@/components/MessageBubble";
import { ChatInput } from "@/components/ChatInput";
import { SuggestedQuestions } from "@/components/SuggestedQuestions";
import { Button } from "@/components/ui/Button";

// Nothing to subscribe to: the value only differs between server and client.
const subscribeToNothing = () => () => {};

export function ChatView() {
  const router = useRouter();
  const leaseId = useSearchParams().get("lease");
  
  // false while rendering on the server, true in the browser, so the page
  // renders nothing until hydration and avoids a mismatch.
  const isMounted = useSyncExternalStore(subscribeToNothing, () => true, () => false);
  const [lease, setLease] = useState<Lease | null>(null);
  const [error, setError] = useState<string | null>(null);

  const { messages, isStreaming, isThinking, sendQuery, connectionState } = useChat(leaseId);
  
  const { config } = useServerConfig();
  const [isDeleting, setIsDeleting] = useState(false);
  const isSample = config !== null && leaseId === config.sample_lease_id;
  const isBusy = isStreaming || isThinking || connectionState !== "connected";

  const handleDelete = async () => {
    if (!leaseId) return;
    setIsDeleting(true);
    try {
      await deleteLease(leaseId);
      router.push("/");
    } catch {
      setIsDeleting(false);
      setError("The lease couldn't be deleted. Please try again.");
    }
  };

  const logRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    async function loadLease() {
      if (!leaseId) {
        setError("Document not found.");
        return;
      }
      try {
        const data = await getLease(leaseId);
        if (!data) {
          setError("This document no longer exists. Uploads are deleted after a while.");
        } else if (data.status !== "completed") {
          setError("This document is not ready yet.");
        } else {
          setLease(data);
        }
      } catch {
        setError("The server couldn't be reached. Please try again in a minute.");
      }
    }
    loadLease();
  }, [leaseId]);

  // Keep the newest message in view by scrolling the message list itself.
  // scrollIntoView would also scroll any page this app is embedded in.
  useEffect(() => {
    const log = logRef.current;
    log?.scrollTo({ top: log.scrollHeight, behavior: "smooth" });
  }, [messages, isStreaming]);

  if (error) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <div className="glass-panel p-8 rounded-2xl text-center">
          <AlertCircle className="w-12 h-12 text-red-400 mx-auto mb-4" />
          <h2 className="text-xl font-bold mb-2">Error</h2>
          <p className="text-gray-400 mb-6">{error}</p>
          <Button onClick={() => router.push("/")}>Go Home</Button>
        </div>
      </div>
    );
  }

  if (!isMounted) return null;

  return (
    <div className="flex flex-col h-screen overflow-hidden bg-background">
      
      <header className="glass-panel rounded-none border-t-0 border-x-0 border-b z-10 flex items-center justify-between px-6 py-4">
        <div className="flex items-center space-x-4">
          <button 
            onClick={() => router.push("/")}
            className="p-2 hover:bg-white/5 rounded-lg transition-colors text-gray-400 hover:text-white"
          >
            <ArrowLeft className="w-5 h-5" />
          </button>
          <div>
            <div className="flex items-center space-x-2">
              <FileText className="w-4 h-4 text-primary" />
              <h1 className="font-semibold text-sm">
                {lease ? lease.filename : "Loading..."}
              </h1>
            </div>
            <div className="flex items-center space-x-2 mt-1">
              <div className={`w-2 h-2 rounded-full ${
                connectionState === "connected" ? "bg-green-500" : 
                connectionState === "connecting" ? "bg-yellow-500 animate-pulse" : "bg-red-500"
              }`} />
              <span className="text-xs text-gray-400 uppercase tracking-wider">
                {connectionState}
              </span>
            </div>
          </div>
        </div>
        {isSample && (
          <a
            href={SAMPLE_LEASE_URL}
            target="_blank"
            rel="noreferrer"
            className="flex items-center gap-2 text-xs text-gray-400 hover:text-white transition-colors"
          >
            <ExternalLink className="w-4 h-4" />
            <span>Read the lease</span>
          </a>
        )}
        {config && !isSample && lease && (
          <button
            onClick={handleDelete}
            disabled={isDeleting}
            className="flex items-center gap-2 text-xs text-gray-400 hover:text-white transition-colors disabled:opacity-50"
          >
            <Trash2 className="w-4 h-4" />
            <span>{isDeleting ? "Deleting..." : "Delete lease"}</span>
          </button>
        )}
      </header>

      <div ref={logRef} className="flex-1 overflow-y-auto p-4 sm:p-6 scroll-smooth">
        <div className="max-w-3xl mx-auto">
          <div className="pb-4">
              {messages.map((msg, index) => (
                <MessageBubble 
                  key={msg.id} 
                  message={msg} 
                  isStreaming={isStreaming && index === messages.length - 1 && msg.role === "assistant"}
                />
              ))}
              {isThinking && (
                <div className="flex justify-start w-full mt-4 animate-pulse">
                  <div className="bg-surface rounded-2xl rounded-tl-sm px-5 py-4 max-w-[85%] border border-surface-border">
                    <div className="flex space-x-2 items-center h-4">
                      <div className="w-2 h-2 bg-gray-500 rounded-full animate-bounce [animation-delay:-0.3s]"></div>
                      <div className="w-2 h-2 bg-gray-500 rounded-full animate-bounce [animation-delay:-0.15s]"></div>
                      <div className="w-2 h-2 bg-gray-500 rounded-full animate-bounce"></div>
                    </div>
                  </div>
                </div>
              )}
              {messages.length === 1 && (
                <SuggestedQuestions onSelect={sendQuery} disabled={isBusy} />
              )}
              <div className="h-4" />
            </div>
        </div>
      </div>

      <div className="p-4 sm:p-6 bg-gradient-to-t from-background via-background to-transparent pt-10 z-10">
        <div className="max-w-3xl mx-auto">
          <ChatInput 
            onSend={sendQuery} 
            disabled={isBusy}
            maxLength={config?.max_question_chars}
          />
          <p className="text-center text-xs text-gray-500 mt-3">
            AI can make mistakes. Always verify important legal details in the original document.
          </p>
        </div>
      </div>

    </div>
  );
}
