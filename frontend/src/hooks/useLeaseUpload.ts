import { useState, useCallback, useEffect, useRef } from "react";
import { uploadLease, getLease } from "@/lib/api";

type UploadStatus = "idle" | "uploading" | "processing" | "completed" | "error";

const POLL_MS = 2000;
const MAX_FAILED_POLLS = 5;

export function useLeaseUpload() {
  const [status, setStatus] = useState<UploadStatus>("idle");
  const [progress, setProgress] = useState(0); 
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [readyLeaseId, setReadyLeaseId] = useState<string | null>(null);
  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => () => {
    if (pollTimerRef.current) clearTimeout(pollTimerRef.current);
  }, []);

  const pollProcessingStatus = useCallback((leaseId: string) => {
    setStatus("processing");
    let failedPolls = 0;

    const fail = (message: string) => {
      setStatus("error");
      setErrorMsg(message);
    };

    const poll = async () => {
      try {
        const lease = await getLease(leaseId);
        failedPolls = 0;

        if (!lease) {
          return fail("The server restarted before it finished. Please upload the file again.");
        }
        if (lease.status === "completed") {
          setProgress(100);
          setStatus("completed");
          setReadyLeaseId(leaseId);
          return;
        }
        if (lease.status === "failed") {
          return fail(lease.metadata?.error || "Failed to process document.");
        }
        setProgress((current) => Math.min(current + 5, 95));
      } catch {
        // One dropped request shouldn't end an upload that is still processing.
        failedPolls += 1;
        if (failedPolls >= MAX_FAILED_POLLS) {
          return fail("Lost connection while checking status.");
        }
      }
      pollTimerRef.current = setTimeout(poll, POLL_MS);
    };
    pollTimerRef.current = setTimeout(poll, POLL_MS / 2);
  }, []);

  const uploadFile = useCallback(async (file: File) => {
    setStatus("uploading");
    setProgress(20); 
    setErrorMsg(null);

    try {
      const response = await uploadLease(file);
      setProgress(50); 
      pollProcessingStatus(response.lease_id);
    } catch (e: unknown) {
      setStatus("error");
      setErrorMsg(e instanceof Error ? e.message : "An error occurred during upload.");
    }
  }, [pollProcessingStatus]);

  return {
    uploadFile,
    status,
    progress,
    errorMsg,
    readyLeaseId,
  };
}
