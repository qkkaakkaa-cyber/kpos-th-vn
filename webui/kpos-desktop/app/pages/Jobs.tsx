import { tr } from "../locale";
// 生成记录：左边列表（今天 / 昨天），右边大预览、下载、复制标题，改文案、换画面、分享图文
import { useEffect, useRef, useState } from 'react';
import { Icon } from '../../shared/icons';
import { go, Link } from '../../shared/router';
import { copyText, Empty, ErrorBox, fmtClock, fmtDur, KIND, Loading, Modal, Seg, Tabs, Thumb, useAsync, useInterval, useToast } from '../../shared/ui';
import { ConfirmRerender } from '../components';
import { ApiError } from '../../shared/http';
import { api, can, LIVE } from '../api';
import { http as liveHttp, loadJobCover, loadJobVideo } from '../live';
import { useSession } from '../session';
import type { Job, Scene } from '../types';
import { styleLabel } from '../ScriptStyle';
import './Jobs.css';

type F = 'all' | 'active' | 'failed';

export function Jobs({ selected, filter }: { selected?: string; filter: F }) {
  const { refreshQueue, queue } = useSession();
  const toast = useToast();
  const { data, error, loading, reload, setData } = useAsync(() => api.jobs(filter), [filter]);
  const live = !!data?.some(j => ['running', 'queued'].includes(j.status));
  useInterval(() => api.jobs(filter).then(setData).catch(() => {}), live ? 3000 : null);

  const list = data || [];
  const sel = list.find(j => j.id === selected) || list.find(j => j.status === 'done');
  const [retryJob, setRetryJob] = useState<Job>();
  const activeN = queue ? queue.running.length + queue.queued.length : 0;
  const to = (id: string) => go(`/jobs/${id}${filter !== 'all' ? '?f=' + filter : ''}`);

  async function act(e: { stopPropagation: () => void }, j: Job, what: 'cancel' | 'retry') {
    e.stopPropagation();
    if (what === 'retry') { setRetryJob(j); return; }
    try {
      await api.cancel(j.id);
      refreshQueue(); reload(); toast('已取消');
    } catch (er: any) { toast(er.message); }
  }

  const groups: [string, Job[]][] = [['今天', list.filter(j => j.day === 'today')], ['昨天', list.filter(j => j.day === 'yesterday')], ['更早', list.filter(j => j.day === 'earlier')]];
  return (
    <>
      {retryJob && <ConfirmRerender job={retryJob} onClose={() => setRetryJob(undefined)}
        onConfirm={async (settings) => {
          const next = await api.retry(retryJob.id, settings);
          refreshQueue();
          go('/progress/' + next.id);
        }} />}
      <header className="top jobs-top"><h1>{tr("生成记录")}</h1><span className="sub">{tr("服务器成片保留 7 天 · 同时最多") + " "}{queue?.limit ?? 5}{tr("条（剪辑中 + 排队）")}</span>
        <div className="right"><Tabs value={filter} onChange={v => go(v === 'all' ? '/jobs' : '/jobs?f=' + v)} options={[{ v: 'all', label: '全部' }, { v: 'active', label: `${tr("进行中")} ${activeN}` }, { v: 'failed', label: '失败' }]} /></div>
      </header>
      <div className="body jobs-layout">
        <section className="card col jobs-list">
          {loading && !data ? <Loading rows={6} /> : error ? <ErrorBox error={error} retry={reload} /> : !list.length ? <Empty>{filter === 'failed' ? tr("没有失败的") : filter === 'active' ? tr("现在没有在做的") : tr("还没做过视频，去「新闻」挑一条")}</Empty> :
            groups.filter(g => g[1].length).map(([name, js]) => (
              <div key={name} className="col" style={{ gap: 2 }}>
                <span className="small muted b" style={{ padding: '8px 14px 4px' }}>{name}</span>
                {js.map(j => <Row key={j.id} j={j} on={sel?.id === j.id} onClick={() => j.status === 'running' || j.status === 'queued' || j.status === 'review' ? go((j.status === 'review' && !LIVE ? '/review/' : '/progress/') + j.id) : to(j.id)} act={act} />)}
              </div>
            ))}
        </section>
        <aside className="card col jobs-detail">
          {sel ? <Full key={sel.id} j={sel} onChanged={() => { reload(); refreshQueue(); }} /> : <Empty>{tr("选一条做好的视频")}</Empty>}
        </aside>
      </div>
    </>
  );
}

/** 列表只有概要；选中后再取视频、封面、口播文案和画面 */
function Full({ j, onChanged }: { j: Job; onChanged: () => void }) {
  const { data, error, loading, reload } = useAsync(() => j.status === 'done' ? api.jobFull(j.id) : Promise.resolve(j), [j.id, j.status]);
  if (loading && !data) return <div className="pad"><span role="status">{tr("正在加载成片详情…")}</span><Loading rows={4} /></div>;
  if (error) return <div className="pad"><ErrorBox error={error} retry={reload} /></div>;
  return <Detail j={{ ...j, ...data }} onChanged={onChanged} />;
}

function Row({ j, on, onClick, act }: { j: Job; on: boolean; onClick: () => void; act: (e: any, j: Job, w: 'cancel' | 'retry') => void }) {
  const ic = { done: ['check', 'var(--m-deep)', 'var(--m-soft)'], running: ['clock', 'var(--p)', 'var(--p-soft)'], review: ['doc', 'var(--y-deep)', 'var(--y-soft)'], queued: ['clock', 'var(--grey)', 'var(--g-soft)'], failed: ['x', 'var(--r)', 'var(--r-soft)'], cancelled: ['x', 'var(--muted)', 'var(--g-soft)'] }[j.status];
  const sub = j.status === 'done' ? `${KIND[j.kind] === '深度解析' ? '深度' : KIND[j.kind]}${j.duration ? ' · ' + fmtDur(j.duration) : ''}`
    : j.status === 'running' ? `${j.stage}${j.progress > 0 ? ' · ' + j.progress + '%' : ''}`
    : j.status === 'review' ? '稿子写好了 · 等你确认'
    : j.status === 'queued' ? `排队 · 第 ${j.queuePos} 位 · ${j.eta}`
    : `${j.status === 'failed' ? '失败' : '已终止'} · ${j.failReason || ''}`;
  return (
    <div role="button" tabIndex={0} onClick={onClick} onKeyDown={e => e.key === 'Enter' && onClick()}
      className="row" style={{ gap: 12, padding: '11px 14px', borderRadius: 12, cursor: 'pointer', ...(on ? { background: 'var(--p-sel)', boxShadow: 'inset 0 0 0 2px var(--p)' } : {}) }}>
      <span style={{ width: 36, height: 36, flex: 'none', borderRadius: 10, background: ic[2], display: 'flex', alignItems: 'center', justifyContent: 'center' }}><Icon name={ic[0]} size={18} color={ic[1]} sw={j.status === 'done' ? 2.5 : 2} /></span>
      <span className="col grow" style={{ gap: 0 }}><span className="sb ell">{j.title}</span><span className="small muted ell">{sub}</span></span>
      {j.status === 'queued' && <button className="btn ghost sm" onClick={e => act(e, j, 'cancel')}>{tr("取消")}</button>}
      {j.status === 'failed' && <button className="btn soft sm" onClick={e => act(e, j, 'retry')}>{tr("重试")}</button>}
      <span className="small muted num">{j.createdAt}</span>
    </div>
  );
}

function Detail({ j, onChanged }: { j: Job; onChanged: () => void }) {
  const { works } = useSession();
  const [pushing, setPushing] = useState(false);
  const [pushed, setPushed] = useState(false);
  const [newVideoTitle, setNewVideoTitle] = useState<string | null>(null);
  const [savingTitle, setSavingTitle] = useState(false);
  const toast = useToast();
  const [tab, setTab] = useState<'title' | 'script' | 'scenes' | 'share'>(j.script?.length ? 'script' : 'title');
  const [title, setTitle] = useState(j.publishTitle || '');
  const [script, setScript] = useState((j.script || []).join('\n\n'));
  const [scenes, setScenes] = useState<Scene[]>(j.scenes || []);
  const [pick, setPick] = useState<Scene | null>(null);
  const [finding, setFinding] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [videoUrl, setVideoUrl] = useState(j.videoUrl || '');
  const [coverUrl, setCoverUrl] = useState(j.coverUrl || '');
  const [videoAction, setVideoAction] = useState<'play' | 'download' | null>(null);
  const [downloadPercent, setDownloadPercent] = useState<number>();
  const [downloadUrl, setDownloadUrl] = useState('');
  const file = useRef<HTMLInputElement>(null);
  const downloadLink = useRef<HTMLAnchorElement>(null);
  const startSave = useRef(false);
  const mounted = useRef(false);
  useEffect(() => { setScenes(j.scenes || []); }, [j.id]);
  useEffect(() => {
    mounted.current = true;
    if (LIVE && j.hasCover && j.status === 'done') void loadJobCover(j.id).then(url => {
      if (mounted.current && url) setCoverUrl(url);
    });
    return () => { mounted.current = false; };
  }, [j.id, j.hasCover, j.status]);
  useEffect(() => {
    if (startSave.current && downloadUrl && downloadLink.current) {
      startSave.current = false;
      downloadLink.current.click();
    }
  }, [downloadUrl]);

  if (j.status !== 'done') return (
    <div className="pad col" style={{ gap: 12 }}>
      <span className="h2">{j.title}</span>
      <span className="muted">{j.status === 'failed' ? '失败：' + j.failReason : j.status === 'cancelled' ? tr("已终止") : tr("还在做")}</span>
      {['running', 'queued', 'review'].includes(j.status) && <Link to={'/progress/' + j.id} className="btn">{tr("看进度")}</Link>}
    </div>
  );

  const removed = (j.scenes || []).filter(s => !scenes.some(x => x.n === s.n));
  const changes = scenes.filter(s => s.changed).length + removed.length + (script !== (j.script || []).join('\n\n') ? 1 : 0);
  const dur = j.duration || 0;
  const articleId = j.articleId;
  const canFind = can('tuwen') && !!articleId;
  const filename = `${(j.title || '新闻视频').slice(0, 30)}.mp4`;
  async function openVideo(action: 'play' | 'download') {
    if (videoAction) return;
    if (!j.hasVideo && !videoUrl) {
      toast(LIVE ? '服务器上的成片已经清理或还没生成' : '演示模式没有真视频文件');
      return;
    }
    setVideoAction(action);
    try {
      const src = videoUrl || await loadJobVideo(j.id, action === 'download' ? percent => {
        if (mounted.current) setDownloadPercent(percent);
      } : undefined);
      if (!mounted.current) return;
      if (action === 'play') {
        setPlaying(true);
        setVideoUrl(src);
      } else {
        startSave.current = true;
        setDownloadUrl(src);
      }
    } catch (error) {
      if (mounted.current) toast(error instanceof Error && error.name === 'TimeoutError'
        ? '成片下载超时，请重试。'
        : `成片读取失败，请重试。${error instanceof ApiError ? error.message : ''}`);
    } finally {
      if (mounted.current) {
        setVideoAction(null);
        setDownloadPercent(undefined);
      }
    }
  }
  function closePicker() {
    setFinding(false);
    setPick(null);
  }
  function replaceScene(scene: Scene, src: string, replacementPicture?: string) {
    setScenes(previous => previous.map(s => s.n === scene.n ? { ...s, src, replacementPicture, changed: true, type: '照片' } : s));
    closePicker();
  }
  return (
    <div className="jobs-detail-grid">
      <div className="jobs-preview">
        <div className="jobs-preview-frame">
          {videoUrl ? <video src={videoUrl} controls autoPlay={playing} poster={coverUrl || undefined} style={{ width: '100%', height: '100%' }} /> : LIVE ? (
            <>
              {coverUrl && <img src={coverUrl} alt={tr("视频封面")} style={{ width: '100%', height: '100%', objectFit: 'contain' }} />}
              {j.hasVideo ? <button className="btn ghost sm" style={{ position: 'absolute' }} disabled={!!videoAction} onClick={() => void openVideo('play')}>
                {videoAction === 'play' ? tr("正在加载视频…") : tr("播放视频")}
              </button> : !coverUrl && <span className="small" style={{ color: '#FFFFFF' }}>{tr("成片暂不可预览")}</span>}
            </>
          ) : (
            <button aria-label={tr("播放")} onClick={() => { setPlaying(!playing); toast('演示模式没有真视频'); }} style={{ width: 56, height: 56, borderRadius: 9999, border: 0, background: '#FFFFFF', color: 'var(--p)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}><Icon name="play" size={22} /></button>
          )}
          {!LIVE && !j.videoUrl && <span className="num" style={{ position: 'absolute', left: 8, bottom: 8, padding: '1px 6px', borderRadius: 6, background: '#FFFFFF', fontSize: 11, fontWeight: 600 }}>0:00 / {fmtClock(dur)}</span>}
          {videoAction === 'download' && <div className={`jobs-download-progress${videoUrl ? ' above-controls' : ''}`}>
            <progress aria-label={tr("成片下载进度")} max={100} value={downloadPercent} />
            <span>{downloadPercent === undefined ? tr("下载中") : `${downloadPercent}%`}</span>
          </div>}
        </div>
        <span className="small muted">{tr("竖屏 1080×1920 · 点全屏看清楚字幕")}</span>
      </div>
      <div className="col jobs-actions">
        <div className="col" style={{ gap: 6 }}>
          <span className="row wrap" style={{ gap: 6 }}><span className="chip c-m"><Icon name="check" size={10} sw={3} />{tr("做好了")}</span><span className="chip c-p">{tr(KIND[j.kind])}</span>{j.scriptStyle && <span className="chip c-g">{styleLabel(j.scriptStyle)}</span>}</span>
          <span style={{ fontSize: 17, lineHeight: '25px', fontWeight: 700 }}>{j.title}</span>
          <span className="small muted">{j.day === 'today' ? tr("今天") : j.day === 'yesterday' ? tr("昨天") : ''} {j.createdAt}{j.sourceUrl && <> · <a href={j.sourceUrl} target="_blank" rel="noreferrer noopener">{tr("原文 ↗")}</a></>}</span>
        </div>
        <div className="row" style={{ gap: 10 }}>
          {downloadUrl ? <a className="btn lg grow" ref={downloadLink} href={downloadUrl} download={filename}>
            <Icon name="dl" size={18} />{tr("保存视频")}</a> : <button className="btn lg grow" disabled={!!videoAction} onClick={() => void openVideo('download')}>
            <Icon name="dl" size={18} />{videoAction === 'download' ? tr("正在下载…") : tr("下载视频")}
          </button>}
          <button className="btn lg soft grow" onClick={async () => toast((await copyText(title)) ? '标题已复制' : '复制不了，请手动选中复制')}><Icon name="copy" size={18} />{tr("复制标题")}</button>
        </div>
        {LIVE && works && j.hasVideo && !j.finishedWork && (j.inWorks || pushed
          ? <Link to="/works" className="btn ghost">{tr('在作品中查看')}</Link>
          : <button className="btn soft" disabled={pushing} onClick={async () => {
              setPushing(true);
              try {
                await liveHttp.post('/jobs/' + encodeURIComponent(j.id) + '/push');
                setPushed(true); toast('已推送到作品'); onChanged();
              } catch (error) { toast(error instanceof Error ? error.message : '推送失败，请重试。'); }
              finally { setPushing(false); }
            }}>{tr(pushing ? '正在推送…' : '内部推送到作品')}</button>)}
        <Seg value={tab} onChange={setTab} options={[{ v: 'title', label: '发布标题' }, { v: 'script', label: '口播文案' }, { v: 'scenes', label: '换画面' }, { v: 'share', label: '分享图文' }]} />

        {tab === 'title' && <>
          <textarea className="in" rows={3} value={title} onChange={e => setTitle(e.target.value)} aria-label={tr("发布标题")} style={{ fontSize: 14, lineHeight: '23px' }} />
          {j.titleEditable && <button className="btn soft" onClick={() => setNewVideoTitle(j.title)}>{tr("修改成片标题")}</button>}
          <span className="small muted" style={{ textAlign: 'center' }}>{tr("下载好、复制好标题，到抖音、视频号、小红书等直接上传就行")}</span>
        </>}
        {tab === 'script' && <>
          <textarea className="in" rows={9} value={script} onChange={e => setScript(e.target.value)} aria-label={tr("口播文案")} style={{ fontSize: 14, lineHeight: '23px' }} />
          <button className="btn soft" disabled={!script.trim()} onClick={async () => toast((await copyText(script)) ? '完整口播已复制' : '复制不了，请手动选中复制')}><Icon name="copy" size={16} />{tr("复制完整口播")}</button>
          <span className="small muted">{tr("改了文案要重新配音和剪辑，画面尽量保留。")}</span>
        </>}
        {tab === 'scenes' && j.scenesNote && !scenes.length && <div className="note">{j.scenesNote}</div>}
        {tab === 'scenes' && (scenes.length > 0 || !j.scenesNote) && <>
          {j.scenesNote && <div className="note">{j.scenesNote}</div>}
          <span className="small muted">{tr("视频里的") + " "}{scenes.length}{tr("个画面。点画面：换成本地图片")}{canFind ? tr("、换成一键找到的图") : ''}{tr("，或删掉")}</span>
          <div className="jobs-scenes">
            {scenes.map((s, i) => (
              <button key={s.n} type="button" onClick={() => setPick(s)} className="col" style={{ gap: 3, border: 0, background: 'none', padding: 0, textAlign: 'left' }}>
                <Thumb w="100%" h={0} i={i} src={s.src} style={{ aspectRatio: '9/16', height: 'auto', outline: s.changed ? '3px solid var(--p)' : 'none', outlineOffset: -3 }} />
                <span className="small b">{s.type}{s.changed && <span className="chip c-p" style={{ marginLeft: 4 }}>{tr("已换")}</span>}</span><span className="small muted">{s.sec}{tr("秒")}</span>
              </button>
            ))}
          </div>
        </>}
        {tab === 'share' && <ShareText j={j} />}

        {changes > 0 && (
          <div className="tip row wrap" style={{ gap: 10 }}>
            <span className="grow"><b>{changes}{tr("处改动")}</b>：{[...scenes.filter(s => s.changed).map(s => `第 ${s.n} 个画面换了`), ...removed.map(s => `第 ${s.n} 个画面删了`)].join('、')}{script !== (j.script || []).join('\n\n') ? (scenes.some(s => s.changed) || removed.length ? '，' : '') + '口播改了' : tr("，口播不变")}。</span>
            <button className="btn ghost sm" disabled={submitting} onClick={() => { setScenes(j.scenes || []); setScript((j.script || []).join('\n\n')); }}>{tr("撤销")}</button>
            <button className="btn sm" disabled={submitting} onClick={() => setConfirming(true)}>{tr("按改动重新生成")}</button>
          </div>
        )}
      </div>
      {newVideoTitle !== null && <Modal title={tr("修改成片标题")} onClose={() => { if (!savingTitle) setNewVideoTitle(null); }}
        actions={<button className="btn" disabled={savingTitle || !newVideoTitle.trim() || newVideoTitle.trim() === j.title}
          onClick={async () => {
            setSavingTitle(true);
            try {
              const result = await liveHttp.post<{ id: string }>(`/jobs/${encodeURIComponent(j.id)}/rescript`, { title: newVideoTitle.trim() });
              setNewVideoTitle(null);
              onChanged();
              go('/progress/' + result.id);
            } catch (error) {
              toast(error instanceof Error ? error.message : '标题修改提交失败，请重试。');
            } finally { setSavingTitle(false); }
          }}>{tr(savingTitle ? "正在提交…" : "按新标题重新生成")}</button>}>
        <input className="in" aria-label={tr("成片标题")} maxLength={100} value={newVideoTitle} disabled={savingTitle}
          onChange={event => setNewVideoTitle(event.target.value)} />
        <p className="small muted">{tr("沿用原口播文案和素材，重新生成封面和成片。")}</p>
      </Modal>}
      {confirming && <ConfirmRerender job={j} onClose={() => setConfirming(false)}
        onConfirm={async (generationSettings) => {
          setSubmitting(true);
          try {
            const next = await api.regenerate(j.id, { script, scenes, generationSettings });
            onChanged();
            go('/progress/' + next.id);
          } finally { setSubmitting(false); }
        }} />}
      <input ref={file} type="file" accept="image/*" hidden onChange={e => {
        const f = e.target.files?.[0]; if (!f || !pick) return;
        replaceScene(pick, URL.createObjectURL(f)); e.target.value = '';
      }} />
      {pick && (
        <Modal title={`第 ${pick.n} 个画面 · ${pick.type} · ${pick.sec}秒`} onClose={closePicker} actions={<button className="btn ghost" onClick={closePicker}>{tr("关闭")}</button>}>
          {finding && articleId ? <FoundPictures articleId={articleId} select={(src, id) => replaceScene(pick, src, id)} /> : <div className="col" style={{ gap: 8 }}>
            <button className="btn ghost" onClick={() => file.current?.click()}><Icon name="upload" size={16} />{tr("换成本地图片")}</button>
            {canFind && <button className="btn ghost" onClick={() => setFinding(true)}><Icon name="image" size={16} />{tr("一键找图")}</button>}
            <button className="btn warn" disabled={scenes.length <= 1} onClick={() => { setScenes(scenes.filter(s => s.n !== pick.n)); closePicker(); toast('已移除画面，口播时长不变'); }}>{tr("删掉这个画面")}</button>
          </div>}
        </Modal>
      )}
    </div>
  );
}

function FoundPictures({ articleId, select }: { articleId: string; select: (src: string, id: string) => void }) {
  const { data, error, reload } = useAsync(() => api.findImages(articleId), [articleId]);
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return <div className="note">{tr("正在找图，可以先关闭，稍后再回来选。")}</div>;
  const usable = data.images.filter(image => !!image.src);
  if (!usable.length) return <Empty>{tr("没有找到可用的图片，可以换成本地图片。")}</Empty>;
  return <div className="col" style={{ gap: 8, maxHeight: '55vh', overflowY: 'auto' }}>
    <span className="small muted">{data.note}</span>
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0,1fr))', gap: 8 }}>
      {usable.map(({ id, src, from }, i) => src && <button key={id} className="btn ghost" style={{ height: 'auto', minWidth: 0, display: 'block', padding: 4 }} aria-label={`选择第 ${i + 1} 张图`} onClick={() => select(src, id)}>
        <Thumb src={src} i={i} w="100%" h={75} />
        <span className="small muted ell">{from}</span>
      </button>)}
    </div>
  </div>;
}

function ShareText({ j }: { j: Job }) {
  const toast = useToast();
  const { me } = useSession();
  const brand = me?.workspace.signoff;
  const [t, setT] = useState(`${j.title}\n\n${(j.script || []).join('\n\n')}${brand ? '\n\n#' + brand : ''}`);
  return <>
    <textarea className="in" rows={8} value={t} onChange={e => setT(e.target.value)} aria-label={tr("图文文案")} style={{ fontSize: 13, lineHeight: '21px' }} />
    <button className="btn soft" onClick={async () => toast((await copyText(t)) ? '图文文案已复制' : '复制不了，请手动选中复制')}><Icon name="copy" size={16} />{tr("复制图文文案")}</button>
    {j.articleId && <Link to={`/work/${j.articleId}?mode=text`} className="small sb">{tr("去工作台生成新闻稿、选写法和配图 →")}</Link>}
  </>;
}
