import { useEffect, useState } from 'react';
import { BASE, http, options as loadOptions, type Options } from '../live';
import { Link } from '../../shared/router';
import { api } from '../api';
import type { Prefs } from '../types';
import { OneClickConfirm, type OneClickDraft } from './OneClickConfirm';

interface Source { handle: string; enabled: number; last_success: number | null; error: string; warning: string }
interface Item { id: string; handle: string; url: string; description: string; state: string; available: boolean; duration?: number; bytes?: number; error: string }
interface Status { sources: Source[]; items: Item[]; can_manage: boolean; can_create?: boolean }
interface ClipJob { job_id: string; state: string; stage?: string; result?: OneClickDraft; error?: string }
interface ActiveClip { videoId: string; job: ClipJob }
const labels: Record<string, string> = { queued: '待下载', running: '正在下载', ready: '已下载', failed: '下载失败', expired: '缓存已到期' };

export function TikTokMonitor({ standalone = false }: { standalone?: boolean }) {
  const [data, setData] = useState<Status>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [url, setUrl] = useState('');
  const [preview, setPreview] = useState<{ id: string; url: string }>();
  const [clip, setClip] = useState<ActiveClip>();
  const [options, setOptions] = useState<Options>();
  const [prefs, setPrefs] = useState<Prefs>();
  const pending = clip?.job.state === 'queued' || clip?.job.state === 'running';
  async function clipKey() {
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(http.getToken() || ''));
    return 'kpos.tiktok.clip.' + Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, '0')).join('').slice(0, 24);
  }
  useEffect(() => {
    let active = true;
    void clipKey().then(key => {
      try { const saved = JSON.parse(sessionStorage.getItem(key) || 'null'); if (active && saved?.videoId && saved?.job?.job_id) setClip(saved); } catch { /* Ignore incomplete browser cache. */ }
    });
    void loadOptions().then(value => { if (active) setOptions(value); }).catch(() => {});
    void api.prefs().then(value => { if (active) setPrefs(value); }).catch(() => {});
    return () => { active = false; };
  }, []);
  useEffect(() => { if (clip) void clipKey().then(key => sessionStorage.setItem(key, JSON.stringify(clip))).catch(() => {}); }, [clip]);
  useEffect(() => {
    if (!clip || !pending) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      void http.get<ClipJob>('/tools/oneclick/' + clip.job.job_id).then(job => {
        if (!cancelled) { setClip({ ...clip, job }); setError(''); }
      }).catch(e => { if (!cancelled) {
        setError((e as Error).message);
        const terminal = [401, 403, 404].includes((e as Error & { status?: number }).status || 0);
        setClip({ ...clip, job: { ...clip.job, state: terminal ? 'failed' : clip.job.state, error: (e as Error).message } });
      } });
    }, 2000);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [clip, pending]);
  async function oneclick(item: Item) {
    if (busy || pending) return;
    setBusy(item.id); setError('');
    try {
      const ready = options || await loadOptions(); setOptions(ready);
      if (!prefs) setPrefs(await api.prefs());
      const job = await http.post<ClipJob>('/tools/tiktok-monitor/' + item.id + '/oneclick', {});
      setClip({ videoId: item.id, job });
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(''); }
  }
  async function refresh() {
    try { setData(await http.get<Status>('/tools/tiktok-monitor')); setError(''); }
    catch (e) { setError((e as Error).message); }
  }
  useEffect(() => { void refresh(); const timer = setInterval(() => void refresh(), 20000); return () => clearInterval(timer); }, []);
  useEffect(() => () => { if (preview) URL.revokeObjectURL(preview.url); }, [preview]);
  async function configure(value: string, enabled: boolean) {
    if (busy) return;
    setBusy('configure');
    try { await http.post('/tools/tiktok-monitor', { url: value, enabled }); setUrl(''); await refresh(); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(''); }
  }
  async function media(item: Item, show: boolean) {
    if (busy) return;
    setBusy(item.id);
    try {
      const response = await fetch(BASE + '/tools/tiktok-monitor/' + item.id + '/file', { headers: { Authorization: 'Bearer ' + http.getToken() } });
      if (!response.ok) throw new Error('素材暂时不可用，请刷新下载状态。');
      const value = URL.createObjectURL(await response.blob());
      if (show) setPreview({ id: item.id, url: value });
      else { const a = document.createElement('a'); a.href = value; a.download = 'TikTok-' + item.id + '.mp4'; a.click(); setTimeout(() => URL.revokeObjectURL(value), 30000); }
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(''); }
  }
  return <div className="editorial-tool-view col">
    <section className="card pad col"><h2>TikTok 自动采集 · 一键剪辑</h2><p className="muted">军事频道每 30 分钟检查更新，其他账号每 5 分钟检查。新视频自动下载到 KPOS。点「一键剪辑」，按标题和描述写口播，自动判断横竖屏，使用泰国现有版式。</p><small className="muted">素材保留 3 天，已下载的视频直接复用。信息不足时提示补充资料。</small>
      {data?.sources.map(source => <div className="col" key={source.handle}>
        <div className="row wrap"><strong>@{source.handle}</strong><span>{source.enabled ? '监测中' : '已暂停'}</span>
          {data.can_manage && <button className="btn soft sm" disabled={!!busy} onClick={() => void configure('https://www.tiktok.com/@' + source.handle, !source.enabled)}>{source.enabled ? '暂停' : '继续监测'}</button>}</div>
        <small className="muted">{source.last_success ? '上次成功检查：' + new Date(source.last_success * 1000).toLocaleString() : '等待首次检查'}</small>
        {(source.error || source.warning) && <p role="status" className="note">{source.error || source.warning}</p>}
      </div>)}
      {data?.can_manage && <form className="row wrap" onSubmit={e => { e.preventDefault(); void configure(url, true); }}>
        <input className="in" aria-label="TikTok 账号主页链接" placeholder="https://www.tiktok.com/@账号" value={url} maxLength={512} onChange={e => setUrl(e.target.value)} />
        <button className="btn" disabled={!url.trim() || !!busy}>添加账号</button>
      </form>}
      <small className="muted">首次接入仅下载最近 24 小时内的最新一条，其余已有视频记为基线。公开近期列表可能不完整，异常会在这里提示。</small>
    </section>
    {error && <p role="alert" className="note">{error} <button className="btn soft sm" onClick={() => void refresh()}>刷新</button></p>}
    {data?.items.map(item => <section className="card pad col" key={item.id}>
      <small className="muted">@{item.handle} · {labels[item.state] || item.state}{item.duration ? ' · ' + Math.round(item.duration) + '秒' : ''}</small>
      <p>{item.description || 'TikTok 视频'}</p>
      {item.error && <small role="status">{item.error}</small>}
      {preview?.id === item.id && <video controls playsInline preload="metadata" src={preview.url} style={{ width: '100%', maxHeight: 520 }} />}
      <div className="row wrap">{item.available && <><button className="btn soft" disabled={!!busy} onClick={() => void media(item, true)}>预览</button><button className="btn" disabled={!!busy} onClick={() => void media(item, false)}>下载素材</button>
        {data.can_create && <button className="btn" disabled={!!busy || pending} onClick={() => void oneclick(item)}>{clip?.videoId === item.id && clip.job.state === 'done' ? '重新写口播' : '一键剪辑'}</button>}
        {standalone ? <a className="btn soft" href={'/#/tools?' + new URLSearchParams({ tool: 'download', url: item.url })}>查看文案与制作</a> : <Link className="btn soft" to={'/tools?' + new URLSearchParams({ tool: 'download', url: item.url })}>查看文案与制作</Link>}</>}
        <a className="btn ghost" href={item.url} target="_blank" rel="noreferrer">查看原帖</a></div>
      {clip?.videoId === item.id && <div className="col">
        {pending && <p role="status">{clip.job.stage === 'save' ? '正在准备剪辑素材…' : '正在根据标题和描述写口播并核对…'}</p>}
        {clip.job.state === 'failed' && <p role="alert">{clip.job.error || '没有完成，请重试。'}</p>}
        {clip.job.state === 'done' && clip.job.result && options && prefs && <OneClickConfirm key={clip.job.job_id} workspaceId="th" result={clip.job.result} defaults={prefs} options={options} onSubmitted={id => { location.href = '/#/progress/' + encodeURIComponent(id); }} />}
      </div>}
    </section>)}
    {data && !data.items.length && <p className="muted">发现新视频后会显示在这里。</p>}
  </div>;
}
