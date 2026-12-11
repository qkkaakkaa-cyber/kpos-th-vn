import { useEffect, useRef, useState } from 'react';
import { go, Link, useRoute } from '../../shared/router';
import { Icon } from '../../shared/icons';
import { Empty, ErrorBox, Loading, Seg, useAsync } from '../../shared/ui';
import { api, LIVE } from '../api';
import { http, media, urlToId } from '../live';
import { tr } from '../locale';
import './Tuwen.css';

type Item = { url: string; title: string; date: string; media_count?: number; image?: string };
type Section = { id: string; name: string; items: Item[]; error?: string };
type Feed = { sections: Section[] };
const excluded = new Set(['hot_day', 'hot_week', 'deep']);

function ago(date: string, now: number) {
  const minutes = Math.max(0, Math.round((now - Date.parse(date)) / 60_000));
  if (minutes < 1) return tr('刚刚');
  if (minutes < 60) return `${minutes} ${tr('分钟前')}`;
  return `${Math.floor(minutes / 60)} ${tr('小时前')}`;
}

function Cover({ path, featured = false }: { path?: string; featured?: boolean }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [loaded, setLoaded] = useState<{ path: string; src: string }>();

  useEffect(() => {
    if (!LIVE || !path || !ref.current) return;
    let active = true;
    const load = () => {
      void media(path).then(src => {
        if (active) setLoaded({ path, src });
      }).catch(() => {});
    };
    if (featured || typeof IntersectionObserver === 'undefined') {
      load();
      return () => { active = false; };
    }
    const observer = new IntersectionObserver(entries => {
      if (!entries.some(entry => entry.isIntersecting)) return;
      observer.disconnect();
      load();
    }, { rootMargin: '160px' });
    observer.observe(ref.current);
    return () => { active = false; observer.disconnect(); };
  }, [path, featured]);

  const src = LIVE ? (loaded && loaded.path === path ? loaded.src : undefined) : path;
  return <span ref={ref} className="tw-cover" aria-hidden="true">
    <Icon name="image" size={featured ? 36 : 20} sw={1.5} />
    {src && <img src={src} alt="" loading={featured ? 'eager' : 'lazy'} />}
  </span>;
}

export function Tuwen() {
  const { query } = useRoute();
  const category = query.get('category') || 'huaren';
  const hours = query.get('hours') === '3' ? '3' : '24';
  const change = (section: string, duration: string) =>
    go('/tuwen?' + new URLSearchParams({ category: section, hours: duration }));
  const feed = useAsync(async () => {
    if (LIVE) return http.get<Feed>('/tuwen/feed');
    const demo = await api.news('huaren', 1, 'site');
    const items = demo.items.map(item => ({ url: item.id, title: item.title, date: new Date().toISOString(), media_count: item.medias, image: item.thumb || undefined }));
    return { sections: [{ id: 'huaren', name: '华人', items }] };
  });
  const categories = feed.data?.sections.filter(section => !excluded.has(section.id)) ?? [];
  const current = categories.find(section => section.id === category) ?? categories[0];
  const ranking = new Map((feed.data?.sections.find(section => section.id === 'hot_day')?.items ?? []).map((item, index) => [item.url, index]));
  const now = Date.now();
  const unique = new Map<string, Item>();
  for (const item of current?.items ?? []) {
    const date = Date.parse(item.date);
    if (date >= now - Number(hours) * 3_600_000 && date <= now && !unique.has(item.url)) unique.set(item.url, item);
  }
  const rows = [...unique.values()].sort((a, b) =>
    (ranking.get(a.url) ?? Number.MAX_SAFE_INTEGER) - (ranking.get(b.url) ?? Number.MAX_SAFE_INTEGER)
    || (b.media_count ?? 0) - (a.media_count ?? 0)
    || Date.parse(b.date) - Date.parse(a.date));
  const featured = rows[0];
  const article = (url: string) => '/work/' + (LIVE ? urlToId(url) : url) + '?' + new URLSearchParams({ mode: 'text', fromTuwen: '1', category: current?.id ?? category, hours });
  const meta = (item: Item) => [item.media_count ? `${item.media_count} ${tr('家媒体')}` : '', ago(item.date, now)].filter(Boolean).join(' · ');

  return <>
    <header className="top"><h1>{tr('图文')}</h1><div className="right">
      <button type="button" className="btn ghost" onClick={feed.reload} disabled={feed.loading}>
        <Icon name="refresh" size={16} />{tr('刷新')}
      </button>
    </div></header>
    <div className="center tw-page"><div className="inner tw">
      {feed.error ? <ErrorBox error={feed.error} retry={feed.reload} /> : !feed.data ? <Loading rows={5} /> : <>
        <div className="tw-bar">
          <div className="tw-cats" role="tablist">
            {categories.map(section => <button key={section.id} type="button" role="tab" aria-selected={section.id === current?.id}
              className="tw-cat" onClick={() => change(section.id, hours)}>{tr(section.name)}</button>)}
          </div>
          <Seg value={hours} onChange={value => change(current?.id ?? category, value)} options={[{ v: '3', label: tr('3 小时') }, { v: '24', label: tr('24 小时') }]} />
        </div>
        {!featured ? (current?.error ? <ErrorBox error={new Error(current.error)} retry={feed.reload} /> : <Empty>{tr('这个时间范围暂时没有新闻')}</Empty>) : <>
          <Link to={article(featured.url)} className="tw-featured" title={featured.title}>
            <Cover path={featured.image} featured />
            <div className="tw-featured-copy">
              <span className="tw-tag">{tr('头条')}</span>
              <strong>{featured.title}</strong>
              <div className="tw-featured-footer">
                <small className="tw-meta">{meta(featured)}</small>
                <span className="tw-go">{tr('做图文')}<Icon name="right" size={14} /></span>
              </div>
            </div>
          </Link>
          {rows.length > 1 && <section className="tw-list" aria-labelledby="tw-list-title">
            <h2 id="tw-list-title">{tr('热门新闻')}</h2>
            <ul>
              {rows.slice(1).map(item => <li key={item.url}>
                <Link to={article(item.url)} className="tw-row" title={item.title}>
                  <Cover path={item.image} />
                  <strong>{item.title}</strong>
                  <small className="tw-meta">{meta(item)}</small>
                  <span className="tw-go">{tr('做图文')}<Icon name="right" size={14} /></span>
                </Link>
              </li>)}
            </ul>
          </section>}
        </>}
      </>}
    </div></div>
  </>;
}
