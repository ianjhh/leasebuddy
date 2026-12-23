export interface Lease {
  lease_id: string;
  filename: string;
  status: "processing" | "extracted" | "completed" | "failed";
  metadata: { error?: string } | null;
}

export interface ServerConfig {
  demo: boolean;
  max_upload_bytes: number;
  max_pages: number | null;
  accepts_images: boolean;
  retention_minutes: number | null;
  sample_lease_id: string | null;
  max_question_chars: number;
}

export interface Citation {
  page_num: number;
  snippet: string;
}

// What the server measured while answering
export interface AnswerTrace {
  id: string;
  total_ms: number;
  model_calls: number;
  cost_usd: number;
}

// An earlier question and its answer, sent along so that follow-ups make sense
export interface Turn {
  question: string;
  answer: string;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
  trace?: AnswerTrace;
  isError?: boolean;
  createdAt: string;
}

export type WebSocketMessage = 
  | { type: "token"; content: string }
  | { type: "citations"; data: Citation[] }
  | { type: "done"; trace: AnswerTrace }
  | { type: "error"; message: string };

export interface UploadResponse {
  lease_id: string;
  message: string;
}
