import { Lease, ServerConfig, UploadResponse } from "./types";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api";

export const SAMPLE_LEASE_URL = `${API_BASE_URL}/sample-lease.pdf`;

export async function getServerConfig(signal: AbortSignal): Promise<ServerConfig> {
  const response = await fetch(`${API_BASE_URL}/config`, { signal });

  if (!response.ok) {
    throw new Error("Failed to reach the server");
  }

  return response.json();
}

export async function uploadLease(file: File): Promise<UploadResponse> {
  const formData = new FormData();
  formData.append("file", file);

  const response = await fetch(`${API_BASE_URL}/leases/`, {
    method: "POST",
    body: formData,
  });

  if (!response.ok) {
    const errorData = await response.json().catch(() => ({}));
    throw new Error(errorData.detail || "Failed to upload file");
  }

  return response.json();
}

// null means the lease is gone; a thrown error may be a passing network problem.
export async function getLease(leaseId: string): Promise<Lease | null> {
  const response = await fetch(`${API_BASE_URL}/leases/${leaseId}`);
  
  if (response.status === 404) {
    return null;
  }

  if (!response.ok) {
    throw new Error("Failed to fetch lease data");
  }

  return response.json();
}

export async function deleteLease(leaseId: string): Promise<void> {
  const response = await fetch(`${API_BASE_URL}/leases/${leaseId}`, {
    method: "DELETE",
  });
  
  if (!response.ok) {
    throw new Error("Failed to delete lease");
  }
}

export async function sendFeedback(traceId: string, helpful: boolean): Promise<void> {
  const response = await fetch(`${API_BASE_URL}/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ trace_id: traceId, helpful }),
  });

  if (!response.ok) {
    throw new Error("Failed to send feedback");
  }
}
