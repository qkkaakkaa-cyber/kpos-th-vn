import { tr } from "../locale";
// 新闻：先选文章，再到工作台选择做法
import { useState } from 'react';
import { Icon } from '../../shared/icons';
import { go, Link } from '../../shared/router';
import { Empty, ErrorBox, Loading, Seg, Tabs, Thumb, useAsync, useToast } from '../../shared/ui';
import { api, can } from '../api';
import { WorkspaceSwitch } from '../layout/Shell';
import { useSession } from '../session';
import { useThaiReading } from '../ThaiReading';
import type { NewsTab } from '../types';

const TABS: { v: NewsTab; label: string }[] = [
  { v: 'recommend', label: '推荐' }, { v: 'latest', label: '最新' }, { v: 'huaren', label: '华人' },
  { v: 'industry-investment', label: '产业与投资' },
  { v: 'society', label: '社会' }, { v: 'entertainment', label: '泰娱' }, { v: 'deep', label: '深度' },
];
const COUNTRY: Readonly<Record<string, string>> = { th: '泰国', my: '大马', vn: '越南' };

export function News({ tab, page, hours }: { tab: NewsTab; page: number; hours: 3 | 24 }) {
  const { me, queue } = useSession();
  const country = me && COUNTRY[me.workspace.id];
  const toast = useToast();
  const { data: result, error, loading, reload } = useAsync(async () =>
    ({ tab, page, hours, workspace: me?.workspace.id, feed: await api.news(tab, page, 'site', hours) }), [tab, page, hours, me?.workspace.id]);
  const data = result?.tab === tab && result.hours === hours && result.page === page && result.workspace === me?.workspace.id ? result.feed : undefined;
  const { reading } = useThaiReading(data?.items.map(item => item.title) ?? []);
  const [url, setUrl] = useState('');
  const [busy, setBusy] = useState(false);
  const full = !!queue && queue.running.length + queue.queued.length >= queue.limit;
  const nav = (o: { tab?: string; page?: number; hours?: 3 | 24 }) => go(`/news?tab=${o.tab ?? tab}&page=${o.page ?? 1}&hours=${o.hours ?? hours}`);
  const work = (id: string, mode = 'video', kind?: 'quick' | 'deep') =>
    '/work/' + id + '?' + new URLSearchParams({ mode, fromTab: tab, fromPage: String(page), fromHours: String(hours), ...(kind ? { kind } : {}) });
  const deepAvailable = can('deep') && queue?.quota?.deep.limit !== 0;

  async function open() {
    if (!url.trim() || busy) return;
    setBusy(true);
    try { const r = await api.resolve(url.trim()); go(work(r.id)); }
    catch (e: any) { toast(e.message); } finally { setBusy(false); }
  }

  return (
    <>
      <header className="top">
        <h1 style={{ whiteSpace: 'nowrap' }}>{tr("新闻")}{country ? ` [${tr(country)}]` : ''}</h1><span className="sub">{tr("第 1 步：选一条新闻，再选怎么做")}</span>
        <div className="right"><WorkspaceSwitch /><button className="btn ghost" onClick={reload}><Icon name="refresh" size={16} color="#6A55A0" />{tr("刷新")}</button></div>
      </header>
      <div className="center"><div className="inner" style={{ maxWidth: 1040 }}>
        <form className="card pad row" aria-label={tr("打开新闻链接")} onSubmit={e => { e.preventDefault(); open(); }}>
          <span className="field grow" style={{ height: 46 }}><Icon name="link" size={18} color="#9AA2A8" />
            <input value={url} onChange={e => setUrl(e.target.value)} aria-label={tr("新闻链接")}
              inputMode="url" placeholder={tr("粘贴新闻链接")} style={{ fontSize: 14 }} />
          </span>
          <button className="btn lg" disabled={!url.trim() || busy}>{busy ? tr("正在打开…") : tr("下一步")}</button>
        </form>

        <Tabs value={tab} onChange={v => nav({ tab: v })} options={TABS.filter(({ v }) => v !== 'industry-investment' || me?.workspace.id === 'th')} right={data && data.updatedAt ? `和上一轮比 · ${data.updatedAt} 更新${data.nextAt ? ` · 下一轮 ${data.nextAt}` : ''}` : ''} />
        {tab !== 'deep' && <div className="row"><Seg value={String(hours) as '3' | '24'} onChange={value => nav({ hours: value === '3' ? 3 : 24 })}
          options={[{ v: '3', label: tr('3 小时') }, { v: '24', label: tr('24 小时') }]} /></div>}
        {full && <div className="note">{tr("同时最多") + " "}{queue!.limit}{tr("条在做（剪辑中 + 排队），等前面做完一条再提交。")}</div>}

        <section className="col" style={{ gap: 10 }}>
          {!data && (loading || !error) ? <Loading rows={8} /> : error ? <div className="pad"><ErrorBox error={error} retry={reload} /></div> : !data?.items.length ? <Empty>{tr("这个分栏暂时没有新闻")}</Empty> : data.items.map((n, i) => {
            const ok = n.images < 0 || n.images >= 2; // -1：列表里还不知道，进工作台才知道
            const mv = n.move.startsWith('▲') ? 'rise' : n.move.startsWith('▼') ? 'fall' : n.move === '新' ? 'b' : 'faint';
            return (
              <div key={n.id} className="card newsrow" style={{ borderTop: '1px solid var(--line)' }}>
                <span className="col" style={{ width: 28, alignItems: 'center', gap: 0, flex: 'none' }}>
                  <span className="num b" style={{ fontSize: 17 }}>{n.rank}</span>
                  <span className={'small ' + mv} style={n.move === '新' ? { color: 'var(--p)' } : undefined}>{tr(n.move)}</span>
                </span>
                <Link to={work(n.id)} title={tr("进工作台")}><Thumb w={88} h={58} i={i} src={n.thumb} label={n.images >= 0 ? <span className="imgn">{n.images}</span> : undefined} /></Link>
                <span className="col grow" style={{ gap: 5 }}>
                  <Link to={work(n.id)} className="ttl">{reading(n.title)}</Link>
                  <span className="row wrap small muted" style={{ gap: 10 }}>
                    {n.huaren && <span className="chip c-y">{tr("华人")}</span>}
                    {!ok && <span className="chip c-w">{n.images === 0 ? tr("没有原图，点「图文」去一键找图") : `原图只有 ${n.images} 张，不够剪视频`}</span>}
                    {n.medias > 0 && <span className="row" style={{ gap: 6 }}><span className="heat"><i style={{ width: Math.min(100, n.medias * 6) + '%' }} /></span>{n.medias}{tr("家媒体")}</span>}
                    <span>{tr(n.cat)} · {tr(n.ago)}{tr("跟进")}</span>
                  </span>
                </span>
                <span className="row news-actions" style={{ gap: 8, flex: 'none' }}>
                  <Link to={work(n.id, 'text')} className="btn ghost sm"><Icon name="image" size={15} />{tr("图文")}</Link>
                  <button type="button" className="btn soft sm" disabled={!ok || !can('quick')} onClick={() => go(work(n.id, 'video', 'quick'))} title={!ok ? tr("原图不够 2 张") : tr("打开快讯设置")}><Icon name="zap" size={15} />{tr("快讯")}</button>
                  <button type="button" className="btn sm" disabled={!ok || !deepAvailable} onClick={() => go(work(n.id, 'video', 'deep'))} title={!ok ? tr("原图不够 2 张") : !deepAvailable ? tr("当前工作区未开通深度解析") : tr("打开深度设置")}><Icon name="film" size={15} />{tr("深度")}</button>
                </span>
              </div>
            );
          })}
        </section>
        {data && data.total > data.pageSize && (
          <div className="row" style={{ justifyContent: 'center', gap: 8 }}>
            <span className="small muted">{tr("共") + " "}{data.total}{tr("条 · 每页") + " "}{data.pageSize}{tr("条")}</span>
            <button className="btn ghost sm" disabled={page <= 1} onClick={() => nav({ page: page - 1 })} aria-label={tr("上一页")}>‹</button>
            {Array.from({ length: Math.ceil(data.total / data.pageSize) }, (_, i) => (
              <button key={i} className={'btn sm ' + (page === i + 1 ? '' : 'ghost')} onClick={() => nav({ page: i + 1 })}>{i + 1}</button>
            ))}
            <button className="btn ghost sm" disabled={page >= Math.ceil(data.total / data.pageSize)} onClick={() => nav({ page: page + 1 })} aria-label={tr("下一页")}>›</button>
          </div>
        )}
      </div></div>
    </>
  );
}
