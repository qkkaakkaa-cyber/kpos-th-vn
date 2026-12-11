import { useEffect, useRef, useState } from 'react';
import { http } from './live';

export interface ToolJob<T> { job_id: string; state: "queued" | "running" | "done" | "failed"; stage?: string; result?: T; error?: string }

const { get, post } = http;

/** 提交后每 2 秒问一次，直到完成或失败。读取服务器的处理结果。 */
export function useToolJob<T>(kind: "download" | "script" | "restyle" | "brain-draft" | "oneclick", initialJob: ToolJob<T> | null = null) {
  const [job, setJob] = useState(initialJob);
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const failures = useRef(0);
  const submission = useRef(false);
  const pending = job?.state === "queued" || job?.state === "running";
  const busy = submitting || pending;
  useEffect(() => {
    if (!job || !pending) return;
    let stopped = false;
    const timer = setTimeout(() => {
      get<ToolJob<T>>(`/tools/${kind}/${job.job_id}`, { timeoutMs: 12000 }).then(value => {
        if (!stopped) { failures.current = 0; setError(''); setJob(value); }
      }).catch((reason: Error & { status?: number }) => {
        if (stopped) return;
        if (++failures.current < 4 && ![401, 403, 404].includes(reason.status ?? 0)) {
          setError('连接暂时不稳，正在重新获取进度。');
          setJob({ ...job });
        } else { setError(reason.message); setJob(null); }
      });
    }, 2000);
    return () => { stopped = true; clearTimeout(timer); };
  }, [job, pending, kind]);
  const start = async (path: string, body: unknown, onQueued?: (value: ToolJob<T>) => void) => {
    if (submission.current || pending) return;
    submission.current = true; setSubmitting(true);
    failures.current = 0; setError(""); setJob(null);
    try {
      const queued = await post<ToolJob<T>>(path, body);
      onQueued?.(queued);
      setJob(queued);
    }
    catch (reason) { setError(reason instanceof Error ? reason.message : "提交失败，请重试。"); }
    finally { submission.current = false; setSubmitting(false); }
  };
  return { job, busy, error: error || (job?.state === "failed" ? job.error || "没有完成，请重试。" : ""), result: job?.state === "done" ? job.result : undefined, start };
}
