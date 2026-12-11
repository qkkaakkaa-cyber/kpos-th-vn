import { useEffect, useRef, useState } from 'react';
import { Icon } from '../../shared/icons';
import { go, Link } from '../../shared/router';
import { ErrorBox, useAsync } from '../../shared/ui';
import { http, LIVE } from '../api';
import { ProdOptions, usePrefs } from '../components';
import { WorkspaceSwitch } from '../layout/Shell';
import { media, rerenderSettings } from '../live';
import { tr } from '../locale';
import { useSession } from '../session';
import { THAI_DRESS_SCRIPT, WEB_WORKFLOW_PATH, type WorkflowMaterial, type WorkflowRun } from '../webWorkflow';
import type { BrainEvent } from './Brain';
import './WebWorkflow.css';

const durations = [30, 45, 60, 90];
const emptyForm = { script: '', clues: '', event_date: '' };

function MaterialCard({ item }: { item: WorkflowMaterial }) {
  const [poster, setPoster] = useState('');
  useEffect(() => {
    let mounted = true;
    if (item.poster_path && LIVE) {
      media(item.poster_path).then(src => { if (mounted) setPoster(src); }).catch(() => {});
    }
    return () => { mounted = false; };
  }, [item.poster_path]);

  return <li className="workflow-asset">
    <div className="workflow-poster">
      {poster ? <img src={poster} alt="" loading="lazy" /> : <Icon name={item.kind === 'video' ? 'film' : 'image'} size={24} />}
    </div>
    <div className="col grow">
      <div className="row wrap workflow-asset-meta">
        <span className={item.selected ? 'chip c-m' : 'chip c-y'}>{tr(item.selected ? '已选入粗剪' : '待核实')}</span>
        <span className="small muted">{item.platform}{item.date ? ' · ' + item.date : ''}</span>
      </div>
      <strong>{item.title}</strong>
      <span className="small">{item.reason}</span>
      {item.selected && item.kind === 'video' && <span className="small num workflow-range">
        {tr('建议片段')} {item.selected.start.toFixed(1)}–{item.selected.end.toFixed(1)} {tr('秒')}
      </span>}
      <a className="small sb" href={item.source_url} target="_blank" rel="noreferrer noopener">{tr('查看原始来源')}</a>
    </div>
  </li>;
}

export function WebWorkflow({ runId, eventId }: { runId: string; eventId: string }) {
  const [form, setForm] = useState(emptyForm);
  const [run, setRun] = useState<WorkflowRun>();
  const [busy, setBusy] = useState<'search' | 'cancel' | 'generate' | ''>('');
  const [error, setError] = useState<Error>();
  const [reload, setReload] = useState(0);
  const [prefs, setPrefs] = usePrefs();
  const { refreshQueue } = useSession();
  const restored = useRef('');
  const event = useAsync(() => eventId ? http.get<BrainEvent>(`/brain/events/${encodeURIComponent(eventId)}`) : Promise.resolve(undefined), [eventId]);
  const eventQuery = new URLSearchParams(eventId ? { event: eventId } : {});
  const selectedRun = run?.id === runId ? run : undefined;
  const searching = !!runId && (!selectedRun || selectedRun.status === 'searching');
  const selected = selectedRun?.assets.filter(item => item.selected) ?? [];
  const ready = selectedRun?.status === 'ready';
  const controlsDisabled = !!busy || searching;
  const canSearch = eventId ? !!event.data && !event.data.merged_into : form.script.trim().length >= 15;

  useEffect(() => {
    if (!runId) { restored.current = ''; return; }
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    let attempts = 0;
    async function getStatus() {
      try {
        const result = await http.get<WorkflowRun>(`${WEB_WORKFLOW_PATH}/${encodeURIComponent(runId)}`, { timeoutMs: 12000 });
        if (!active) return;
        attempts = 0;
        setError(undefined);
        setRun(result);
        if (restored.current !== runId) {
          setForm({ script: result.script, clues: result.clues, event_date: result.event_date });
          restored.current = runId;
        }
        if (result.status === 'searching') timer = setTimeout(getStatus, 1800);
      } catch (reason) {
        if (!active) return;
        setError(reason instanceof Error ? reason : new Error(tr('无法读取素材查找进度。')));
        const status = (reason as { status?: number })?.status;
        if (++attempts < 4 && ![401, 403, 404].includes(status ?? 0)) timer = setTimeout(getStatus, 2200);
      }
    }
    setError(undefined);
    void getStatus();
    return () => { active = false; clearTimeout(timer); };
  }, [runId, reload]);

  function applyForm(value: typeof emptyForm) {
    setForm(value);
    setRun(undefined);
    setError(undefined);
    if (runId) go(eventId ? '/web-workflow?' + eventQuery : '/web-workflow');
  }

  async function search() {
    if (controlsDisabled || !canSearch) return;
    setBusy('search'); setError(undefined);
    try {
      const input = eventId ? { ...form, script: '', event_id: Number(eventId) } : form;
      const { id } = await http.post<{ id: string }>(WEB_WORKFLOW_PATH, input, { timeoutMs: 15000 });
      eventQuery.set('run', id);
      go('/web-workflow?' + eventQuery);
    } catch (reason) {
      setError(reason instanceof Error ? reason : new Error(tr('无法提交素材查找。')));
    } finally { setBusy(''); }
  }

  async function cancel() {
    if (!runId || busy) return;
    setBusy('cancel'); setError(undefined);
    try {
      const updated = await http.post<WorkflowRun>(`${WEB_WORKFLOW_PATH}/${encodeURIComponent(runId)}/cancel`);
      setRun(updated);
      setReload(value => value + 1);
    } catch (reason) {
      setError(reason instanceof Error ? reason : new Error(tr('无法取消查找。')));
    } finally { setBusy(''); }
  }

  async function generate() {
    if (!selectedRun || busy) return;
    setBusy('generate'); setError(undefined);
    try {
      const duration = durations.includes(prefs.length) ? prefs.length : 60;
      const settings = LIVE ? await rerenderSettings({ ...prefs, length: duration }, { kind: 'quick' }) : {};
      const { task_id } = await http.post<{ task_id: string }>(`${WEB_WORKFLOW_PATH}/${encodeURIComponent(runId)}/generate`, {
        ...settings, duration,
      }, { timeoutMs: 30000 });
      refreshQueue();
      go('/progress/' + task_id);
    } catch (reason) {
      setError(reason instanceof Error ? reason : new Error(tr('未能提交粗剪。')));
    } finally { setBusy(''); }
  }

  return <>
    <header className="top"><h1>{tr('Web 工作流')}</h1><div className="right"><WorkspaceSwitch /></div></header>
    <main className="workflow-page">
      <div className="workflow-intro">
        <h2>{tr(eventId ? '根据事件制作新闻视频' : '按稿自动找画面')}</h2>
        <p>{tr(eventId ? 'KPOS 会沿用事件的报道来源，整理口播并选材。' : '粘贴审定口播，KPOS 会自动搜索、复核同一事件的画面，并选出可以送剪的素材。')}</p>
      </div>
      {!LIVE && <div className="note workflow-demo">{tr('本地演示使用样例结果，播放预先渲染的粗剪。')}</div>}
      {eventId && event.error && <ErrorBox error={event.error} retry={event.reload} />}
      {error && <div className="col">
        <ErrorBox error={error} retry={searching ? () => setReload(value => value + 1) : undefined} />
        {searching && !selectedRun && <div><button className="btn ghost sm" onClick={() => applyForm(form)}>{tr('返回查找表单')}</button></div>}
      </div>}
      <div className="workflow-grid">
        <section className="col">
          <form className="card pad col workflow-form" onSubmit={event => { event.preventDefault(); void search(); }}>
            <h3 className="h2">{tr(eventId ? '来自新闻词云' : '新闻口播')}</h3>
            {eventId && <div className="col">
              {event.loading && <span className="muted" role="status">{tr('正在读取事件…')}</span>}
              {event.data && <><strong>{event.data.title}</strong>{event.data.summary && <p className="muted">{event.data.summary}</p>}</>}
              <Link to={'/brain/' + encodeURIComponent(eventId)} className="small sb">{tr('返回事件')}</Link>
            </div>}
            {!eventId && !LIVE && <div className="row wrap">
              <button type="button" className="btn soft sm" disabled={controlsDisabled} onClick={() => applyForm({
                script: THAI_DRESS_SCRIPT,
                clues: '曼谷市政厅城市广场 ลานคนเมือง；Thai PBS', event_date: '2026-12-02',
              })}>{tr('载入样例 · 泰服非遗')}</button>
              <button type="button" className="btn soft sm" disabled={controlsDisabled} onClick={() => applyForm({
                script: '三名中国籍男子涉嫌在泰国逾期居留两年多。12月2日凌晨，清莱府清盛移民警察在湄公河边查获四名男子。第四人没能出示护照，涉嫌未经许可入境和居留。四人已移交清盛警署调查。泰国中文社12月2日报道。',
                clues: '清盛 เชียงแสน；逾期809天和860天', event_date: '2026-12-02',
              })}>{tr('载入样例 · 清盛快讯')}</button>
            </div>}
            {!eventId && <label className="lab">{tr('审定口播')}<textarea className="in" rows={5} required minLength={15} maxLength={2000}
              placeholder={tr('粘贴已审核的中文口播稿')} value={form.script} readOnly={controlsDisabled}
              onChange={event => applyForm({ ...form, script: event.target.value })} /></label>}
            {eventId && ready && selectedRun?.script && <label className="lab">{tr('生成的口播')}<textarea className="in" rows={5} value={selectedRun.script} readOnly /></label>}
            <div className="workflow-fields">
              <label className="lab">{tr('事件日期（可选）')}<input className="in" type="date" disabled={controlsDisabled} value={form.event_date}
                onChange={event => applyForm({ ...form, event_date: event.target.value })} /></label>
              <label className="lab">{tr('来源或补充线索（可选）')}<input className="in" maxLength={1000} disabled={controlsDisabled} value={form.clues}
                placeholder={tr('原报道链接、泰语人名或地点')} onChange={event => applyForm({ ...form, clues: event.target.value })} /></label>
            </div>
            <div className="row wrap">
              <button type="submit" className="btn" disabled={controlsDisabled || !canSearch}><Icon name="search" size={17} />
                {tr(busy === 'search' ? '提交中…' : eventId ? '查找素材并写口播' : '自动找素材')}</button>
              {selectedRun?.status === 'searching' && <button type="button" className="btn ghost" disabled={!!busy} onClick={cancel}>{tr('取消查找')}</button>}
              <span className="small muted">{tr('搜索 Thai PBS、Facebook、TikTok、X 和相关新闻')}</span>
            </div>
          </form>
          <section className="card pad col workflow-form">
            <h3 className="h2">{tr('查找结果')}</h3>
            {(searching || selectedRun) && <div role="status" aria-live="polite" className="col">
              {searching && <progress className="workflow-progress" value={selectedRun?.progress} max={100} aria-label={tr('素材查找进度')} />}
              <span className="muted">{selectedRun?.phase || tr('正在读取查找进度…')}</span>
            </div>}
            {!selectedRun && !searching && <p className="muted workflow-empty">{tr('查找后，这里会显示选中的镜头和原始来源。')}</p>}
            {selectedRun?.queries.thai && <p className="small workflow-query"><strong>{tr('泰语搜索词')}</strong> {selectedRun.queries.thai}</p>}
            {!!selectedRun?.assets.length && <ul className="workflow-assets">{selectedRun.assets.map(item => <MaterialCard key={item.id} item={item} />)}</ul>}
            {(!!selectedRun?.excluded || !!selectedRun?.unreadable) && <span className="small muted">
              {tr('已排除')} {selectedRun.excluded} {tr('条')} · {tr('未能读取或日期不符')} {selectedRun.unreadable} {tr('条')}
            </span>}
          </section>
        </section>
        <aside className="col">
          <section className="card pad col workflow-form">
            <h3 className="h2">{tr('粗剪方案')}</h3>
            <div className="row wrap">
              <span className="chip c-p">{tr(selectedRun?.mode || '等待选材')}</span>
              {!!selected.length && <span className="small muted">{selected.filter(item => item.kind === 'video').length} {tr('条视频')} · {selected.filter(item => item.kind === 'image').length} {tr('张图片')}</span>}
            </div>
            {ready && !selected.length && <div className="note">{tr('未找到通过审核的素材。补充原稿链接或具体线索后可重新查找。')}</div>}
            <ProdOptions value={prefs} onChange={setPrefs} lengths={durations} durationMode="standard" defaultOpen={false} />
            {selectedRun?.task_id
              ? <Link className="btn" to={`/progress/${selectedRun.task_id}`}>{tr('查看剪辑进度')}</Link>
              : <button className="btn lg" type="button" disabled={!ready || !selected.length || !selectedRun?.sources.length || !!busy} onClick={generate}>
                {tr(busy === 'generate' ? '提交中…' : '确认并生成粗剪')}</button>}
            {ready && !selectedRun.sources.length && !!selected.length && <span className="small muted">{tr('请补充可核对的原稿来源后重新查找。')}</span>}
          </section>
          {!!selectedRun?.sources.length && <section className="card pad col workflow-form">
            <h3 className="h2">{tr('报道来源')}</h3>
            <ul className="workflow-sources">{selectedRun.sources.map(source => <li key={source.url}>
              <a href={source.url} target="_blank" rel="noreferrer noopener">{source.title}</a>
              {source.date && <span className="small muted">{source.date}</span>}
            </li>)}</ul>
          </section>}
        </aside>
      </div>
    </main>
  </>;
}
