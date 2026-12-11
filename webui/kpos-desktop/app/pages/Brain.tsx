import { tr } from "../locale";
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from 'react';
import { go, Link } from '../../shared/router';
import { Icon } from '../../shared/icons';
import { useAsync, useInterval } from '../../shared/ui';
import { http } from '../api';
import { urlToId } from '../live';
import { useSession } from '../session';
import { useThaiReading } from '../ThaiReading';
import './Editorial.css';

export type Snapshot = { day: string; window_end?: string; age_minutes?: number; range_notice?: string; range_as_of?: string };
export type BrainEvent = { id: number; title: string; topic?: string; topic_native?: string; label?: string; summary: string; source_count: number; heat?: number; is_published?: boolean; last_seen?: string; merged_into?: number; outputs?: { url: string; title?: string }[] };
export type BrainSource = { id: number; title: string; title_zh?: string; url: string; outlet: string; published_at?: string; facebook?: boolean; state?: string };
type Page<T> = { items: T[]; next_offset: number | null; snapshot: Snapshot };
export type Discovery = { events: BrainEvent[]; unassigned_sources?: BrainSource[]; reports?: BrainSource[]; snapshot: Snapshot };

const dateFormat = new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Bangkok' });
export function brainDate(value?: string) {
  const stamp = Date.parse(value ?? '');
  return Number.isFinite(stamp) ? dateFormat.format(stamp) : '';
}

function sourceLabel(row: BrainSource) {
  return [row.outlet, row.facebook || row.state?.startsWith('facebook') ? 'Facebook' : '', brainDate(row.published_at)].filter(Boolean).join(' · ');
}

function Sources({ rows, eventId }: { rows: BrainSource[]; eventId?: string }) {
  const { language } = useSession();
  const title = (row: BrainSource) => language === 'th' ? row.title || row.title_zh : row.title_zh || row.title;
  const { reading } = useThaiReading(rows.map(title));
  return <div className="editorial-sources">{rows.map(row => <Link key={row.id} className="editorial-source" to={`/work/${urlToId(row.url)}?mode=text${eventId ? '&fromBrain=' + eventId : ''}`}>
    <span><strong>{reading(title(row))}</strong><small>{sourceLabel(row)}</small></span><Icon name="right" size={16} />
  </Link>)}</div>;
}

function eventTopic(event: BrainEvent) {
  const label = event.label?.trim();
  return event.topic?.trim() || (label && label !== '话题待补' && label !== event.title ? label : '');
}

function eventWorkflowPath(id: number | string) {
  return '/web-workflow?' + new URLSearchParams({ event: String(id) });
}

function EventCloud({ events }: { events: BrainEvent[] }) {
  const cloud = useRef<HTMLDivElement>(null);
  const { language, webWorkflow } = useSession();
  const topic = (event: BrainEvent) =>
    (language === 'th' && /[ก-๙]/.test(event.topic_native || '') ? event.topic_native : eventTopic(event)) || event.title;
  const { read, reading } = useThaiReading(events.map(topic));
  const sizes = events.map(event => read(topic(event))).join('\n');
  useLayoutEffect(() => {
    if (!cloud.current) return;
    let row = -1;
    let previousCenter = -Infinity;
    for (const chip of cloud.current.querySelectorAll<HTMLElement>('.brain-chip')) {
      // Flex centers pills of different heights on the same row.
      const center = chip.offsetTop + chip.offsetHeight / 2;
      if (center - previousCenter > 2) {
        row++;
        previousCenter = center;
      }
      chip.style.setProperty('--brain-enter-delay', `${row * 95}ms`);
    }
  }, [events, sizes, webWorkflow]);
  return <div ref={cloud} className="brain-cloud" style={{ justifyContent: 'center' }} aria-label={tr("近期话题")}>{events.map((event, index) =>
    <div key={event.id} className={`brain-chip tier-${event.heat || 1}`}
      style={{
        '--brain-float-period': `${4.2 + (index % 6) * 0.5}s`,
        '--brain-float-offset': `-${(event.id % 15) * 0.28}s`,
      } as CSSProperties}>
      <Link to={`/brain/${event.id}`} className="brain-chip-topic" title={language === 'th' ? read(topic(event)) : event.title}>
        <span style={eventTopic(event) ? undefined : { maxInlineSize: '12em' }}>{reading(topic(event))}</span><small>{event.is_published ? '✓ ' : ''}{event.source_count}</small>
      </Link>
      {webWorkflow && !event.merged_into && <Link to={eventWorkflowPath(event.id)} className="brain-chip-edit" title={tr("智能剪辑") + ' · ' + read(topic(event))}>
        <Icon name="film" size={15} />{tr("智能剪辑")}
      </Link>}
    </div>)}</div>;
}

function Detail({ id }: { id: string }) {
  const { webWorkflow } = useSession();
  const [offset, setOffset] = useState(0);
  const path = `/brain/events/${encodeURIComponent(id)}`;
  const detail = useAsync(() => http.get<BrainEvent & { snapshot: Snapshot }>(path, { timeoutMs: 9000 }), [id]);
  const sources = useAsync(() => http.get<Page<BrainSource>>(`${path}/sources?limit=20&offset=${offset}`, { timeoutMs: 9000 }), [id, offset]);
  const data = detail.data;
  const { reading } = useThaiReading([data?.title, data?.summary, ...(data?.outputs?.map(item => item.title) ?? [])]);
  useEffect(() => { if (data?.merged_into) go(`/brain/${data.merged_into}`); }, [data?.merged_into]);
  const firstSource = useRef<BrainSource | undefined>(undefined);
  if (offset === 0 && sources.data?.items[0]) firstSource.current = sources.data.items[0];
  const article = data?.outputs?.[0]?.url || firstSource.current?.url;
  const work = article ? `/work/${urlToId(article)}` : '';
  const back = new URLSearchParams({ fromBrain: id });
  return <>
    <header className="top editorial-top"><div><h1>{data?.title ? reading(data.title) : tr("事件详情")}</h1>{data && <small>{data.is_published ? tr("站内已发") : tr("站内未发")} · {data.source_count}{tr("条来源")}{data.last_seen && tr(" · 最近收录 ") + brainDate(data.last_seen)}</small>}</div><div className="right"><Link to="/brain" className="btn ghost">{tr("‹ 新闻大脑")}</Link></div></header>
    {detail.loading && !data && <div className="editorial-status" role="status">{tr("正在读取事件…")}</div>}
    {detail.error && <div className="editorial-status" role="alert">{tr(detail.error.message)} <button className="btn soft" onClick={detail.reload}>{tr("重试")}</button></div>}
    {data && !data.merged_into && <div className="editorial-split brain-detail">
      <section className="editorial-pane col"><h2>{tr("这件事")}</h2><p>{data.summary ? reading(data.summary) : tr("暂时没有事件摘要。")}</p>
        <h2>{tr("用这件事做")}</h2>
        {webWorkflow && <div className="editorial-actions"><Link className="btn primary" to={eventWorkflowPath(id)}><Icon name="film" size={16} />{tr("智能剪辑")}</Link></div>}
        {work ? <><div className="editorial-actions"><Link className="btn ghost" to={`${work}?mode=video&${back}`}>{tr("制作快讯")}</Link><Link className="btn primary" to={`${work}?mode=video&kind=deep&${back}`}>{tr("制作深度")}</Link></div>
          <div className="editorial-actions"><Link className="btn soft" to={`${work}?mode=text&tool=story&${back}`}>{tr("来龙去脉")}</Link><Link className="btn soft" to={`${work}?mode=text&tool=images&${back}`}>{tr("一键找图")}</Link><Link className="btn soft" to={`${work}?mode=text&${back}`}>{tr("图文稿")}</Link></div></> : <small className="muted">{tr("有可用报道后可以制作。")}</small>}
        <Link className="btn soft" to={`/tools?tool=find&event=${id}`}>{tr("用报道核对并写新闻稿")}</Link>
        <h2>{tr("站内已发")}</h2>{data.outputs?.length ? data.outputs.map(row => <a key={row.url} href={row.url} target="_blank" rel="noreferrer">{row.title ? reading(row.title) : tr("查看已发布报道")}</a>) : <p className="muted">{tr("这件事还没有站内发布记录。")}</p>}
      </section>
      <section className="editorial-pane editorial-output col"><h2>{tr("来源报道 ·") + " "}{data.source_count}{tr("条")}</h2>
        {sources.loading && !sources.data && <p role="status">{tr("正在读取来源…")}</p>}
        {sources.error && <p role="alert">{tr(sources.error.message)} <button className="btn soft" onClick={sources.reload}>{tr("重试")}</button></p>}
        {sources.data && <Sources rows={sources.data.items} eventId={id} />}
        <div className="row">{offset > 0 && <button className="btn ghost" onClick={() => setOffset(offset - 20)}>{tr("上一页")}</button>}
          {sources.data?.next_offset != null && <button className="btn ghost" onClick={() => setOffset(sources.data!.next_offset!)}>{tr("下一页")}</button>}</div>
      </section>
    </div>}
  </>;
}

type Feed = { events: BrainEvent[]; sources: BrainSource[]; snapshot: Snapshot; next: number | null };
const PAGE_SIZE = 50;
const REFRESH_INTERVAL = 5 * 60_000;
const feedCache = new Map<string, { at: number; data: Feed }>();
const periods = [['hours=3', '3 小时'], ['hours=24', '24 小时'], ['hours=72', '3 天'], ['days=7', '7 天']] as const;

function Events() {
  const [input, setInput] = useState('');
  const [query, setQuery] = useState('');
  const [period, setPeriod] = useState<(typeof periods)[number][0]>('hours=24');
  const [asOf, setAsOf] = useState<string>();
  const [unpublished, setUnpublished] = useState(false);
  const [showPending, setShowPending] = useState(false);
  const [offset, setOffset] = useState(0);
  const cached = useRef(http.getToken());
  const key = `${cached.current}/${period}/${offset}/${asOf || ''}`;
  const cache = !query ? feedCache.get(key) : undefined;
  const { data, error, loading, reload } = useAsync(async (): Promise<Feed> => {
    if (query) {
      const result = await http.get<Discovery>('/brain/search?' + new URLSearchParams({ [/^https?:\/\//i.test(query) ? 'url' : 'q']: query }), { timeoutMs: 9000 });
      return { events: result.events ?? [], sources: result.unassigned_sources ?? [], snapshot: result.snapshot, next: null };
    }
    const params = new URLSearchParams(period);
    params.set('limit', String(PAGE_SIZE));
    params.set('offset', String(offset));
    if (asOf) params.set('as_of', asOf);
    const result = await http.get<Page<BrainEvent>>(`/brain/events?${params}`, { timeoutMs: 9000 });
    const value = { events: result.items, sources: [], snapshot: result.snapshot, next: result.next_offset };
    if (feedCache.size >= 12) feedCache.delete(feedCache.keys().next().value!);
    feedCache.set(key, { at: Date.now(), data: value });
    return value;
  }, [period, offset, query, key, asOf]);
  useInterval(() => { if (!loading) reload(); }, query || offset > 0 ? null : REFRESH_INTERVAL);
  const feed = cache?.data ?? (loading ? undefined : data);
  const events = feed?.events.filter(e => !unpublished || !e.is_published) ?? [];
  const pending = events.filter(event => !eventTopic(event));
  const showEventList = !!query || showPending;
  const listedEvents = query ? events : pending;
  const { reading } = useThaiReading(showEventList ? listedEvents.map(item => item.title) : []);
  const cutoff = brainDate(feed?.snapshot.window_end);
  const submit = (value: string) => { if (value === query && offset === 0) reload(); else { setAsOf(undefined); setOffset(0); setQuery(value); } };
  const paginate = (next: number) => {
    setAsOf(next ? asOf ?? feed?.snapshot.range_as_of : undefined);
    setOffset(next);
  };
  return <>
    <header className="top editorial-top"><div><h1>{tr("新闻大脑")}</h1><small>{cutoff && `${tr("数据截至")} ${cutoff} · `}{tr("数字是所选时间内新收录的来源数（按链接去重）")}</small></div><div className="right"><button className="btn soft" onClick={reload} disabled={loading}>{tr("刷新")}</button></div></header>
    <main className="brain-feed">
      <div className="brain-controls">
        <form className="brain-search" onSubmit={e => { e.preventDefault(); submit(input.trim()); }}>
          <Icon name="search" size={18} /><input placeholder={tr("搜索事件、人物、地点，或粘贴报道链接")} aria-label={tr("搜索事件或报道链接")} value={input} onChange={e => setInput(e.target.value)} maxLength={4096} />
          {(input || query) && <button className="btn soft sm" type="submit">{tr("搜索")}</button>}{query && <button className="btn ghost sm" type="button" onClick={() => { setInput(''); submit(''); }}>{tr("清除")}</button>}
        </form>
        <div className="seg" aria-label={tr("时间范围")}>{periods.map(([value, label]) => <button key={value} className={period === value && !query ? 'on' : ''} aria-pressed={period === value && !query} onClick={() => { setPeriod(value); setAsOf(undefined); setOffset(0); setQuery(''); setInput(''); }}>{tr(label)}</button>)}</div>
        <button className={`btn ${unpublished ? 'primary' : 'soft'}`} aria-pressed={unpublished} onClick={() => setUnpublished(v => !v)}>{tr("只看未发")}</button>
      </div>
      {loading && <p className="muted small" role="status">{feed ? tr("正在更新，继续显示上次结果…") : tr("正在读取事件…")}</p>}
      {error && <p className="note" role="alert">{tr(error.message)} <button className="btn soft sm" onClick={reload}>{tr("重试")}</button></p>}
      {feed && !loading && (feed.snapshot.range_notice || (feed.snapshot.age_minutes ?? 0) > 120) && <p className="note">{feed.snapshot.range_notice || tr("事件库更新较慢，先显示已有数据。")}</p>}
      {feed && !events.length && !feed.sources.length && <p className="muted">{unpublished ? tr("这一页没有未发布的事件。") : tr("该范围内没有找到相关事件或报道。")}</p>}
      {feed && !showEventList && !!events.length && <EventCloud key={`${key}/${cache?.at}`} events={events} />}
      {feed && showEventList && <div className="editorial-sources">
        {listedEvents.map(item => <Link className="editorial-source" key={item.id} to={`/brain/${item.id}`}><span><strong>{reading(item.title)}</strong><small>{item.source_count}{tr("条来源")}</small></span><Icon name="right" size={16} /></Link>)}
        {!query && !pending.length && <p className="muted">{tr("这一页没有待归纳的事件。")}</p>}
      </div>}
      {!!feed?.sources.length && <><h2>{tr("相关报道")}</h2><Sources rows={feed.sources} /></>}
      {!query && <div className="row wrap">
        {offset > 0 && <button className="btn ghost sm" onClick={() => paginate(offset - PAGE_SIZE)}>{tr("上一页")}</button>}
        {feed?.next != null && <button className="btn ghost sm" onClick={() => paginate(feed.next!)}>{tr("下一页")}</button>}
        {feed && (showPending || !!pending.length) && <button className="btn ghost sm" onClick={() => setShowPending(!showPending)}>
          {showPending ? tr("返回话题") : `${tr("待归纳 ·")} ${pending.length}`}
        </button>}
      </div>}
      {!showEventList && !!events.length && <p className="brain-foot small muted">{tr("点一个话题查看事件详情。话题大小由当期来源数决定。")}</p>}
    </main>
  </>;
}

export function Brain({ id }: { id?: string }) {
  return id ? <Detail key={id} id={id} /> : <Events />;
}
