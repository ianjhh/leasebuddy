import { useState, useEffect, useRef, useCallback } from "react";
import { Turn, WebSocketMessage } from "@/lib/types";

const WS_BASE_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api")
  .replace(/^http/, "ws")
  .replace(/\/api$/, "");

// The server closes with this code when the lease was deleted or has expired.
const LEASE_UNAVAILABLE = 4404;

type ConnectionState = "connecting" | "connected" | "disconnected" | "error";

export function useWebSocket(leaseId: string | null) {
  const [connectionState, setConnectionState] = useState<ConnectionState>("disconnected");
  
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimeoutRef = useRef<NodeJS.Timeout | null>(null);
  const reconnectAttemptsRef = useRef(0);

  const awaitingReplyRef = useRef(false);

  const messageHandlerRef = useRef<(msg: WebSocketMessage) => void>(null);

  const onMessage = useCallback((handler: (msg: WebSocketMessage) => void) => {
    messageHandlerRef.current = handler;
  }, []);

  const sendMessage = useCallback((query: string, history: Turn[]) => {
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      awaitingReplyRef.current = true;
      wsRef.current.send(JSON.stringify({ type: "query", content: query, history }));
    } else {
      console.error("WebSocket is not connected");
    }
  }, []);

  const connect = useCallback(function connect() {
    if (!leaseId) return;

    setConnectionState("connecting");
    
    const ws = new WebSocket(`${WS_BASE_URL}/ws/chat/${leaseId}`);
    wsRef.current = ws;

    ws.onopen = () => {
      console.log("WebSocket connected!");
      setConnectionState("connected");
      reconnectAttemptsRef.current = 0;
    };

    ws.onmessage = (event) => {
      try {
        const data: WebSocketMessage = JSON.parse(event.data);
        if (data.type === "done" || data.type === "error") {
          awaitingReplyRef.current = false;
        }
        if (messageHandlerRef.current) {
          messageHandlerRef.current(data);
        }
      } catch (e) {
        console.error("Failed to parse WebSocket message", e);
      }
    };

    ws.onclose = (event) => {
      setConnectionState("disconnected");
      if (awaitingReplyRef.current) {
        // The rest of the answer is lost, so say so instead of waiting for it.
        awaitingReplyRef.current = false;
        messageHandlerRef.current?.({
          type: "error",
          message: "The connection dropped. Please ask again.",
        });
      }
      if (event.code === LEASE_UNAVAILABLE) return;
      
      const attempts = reconnectAttemptsRef.current;
      const backoffMs = Math.min(1000 * Math.pow(2, attempts), 30000);
      
      console.log(`WebSocket closed. Reconnecting in ${backoffMs}ms...`);
      
      reconnectTimeoutRef.current = setTimeout(() => {
        reconnectAttemptsRef.current += 1;
        connect();
      }, backoffMs);
    };

    ws.onerror = (error) => {
      console.warn("WebSocket error occurred", error);
    };
  }, [leaseId]);

  useEffect(() => {
    connect();

    return () => {
      if (reconnectTimeoutRef.current) clearTimeout(reconnectTimeoutRef.current);
      if (wsRef.current) {
        wsRef.current.onclose = null; 
        wsRef.current.close();
      }
    };
  }, [connect]);

  return {
    connectionState,
    sendMessage,
    onMessage
  };
}
