import { useEffect, useRef, useState } from "react";
import { get, post, request } from "../api/client";

type Source = { id: number; title: string; title_zh: string; outlet: string; url: string };
type Fact = {
  id: string; text: string; kind: string; as_of: string | null; state: "pending" | "confirmed";
  sources_current: boolean; sources: Source[]; is_interview: boolean;
};
type Facts = { items: Fact[]; can_review: boolean; can_compose: boolean };
type Issue = { value: string; reason: string };
type Draft = { title: string; body: string; check: Issue[]; title_fact_ids: string[];
  paragraphs: { text: string; fact_ids: string[]; check: Issue[] }[] };
type Job = { job_id: string; state: string; result?: Draft; error?: string };

const KINDS = [["update", "进展"], ["time", "时间"], ["place", "地点"], ["count", "人数"],
  ["money", "金额"], ["statement", "公开说法"], ["background", "背景"]];
const STYLE_LABELS = [["standard", "中文社标准"], ["brief", "简洁快讯"], ["explainer", "通俗解说"],
  ["timeline", "时间线梳理"], ["qa", "问答拆解"], ["highlights", "要点速览"],
  ["factcheck", "事实核查"], ["focus", "焦点追踪"], ["scene", "现场纪实"], ["responses", "多方回应"]];

export default function EventFacts({ eventId, sources }: { eventId: number; sources: Source[] }) {
  const path = `/brain/events/${eventId}`;
  const [data, setData] = useState<Facts>();
  const [choices, setChoices] = useState<string[]>([]);
  const [text, setText] = useState("");
  const [kind, setKind] = useState("update");
  const [asOf, setAsOf] = useState("");
  const [sourceIds, setSourceIds] = useState<number[]>([]);
  const [isInterview, setInterview] = useState(false);
  const [note, setNote] = useState("");
  const [style, setStyle] = useState("standard");
  const [form, setForm] = useState("article");
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState<Draft>();
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState("");
  const lifetime = useRef(0);
  const formats = useRef(new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Bangkok", dateStyle: "short", timeStyle: "short" }));

  function accept(result: Facts) {
    setData(result);
    const confirmed = result.items.filter((item) => item.state === "confirmed" && item.sources_current).map((item) => item.id);
    setChoices(confirmed.slice(0, 30));
  }
  useEffect(() => {
    const id = ++lifetime.current;
    get<Facts>(path + "/facts").then((result) => { if (id === lifetime.current) accept(result); })
      .catch((err: Error) => { if (id === lifetime.current) setError(err.message); });
    return () => { ++lifetime.current; };
  }, [path]);

  async function update(fn: () => Promise<unknown>) {
    setBusy(true); setError(""); setDraft(undefined);
    const id = lifetime.current;
    try {
      await fn();
      const result = await get<Facts>(path + "/facts");
      if (id === lifetime.current) accept(result);
    } catch (err) { if (id === lifetime.current) setError((err as Error).message); }
    finally { if (id === lifetime.current) setBusy(false); }
  }
  async function compose() {
    const id = lifetime.current;
    setBusy(true); setDraft(undefined); setError(""); setCopied(false);
    try {
      const job = await post<Job>(path + "/compose", { fact_ids: choices, form, style });
      for (let step = 0; step < 80 && id === lifetime.current; step++) {
        const status = await get<Job>(`/tools/event-compose/${job.job_id}`);
        if (id !== lifetime.current) return;
        if (status.state === "done" && status.result) { setDraft(status.result); return; }
        if (status.state === "failed") throw new Error(status.error || "成稿失败。");
        await new Promise((resolve) => window.setTimeout(resolve, 2000));
      }
      throw new Error("等待超时，请稍后重试。");
    } catch (err) { if (id === lifetime.current) setError((err as Error).message); }
    finally { if (id === lifetime.current) setBusy(false); }
  }
  async function copy(value: Draft) {
    const used = new Set([...value.title_fact_ids, ...value.paragraphs.flatMap((part) => part.fact_ids)]);
    const selected = data?.items.filter((fact) => used.has(fact.id)) ?? [];
    const references = [...new Set(selected.flatMap((fact) =>
      fact.is_interview ? ["本社采访"] : fact.sources.map((source) => [source.outlet, source.url].filter(Boolean).join(" · "))))];
    try {
      await navigator.clipboard.writeText([value.title, value.body, references.length ? "来源：\n" + references.join("\n") : ""].filter(Boolean).join("\n\n"));
      setCopied(true);
    } catch { setError("复制失败，请选中文案后手动复制。"); }
  }

  return <section className="brain-facts">
    <h2>事实卡</h2>
    {data?.items.length === 0 && <p className="muted">还没有事实。编辑可添加来源，主编核对后用于成稿。</p>}
    <ul className="brain-list">
      {data?.items.map((fact) => <li key={fact.id}>
        <label className="row">
          <input type="checkbox" checked={choices.includes(fact.id)}
            disabled={busy || fact.state !== "confirmed" || !fact.sources_current}
            onChange={(e) => { setDraft(undefined); setChoices(e.target.checked ? [...choices, fact.id].slice(0, 30) : choices.filter((id) => id !== fact.id)); }} />
          <span>{fact.text}</span>
        </label>
        <span className="small muted">
          {fact.state === "confirmed" ? "已确认" : "待核对"}{!fact.sources_current ? " · 来源已变更" : ""}
          {fact.as_of ? " · 截至 " + formats.current.format(new Date(fact.as_of)) : ""}
          {fact.is_interview ? " · 本社采访" : ""}
        </span>
        {fact.sources.map((source) => <a key={source.id} href={source.url} target="_blank" rel="noreferrer">{source.outlet || source.title_zh || source.title}</a>)}
        {data.can_review && <div className="row">
          <button className="btn sm" disabled={busy || !fact.sources_current} onClick={() => update(() =>
            request("PATCH", "/brain/facts/" + fact.id, { json: { state: fact.state === "confirmed" ? "pending" : "confirmed" } }))}>
            {fact.state === "confirmed" ? "撤回确认" : "确认事实"}
          </button>
          <button className="btn sm" disabled={busy} onClick={() => update(() =>
            request("PATCH", "/brain/facts/" + fact.id, { json: { state: "removed" } }))}>移除</button>
        </div>}
      </li>)}
    </ul>
    {data && <details>
      <summary>添加有来源的事实</summary>
      <form className="brain-fact-form" onSubmit={(e) => {
        e.preventDefault();
        void update(async () => {
          await post(path + "/facts", { text, kind, source_ids: isInterview ? [] : sourceIds,
            interview_note: isInterview ? note : "", as_of: asOf ? asOf + ":00+07:00" : null });
          setText(""); setSourceIds([]); setNote(""); setAsOf("");
        });
      }}>
        <textarea className="input" aria-label="事实内容" placeholder="写一条事实，并注明是谁说的" value={text}
          onChange={(e) => setText(e.target.value)} minLength={8} maxLength={600} required />
        <label>类型 <select value={kind} onChange={(e) => setKind(e.target.value)}>{KINDS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
        <label>截至时间（曼谷） <input type="datetime-local" value={asOf} onChange={(e) => setAsOf(e.target.value)}
          required={kind === "count" || kind === "money"} /></label>
        <label><input type="checkbox" checked={isInterview} onChange={(e) => setInterview(e.target.checked)} /> 本社采访</label>
        {isInterview ? <textarea className="input" aria-label="采访核对说明" required value={note} onChange={(e) => setNote(e.target.value)} />
          : <select aria-label="关联来源报道" value={sourceIds.map(String)} multiple required onChange={(e) =>
            setSourceIds(Array.from(e.target.selectedOptions, (opt) => Number(opt.value)).slice(0, 8))}>
            {sources.map((source) => <option key={source.id} value={source.id}>{source.outlet} · {source.title_zh || source.title}</option>)}
          </select>}
        <button type="submit" className="btn" disabled={busy}>提交核对</button>
      </form>
    </details>}
    {data?.can_compose && <div className="row" style={{ flexWrap: "wrap", marginTop: 12 }}>
      <select aria-label="输出形式" value={form} onChange={(e) => { setForm(e.target.value); setDraft(undefined); }}>
        <option value="article">完整图文稿</option><option value="script">口播稿</option>
      </select>
      <select aria-label="文案风格" value={style} onChange={(e) => { setStyle(e.target.value); setDraft(undefined); }}>
        {STYLE_LABELS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
      <button className="btn primary" disabled={busy || !choices.length} onClick={() => void compose()}>{busy ? "处理中…" : "从已选事实成稿"}</button>
    </div>}
    {error && <p role="alert">{error}</p>}
    {draft && <section className="brain-draft">
      <h2>{draft.title}</h2>
      {draft.paragraphs.map((part, i) => <div key={i}>
        <p>{part.text}</p>
        <details><summary>查看本段依据</summary>
          {data?.items.filter((item) => part.fact_ids.includes(item.id)).map((item) => <p key={item.id}>{item.text}</p>)}
        </details>
      </div>)}
      {draft.check.map((issue, i) => <p role="alert" key={i}>{issue.value}：{issue.reason}</p>)}
      <button className="btn" onClick={() => void copy(draft)} disabled={draft.check.length > 0}>{copied ? "已复制" : "复制全文"}</button>
    </section>}
  </section>;
}
