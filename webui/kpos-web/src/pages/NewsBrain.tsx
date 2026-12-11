import { useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { get } from "../api/client";
import { TopBar } from "../components/Layout";
import EventFacts from "../components/EventFacts";

interface Snapshot { day: string; built_at?: string; window_end?: string; age_minutes?: number }
interface Page<T> { items: T[]; next_offset: number | null; snapshot: Snapshot }
interface Source { id: number; title: string; title_zh: string; outlet: string; published_at: string | null; url: string }
interface Output { id: number; title: string; url: string }
interface BrainEvent {
  id: number; title: string; summary: string; source_count: number; is_published: boolean; merged_into: number | null;
  last_seen?: string | null;
}
interface Detail extends BrainEvent { outputs: Output[]; snapshot: Snapshot; facts_enabled?: boolean }
interface Search { events: BrainEvent[]; unassigned_sources: Source[]; snapshot: Snapshot }

const workbench = (url: string) => "/work?" + new URLSearchParams({ url });
const bangkok = new Intl.DateTimeFormat("zh-CN", { dateStyle: "short", timeStyle: "short", timeZone: "Asia/Bangkok" });

/** 事件库是定时快照：写清数据截到几点，超过 2 小时没更新就提醒，免得编辑以为没有这条新闻。 */
function Freshness({ snapshot }: { snapshot: Snapshot }) {
  const cutoff = snapshot.window_end ? new Date(snapshot.window_end) : null;
  if (!cutoff || Number.isNaN(cutoff.getTime())) return <p className="small muted">数据日期：{snapshot.day} · 仅站内媒体采集记录</p>;
  const builtAt = Date.parse(snapshot.built_at ?? "");
  const builtAge = snapshot.age_minutes ?? (Number.isFinite(builtAt) ? (Date.now() - builtAt) / 60000 : 0);
  const dataAge = (Date.now() - cutoff.getTime()) / 60000;
  const when = bangkok.format(cutoff);
  if (Math.max(builtAge, dataAge) > 120) return <p role="alert" className="note">事件库可能未及时更新。当前检索范围截至 {when}（曼谷时间）。</p>;
  return <p className="small muted">检索范围截至 {when}（曼谷时间）· 仅站内媒体采集记录</p>;
}

function SourceList({ sources }: { sources: Source[] }) {
  return <ul className="brain-list">
    {sources.map((source) => <li key={source.id}>
      <Link to={workbench(source.url)}>{source.title_zh || source.title}</Link>
      <span className="small muted">{[source.outlet, source.published_at ? bangkok.format(new Date(source.published_at)) : ""].filter(Boolean).join(" · ")}</span>
    </li>)}
  </ul>;
}

export default function NewsBrain() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const query = params.get("q") ?? "";
  const [input, setInput] = useState(query);
  const [events, setEvents] = useState<BrainEvent[]>([]);
  const [sources, setSources] = useState<Source[]>([]);
  const [detail, setDetail] = useState<Detail>();
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [next, setNext] = useState<number | null>(null);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const navigate = useNavigate();

  useEffect(() => { setInput(query); setOffset(0); }, [id, query]);
  useEffect(() => {
    let active = true;
    setLoading(true); setError("");
    if (!offset) { setEvents([]); setSources([]); setDetail(undefined); setNext(null); setSnapshot(undefined); }
    async function load() {
      if (id) {
        const result = await get<Detail>(`/brain/events/${encodeURIComponent(id)}`);
        if (!active) return;
        if (result.merged_into) { navigate(`/brain/${result.merged_into}`, { replace: true }); return; }
        const page = await get<Page<Source>>(`/brain/events/${id}/sources`, { offset });
        if (!active) return;
        setDetail(result); setSnapshot(result.snapshot);
        setSources((old) => offset ? [...old, ...page.items] : page.items);
        setNext(page.next_offset);
      } else if (query) {
        const search = /^https?:\/\//i.test(query) ? { url: query } : { q: query };
        const result = await get<Search>("/brain/search", search);
        if (!active) return;
        setEvents(result.events); setSources(result.unassigned_sources); setSnapshot(result.snapshot);
      } else {
        const page = await get<Page<BrainEvent>>("/brain/events", { offset });
        if (!active) return;
        setEvents((old) => offset ? [...old, ...page.items] : page.items);
        setSnapshot(page.snapshot); setNext(page.next_offset);
      }
    }
    load().catch((reason: Error) => { if (active) setError(reason.message); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [id, query, offset, navigate]);

  return <>
    <TopBar title={detail?.title || "新闻大脑"} back={id ? { to: "/brain", label: "事件库" } : undefined} />
    <div className="brain-wrap">
      {!id && <form className="row" onSubmit={(e) => { e.preventDefault(); setOffset(0); setParams(input.trim() ? { q: input.trim() } : {}); }}>
        <input aria-label="关键词或报道链接" className="input grow" value={input} onChange={(e) => setInput(e.target.value)} placeholder="输入中文、泰文、英文关键词或报道链接" />
        <button className="btn primary" type="submit">搜索</button>
        {query && <button className="btn" type="button" onClick={() => { setOffset(0); setParams({}); }}>清除</button>}
      </form>}
      {snapshot && <Freshness snapshot={snapshot} />}
      {error && <p role="alert">{error}</p>}
      {detail && <section className="card brain-card">
        {detail.summary && <p>{detail.summary}</p>}
        {detail.facts_enabled && <EventFacts key={detail.id} eventId={detail.id} sources={sources} />}
        <h2>媒体报道</h2>
        {sources.length ? <SourceList sources={sources} /> : <p className="muted">暂无可查看的来源。</p>}
        {detail.outputs.length > 0 && <><h2>我们已发</h2><ul className="brain-list">
          {detail.outputs.map((out) => <li key={out.id}><Link to={workbench(out.url)}>{out.title}</Link></li>)}
        </ul></>}
      </section>}
      {!id && (events.length > 0 || (!loading && !error)) && <section className="card brain-card">
        {events.length > 0 ? <ul className="brain-list">
          {events.map((event) => <li key={event.id}>
            <Link to={`/brain/${event.id}`}>{event.title}</Link>
            <span className="small muted">{[event.is_published ? "站内已发" : "", `${event.source_count} 条来源`,
              event.last_seen ? `最近收录 ${bangkok.format(new Date(event.last_seen))}` : ""].filter(Boolean).join(" · ")}</span>
          </li>)}
        </ul> : <p>{sources.length ? "没有找到已归档事件。" : "暂时没有匹配的事件。"}</p>}
        {sources.length > 0 && <><h2>相关报道 · 归属待核对</h2><SourceList sources={sources} /></>}
      </section>}
      {loading && <p role="status">正在读取事件…</p>}
      {next !== null && <button className="btn" type="button" disabled={loading} onClick={() => setOffset(next)}>加载更多</button>}
    </div>
  </>;
}
