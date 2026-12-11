import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { download, get, post } from "../api/client";
import { TopBar } from "../components/Layout";
import { useSession } from "../components/session";
import { Seg, Spinner, Tabs, useToast } from "../components/ui";

type Tool = "download" | "script" | "restyle";
interface Issue { value: string; reason: string }
interface ToolJob<T> { job_id: string; state: "queued" | "running" | "done" | "failed"; result?: T; error?: string }
interface Downloaded {
  platform: string; title: string; description: string; author: string; source_url: string;
  published: string; duration: number | null; photo_count: number | null; file_type: string; bytes: number;
}
interface Scripted { title: string; script: string; chars: number; seconds: number; source: string; source_url: string; check: Issue[] }
interface Restyled { variants: { style: string; title: string; text: string; check: Issue[] }[] }

/** 提交后每 2 秒问一次，直到完成或失败。任务存在服务进程里，重启后要重做。 */
function useToolJob<T>(kind: Tool) {
  const [job, setJob] = useState<ToolJob<T> | null>(null);
  const [error, setError] = useState("");
  const busy = job?.state === "queued" || job?.state === "running";
  useEffect(() => {
    if (!job || !busy) return;
    const timer = setTimeout(() => {
      get<ToolJob<T>>(`/tools/${kind}/${job.job_id}`).then(setJob)
        .catch((reason: Error) => { setError(reason.message); setJob(null); });
    }, 2000);
    return () => clearTimeout(timer);
  }, [job, busy, kind]);
  const start = async (path: string, body: unknown) => {
    setError(""); setJob(null);
    try { setJob(await post<ToolJob<T>>(path, body)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "提交失败，请重试。"); }
  };
  return { job, busy, error: error || (job?.state === "failed" ? job.error || "没有完成，请重试。" : ""), result: job?.state === "done" ? job.result : undefined, start };
}

function CopyBlock({ label, text, notify }: { label: string; text: string; notify: (text: string) => void }) {
  if (!text) return null;
  return <div className="col" style={{ gap: 6 }}>
    <div className="row"><span className="small bold muted">{label}</span>
      <button className="btn sm soft right-auto" type="button" onClick={() => navigator.clipboard.writeText(text).then(() => notify(`${label}已复制`))}>复制</button></div>
    <p style={{ margin: 0, whiteSpace: "pre-wrap", lineHeight: "24px" }}>{text}</p>
  </div>;
}

function Issues({ items }: { items: Issue[] }) {
  if (!items.length) return null;
  return <div className="note">发出前请核对：{items.map((item) => `${item.value}（${item.reason}）`).join("；")}</div>;
}

function Working({ text }: { text: string }) {
  return <p role="status" className="row muted"><Spinner />{text}</p>;
}

function DownloadTool({ notify }: { notify: (text: string) => void }) {
  const [text, setText] = useState("");
  const { job, busy, error, result, start } = useToolJob<Downloaded>("download");
  const [saving, setSaving] = useState(false);
  const source = result ? `视频来源：${result.platform}${result.author ? ` @${result.author}` : ""}` : "";
  const all = result ? [result.title, result.description, source, result.source_url].filter(Boolean).join("\n\n") : "";
  const save = async () => {
    if (!job || !result) return;
    setSaving(true);
    try { await download(`/tools/download/${job.job_id}/file`, `素材-${job.job_id.slice(0, 8)}.${result.file_type}`); }
    catch (reason) { notify(reason instanceof Error ? reason.message : "文件已过期，请重新下载。"); }
    finally { setSaving(false); }
  };
  return <>
    <form className="col" onSubmit={(event) => { event.preventDefault(); start("/tools/download", { text }); }}>
      <label className="label">链接或分享文字
        <textarea className="textarea" value={text} onChange={(event) => setText(event.target.value)}
          placeholder="粘贴一条公开的 TikTok、Facebook、YouTube、Instagram 或 X 视频链接；TikTok 图集也可以" /></label>
      <div className="row"><button className="btn" type="submit" disabled={busy || text.trim().length < 12}>下载</button>
        <span className="small muted">只下载公开内容，不去水印；文件保留 24 小时。</span></div>
    </form>
    {busy && <Working text="正在下载，一般 10 到 60 秒…" />}
    {error && <p role="alert" className="note">{error}</p>}
    {result && <section className="card col" style={{ padding: 20 }}>
      <div className="row wrap">
        <span className="bold">{result.platform} · {result.file_type === "zip" ? `图集 ${result.photo_count ?? ""} 张` : "视频"} · {(result.bytes / 1048576).toFixed(1)} MB</span>
        <button className="btn right-auto" type="button" disabled={saving} onClick={save}>{saving ? "正在保存…" : "保存到电脑"}</button>
      </div>
      <CopyBlock label="标题" text={result.title} notify={notify} />
      <CopyBlock label="原帖描述" text={result.description || ""} notify={notify} />
      {!result.description && <p className="small muted">原帖没有文字描述。</p>}
      <CopyBlock label="来源" text={[source, result.source_url].filter(Boolean).join("\n")} notify={notify} />
      <button className="btn soft" type="button" onClick={() => navigator.clipboard.writeText(all).then(() => notify("描述和来源已复制"))}>一键复制描述 + 来源</button>
      <p className="small muted">用在成片里要署来源账号和平台。普通用户发的内容没有被证实，写稿只能写「网传」，不写对方姓名。</p>
    </section>}
  </>;
}

function ScriptTool({ notify }: { notify: (text: string) => void }) {
  const { options } = useSession();
  const [mode, setMode] = useState<"url" | "text">("url");
  const [url, setUrl] = useState("");
  const [text, setText] = useState("");
  const [seconds, setSeconds] = useState(60);
  const [style, setStyle] = useState(options?.default_script_style || options?.script_styles?.[0]?.id || "");
  const { busy, error, result, start } = useToolJob<Scripted>("script");
  const ready = mode === "url" ? /^https?:\/\//i.test(url.trim()) : text.trim().length >= 10;
  const submit = () => start("/tools/script", mode === "url" ? { url: url.trim(), seconds, style } : { text: text.trim(), seconds, style });
  return <>
    <form className="col" onSubmit={(event) => { event.preventDefault(); submit(); }}>
      <Seg value={mode} onChange={setMode} options={[{ value: "url", label: "文章链接" }, { value: "text", label: "粘贴正文" }]} />
      {mode === "url"
        ? <input className="input" aria-label="文章链接" value={url} onChange={(event) => setUrl(event.target.value)} placeholder="粘贴新闻链接" />
        : <textarea className="textarea" aria-label="正文" style={{ minHeight: 180 }} value={text} onChange={(event) => setText(event.target.value)} placeholder="粘贴文章正文" />}
      <div className="row wrap">
        <Seg value={seconds} onChange={setSeconds} options={[30, 60, 90].map((value) => ({ value, label: `${value} 秒` }))} />
        {!!options?.script_styles?.length && <select className="select" aria-label="文案风格" style={{ width: 220 }} value={style} onChange={(event) => setStyle(event.target.value)}>
          {options.script_styles.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}</select>}
        <button className="btn" type="submit" disabled={busy || !ready}>提取口播</button>
      </div>
    </form>
    {busy && <Working text="正在读原文、写口播，约 1 分钟…" />}
    {error && <p role="alert" className="note">{error}</p>}
    {result && <section className="card col" style={{ padding: 20 }}>
      <span className="small muted">{result.chars} 字 · 约 {result.seconds} 秒{result.source ? ` · 来源：${result.source}` : ""}</span>
      <CopyBlock label="标题" text={result.title} notify={notify} />
      <CopyBlock label="口播" text={result.script} notify={notify} />
      <Issues items={result.check} />
      <div className="row"><button className="btn soft" type="button" onClick={() => navigator.clipboard.writeText([result.title, result.script, result.source ? `来源：${result.source}` : ""].filter(Boolean).join("\n\n")).then(() => notify("全文已复制"))}>一键复制全部</button>
        <button className="btn ghost" type="button" disabled={busy} onClick={submit}>重写一版</button></div>
    </section>}
  </>;
}

function RestyleTool({ notify }: { notify: (text: string) => void }) {
  const { options } = useSession();
  const styles = options?.script_styles ?? [];
  const [text, setText] = useState("");
  const [form, setForm] = useState<"script" | "article" | "headline">("script");
  const [chosen, setChosen] = useState<string[]>([]);
  const { busy, error, result, start } = useToolJob<Restyled>("restyle");
  const toggle = (id: string) => setChosen((old) => old.includes(id) ? old.filter((item) => item !== id) : old.length < 3 ? [...old, id] : old);
  const name = (id: string) => styles.find((item) => item.id === id)?.label ?? id;
  return <>
    <form className="col" onSubmit={(event) => { event.preventDefault(); start("/tools/restyle", { text: text.trim(), styles: chosen, form }); }}>
      <textarea className="textarea" aria-label="原稿" style={{ minHeight: 180 }} value={text} onChange={(event) => setText(event.target.value)} placeholder="粘贴要改写的稿子。只换写法，不增加原稿没有的事实。" />
      <Seg value={form} onChange={setForm} options={[{ value: "script", label: "口播" }, { value: "article", label: "图文正文" }, { value: "headline", label: "短标题" }]} />
      <div className="col" style={{ gap: 8 }}>
        <span className="small bold muted">选 1 到 3 种风格对比（已选 {chosen.length}）</span>
        <div className="row wrap">{styles.map((item) => <button key={item.id} type="button" title={item.description} aria-pressed={chosen.includes(item.id)}
          className={`btn sm ${chosen.includes(item.id) ? "" : "ghost"}`} onClick={() => toggle(item.id)}>{item.label}</button>)}</div>
      </div>
      <div><button className="btn" type="submit" disabled={busy || text.trim().length < 12 || !chosen.length}>改写</button></div>
    </form>
    {busy && <Working text="正在改写，每种风格约半分钟…" />}
    {error && <p role="alert" className="note">{error}</p>}
    {result && <div style={{ display: "grid", gap: 14, gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))" }}>
      {result.variants.map((item) => <section key={item.style} className="card col" style={{ padding: 20 }}>
        <span className="chip c-g" style={{ alignSelf: "flex-start" }}>{name(item.style)}</span>
        <CopyBlock label="标题" text={item.title} notify={notify} />
        <CopyBlock label="正文" text={item.text} notify={notify} />
        <Issues items={item.check} />
      </section>)}
    </div>}
  </>;
}

/** 工具：下载素材、提取口播、改写风格。和 App 右上角「工具」是同一套接口。 */
export default function Tools() {
  const { options } = useSession();
  const [params, setParams] = useSearchParams();
  const [toast, notify] = useToast();
  const available: { value: Tool; label: string }[] = [
    ...(options?.download_tools ? [{ value: "download" as const, label: "下载素材" }] : []),
    ...(options?.editor_tools ? [{ value: "script" as const, label: "提取口播" }, { value: "restyle" as const, label: "改写风格" }] : []),
  ];
  const wanted = params.get("tool") as Tool | null;
  const tool = available.find((item) => item.value === wanted)?.value ?? available[0]?.value;
  return <>
    <TopBar title="工具" sub="下载素材、提取口播、改写风格" />
    <div className="brain-wrap">
      {!available.length && <p className="muted">当前工作区还没有开放工具。</p>}
      {tool && <>
        <Tabs value={tool} options={available} onChange={(value) => setParams({ tool: value })} />
        {/* 切换时保留各自填的内容和结果 */}
        <div className="col" style={{ display: tool === "download" ? "flex" : "none" }}><DownloadTool notify={notify} /></div>
        <div className="col" style={{ display: tool === "script" ? "flex" : "none" }}><ScriptTool notify={notify} /></div>
        <div className="col" style={{ display: tool === "restyle" ? "flex" : "none" }}><RestyleTool notify={notify} /></div>
      </>}
    </div>
    {toast}
  </>;
}
