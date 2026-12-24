import { useState, useCallback, useEffect } from "react";
import { ChatMessage, Turn } from "@/lib/types";
import { useWebSocket } from "./useWebSocket";

// Only called from event handlers, never during render.
const generateId = () => Math.random().toString(36).substring(2, 9);

const HISTORY_TURNS = 3;

// The last answered questions. Errors and unanswered questions are left out.
function recentTurns(messages: ChatMessage[]): Turn[] {
  const turns: Turn[] = [];
  messages.forEach((message, index) => {
    const reply = messages[index + 1];
    if (message.role === "user" && reply?.role === "assistant" && !reply.isError) {
      turns.push({ question: message.content, answer: reply.content });
    }
  });
  return turns.slice(-HISTORY_TURNS);
}

export function useChat(leaseId: string | null) {
  const [messages, setMessages] = useState<ChatMessage[]>(() => [{
    id: "greeting",
    role: "assistant",
    content: "Hi there! 👋 Ask me anything about this lease!",
    createdAt: new Date().toISOString(),
  }]);
  const [isStreaming, setIsStreaming] = useState(false);
  const [isThinking, setIsThinking] = useState(false);
  
  const { connectionState, sendMessage, onMessage } = useWebSocket(leaseId);

  useEffect(() => {
    onMessage((msg) => {
      if (msg.type === "token") {
        setIsThinking(false);
        setIsStreaming(true);
        setMessages((prev) => {
          const lastMsg = prev[prev.length - 1];
          
          if (!lastMsg || lastMsg.role !== "assistant") {
            const newAssistantMsg: ChatMessage = {
              id: generateId(),
              role: "assistant",
              content: msg.content,
              createdAt: new Date().toISOString(),
            };
            return [...prev, newAssistantMsg];
          }

          const updatedMsg = {
            ...lastMsg,
            content: lastMsg.content + msg.content,
          };
          
          return [...prev.slice(0, -1), updatedMsg];
        });
      } 
      else if (msg.type === "citations") {
        setMessages((prev) => {
          const lastMsg = prev[prev.length - 1];
          if (!lastMsg || lastMsg.role !== "assistant") return prev;

          const updatedMsg = {
            ...lastMsg,
            citations: msg.data,
          };
          return [...prev.slice(0, -1), updatedMsg];
        });
      } 
      else if (msg.type === "done") {
        setIsStreaming(false);
        setIsThinking(false);
        setMessages((prev) => {
          const lastMsg = prev[prev.length - 1];
          if (!lastMsg || lastMsg.role !== "assistant") return prev;
          return [...prev.slice(0, -1), { ...lastMsg, trace: msg.trace }];
        });
      } 
      else if (msg.type === "error") {
        setIsStreaming(false);
        setIsThinking(false);
        const errorMsg: ChatMessage = {
          id: generateId(),
          role: "assistant",
          content: `*Error:* ${msg.message}`,
          isError: true,
          createdAt: new Date().toISOString(),
        };
        setMessages((prev) => [...prev, errorMsg]);
      }
    });
  }, [onMessage]);

  const sendQuery = useCallback((query: string) => {
    if (!query.trim()) return;

    const userMsg: ChatMessage = {
      id: generateId(),
      role: "user",
      content: query,
      createdAt: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, userMsg]);

    sendMessage(query, recentTurns(messages));
    setIsThinking(true);
  }, [messages, sendMessage]);

  return {
    messages,
    isStreaming,
    isThinking,
    connectionState,
    sendQuery,
  };
}
