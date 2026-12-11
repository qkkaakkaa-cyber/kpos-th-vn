import { useRef, useState } from 'react';
import { Empty, ErrorBox, Loading, Modal, Seg, Thumb, copyText, useAsync, useInterval, useToast } from '../../shared/ui';
import { LIVE } from '../api';
import { BASE, http, media } from '../live';
import { ApiError } from '../../shared/http';
import { tr } from '../locale';
import { useSession } from '../session';
import { WorkPointsLabel, WorkPointsRoute, WorkUploadPoints } from './WorkPoints';

type Share = { by: string; platform: string | null; at: string | null };
type WorkItem = { id: string; title: string; uploader: string; tag?: string; day: string; days_left: number; seconds: number; pushed: boolean;
  review: { state: string; items: { key: string; label: string; state: string; note: string }[] };
  shares: Share[]; share_handoffs?: Share[]; video_bytes: number;
  grade?: { score?: number | null }; points?: Parameters<typeof WorkPointsLabel>[0]['points'] | null;
  weixiang_review?: { revision: string; notice: string } | null;
  can_share?: boolean; can_correct_publication?: boolean; not_adopted?: boolean; not_adopted_reason?: string | null };
type WorkList = { works: WorkItem[]; can_share: boolean; platforms: string[]; mine: { today: number; today_published: number } };
type Days = '1' | '3' | '7';
type Show = 'all' | 'mine' | 'unpublished' | 'published' | 'not_adopted';
type Part = { offset: number; receipt?: { upload_id: string } | null };
type PublishChannel = { id: string; name: string; platform: string };
type PublishResult = { id: string; platform?: string; state: string; error?: string | null; permalink?: string | null };
type DouyinPublication = { configured: false } | {
  configured: true;
  account_name: string;
  channel: string;
  revision: string;
  checks: string[];
  can_approve: boolean;
  registered: boolean;
  result: PublishResult | null;
};

const partSize = 48 * 1024 * 1024;
const maxSize = 200 * 1024 * 1024;
const statuses: Record<string, string> = { checking: '检查中', pass: '通过', warn: '需人工审核', look: '需人工审核', block: '需人工审核', error: '需人工审核' };
const adoptionReasons = [
  { id: 'poor_quality', label: '画质不佳' },
  { id: 'duplicate_content', label: '内容重复' },
  { id: 'old_news', label: '旧闻' },
  { id: 'other', label: '其他' },
] as const;
type AdoptionReason = (typeof adoptionReasons)[number]['id'];
const workPath = (id: string) => '/works/' + encodeURIComponent(id);
const historyTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Bangkok', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});

const publishStates: Record<string, string> = {
  sending: '正在提交', submitted: '平台处理中', published: '已发布', draft: '已保存草稿',
  assistant_waiting: '等待领取', assistant_receiving: '正在接收', assistant_received: '已接收',
  assistant_queued: '等待上传', assistant_uploading: '正在上传', assistant_saved: '已保存到视频号草稿箱',
  assistant_scheduled: '已安排发布', assistant_paused: '上传已暂停', assistant_review: '请到视频号草稿箱核对',
  assistant_published: '小红书已发布', assistant_failed: '交接或上传失败',
};
const publishPlatforms: Record<string, string> = {
  weixiang: '狗子助手', facebook: 'Facebook', x: 'X', youtube: 'YouTube',
  tiktok: 'TikTok', 'tiktok-business': 'TikTok', douyin: '抖音',
};

function DouyinPost({ id, title, disabled }: { id: string; title: string; disabled: boolean }) {
  const path = workPath(id) + '/douyin';
  const channel = useAsync(() => http.get<DouyinPublication>(path), [id]);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const data = channel.data;
  const result = data?.configured ? data.result : null;
  useInterval(channel.reload, result?.state === 'sending' && !sending ? 4_000 : null);

  async function post() {
    if (!data?.configured || sending) return;
    const lines = ['发布到抖音账号「' + data.account_name + '」', title];
    if (data.checks.length) lines.push('请核对成片并确认通过', ...data.checks);
    if (!window.confirm(lines.join('\n'))) return;
    setSending(true);
    setError('');
    try {
      await http.post<DouyinPublication>(path, {
        channel: data.channel, revision: data.revision, confirmed: true, review_confirmed: data.checks.length > 0,
      });
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '提交抖音失败。');
    } finally {
      setSending(false);
      channel.reload();
    }
  }

  if (channel.error) return <small role="status">无法读取抖音发布状态。 <button type="button" onClick={channel.reload}>重试</button></small>;
  if (!data) return null;
  if (!data.configured) return <small>当前工作区尚未绑定抖音直发账号。</small>;
  const needsAdmin = data.checks.length > 0 && !data.can_approve;
  return <section className="col">
    <div className="row wrap">
      <button type="button" className="btn soft" onClick={() => void post()}
        disabled={disabled || sending || needsAdmin || data.registered || (!!result && result.state !== 'failed')}>
        {sending ? '正在提交…' : '发布到抖音'}
      </button>
      <small>{data.account_name}</small>
    </div>
    {needsAdmin && <small role="status">需管理员审核 · {data.checks.join('、')}</small>}
    {data.registered && <small role="status">已有抖音发布登记，请先核对平台作品。</small>}
    {result && <small role="status">
      {result.state === 'submitted' ? '抖音已受理，等待平台审核' : publishStates[result.state] ?? '请核对发布状态'}
      {result.error && ' · ' + result.error}
    </small>}
    {error && <small role="alert">{error}</small>}
  </section>;
}

function WorkPublication({ id, title, work, disabled, onReviewed }: {
  id: string; title: string; work: WorkItem; disabled: boolean; onReviewed: () => void;
}) {
  const query = new URLSearchParams({ task_id: id, assistant_receipts: '1' });
  const destinations = useAsync(() => http.get<{ channels: PublishChannel[]; assistant?: boolean; notice?: string }>(
    '/postiz/channels?' + query), [id]);
  const history = useAsync(() => http.get<{ items: PublishResult[] }>('/postiz/publications?' + query), [id]);
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [sending, setSending] = useState(false);
  const [notice, setNotice] = useState('');
  const enabled = destinations.data?.channels.filter(channel => !excluded.has(channel.id)) ?? [];
  const assistant = destinations.data?.assistant === true;
  const canPublish = work.review.state === 'pass' || work.review.state === 'look';
  const pending = history.data?.items.some(row => ['sending', 'submitted', 'assistant_waiting', 'assistant_receiving',
    'assistant_received', 'assistant_queued', 'assistant_uploading'].includes(row.state));
  useInterval(history.reload, pending && !sending ? 8_000 : null);

  async function approveAssistant() {
    const review = work.weixiang_review;
    if (!review || sending || !window.confirm(review.notice + '\n\n确认已核对当前成片，并只放行给狗子助手？')) return;
    setSending(true);
    setNotice('');
    try {
      const job = await http.post<{ state: string }>(workPath(id) + '/weixiang/approve',
        { revision: review.revision, confirmed: true });
      setNotice(job.state === 'received' ? '已通过人工审核，狗子助手已有接收记录。' : '已通过人工审核，等待狗子助手领取。');
      history.reload();
      onReviewed();
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '未能放行，请重试。');
    } finally {
      setSending(false);
    }
  }

  async function submit() {
    if (sending || !canPublish || (!enabled.length && !assistant)) return;
    const reviewConfirmed = work.review.state === 'look';
    const review = work.review.items.filter(item => item.state === 'look' || item.state === 'block')
      .map(item => item.note ? item.label + '：' + item.note : item.label);
    const accounts = enabled.map(channel => channel.name).concat(assistant ? ['狗子助手'] : []);
    if (!window.confirm([...review, '确认发布到 ' + accounts.join('、') + '？'].join('\n'))) return;
    setSending(true);
    setNotice('');
    try {
      const result = await http.post<{ items: PublishResult[] }>('/postiz/publications', {
        task_id: id, title: work.title, message: title, pictures: [], channels: enabled.map(channel => channel.id),
        review_confirmed: reviewConfirmed, assistant_receipts: true,
      });
      setNotice(result.items.filter(row => !row.id).map(row => row.error).filter(Boolean).join(' · '));
      history.reload();
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '提交发布失败，请重试。');
    } finally {
      setSending(false);
    }
  }

  return <section className="col">
    {work.weixiang_review && <div className="col">
      <small role="status">{work.weixiang_review.notice}</small>
      <div><button type="button" className="btn soft" disabled={disabled || sending || work.review.state === 'checking'}
        onClick={() => void approveAssistant()}>人工审核通过 · 交给狗子助手</button></div>
    </div>}
    <div className="row wrap">
      <button type="button" className="btn soft" disabled={disabled || sending || !canPublish || (!enabled.length && !assistant)}
        onClick={() => void submit()}>{sending ? '正在提交…' : '一键发布'}</button>
      {assistant && <small>包含狗子助手</small>}
      {!!destinations.data?.channels.length && <details>
        <summary>选择发布账号</summary>
        {destinations.data.channels.map(channel => <label className="row" key={channel.id}>
          <input type="checkbox" disabled={sending} checked={!excluded.has(channel.id)}
            onChange={event => {
              const include = event.currentTarget.checked;
              setExcluded(previous => {
                const next = new Set(previous);
                if (include) next.delete(channel.id); else next.add(channel.id);
                return next;
              });
            }} />
          {channel.name}
        </label>)}
      </details>}
    </div>
    {destinations.error && <small role="alert">暂时无法读取发布账号。 <button type="button" onClick={destinations.reload}>重试</button></small>}
    {(notice || destinations.data?.notice) && <small role="status">{notice || destinations.data?.notice}</small>}
    {history.error && <small role="alert">暂时无法刷新发布记录。 <button type="button" onClick={history.reload}>重试</button></small>}
    {history.data?.items.map(row => <small key={row.id}>
      {publishPlatforms[row.platform ?? ''] ?? '平台'} · {publishStates[row.state] ?? '请核对发布状态'}
      {row.error && ' · ' + row.error}
      {row.permalink?.startsWith('https://') && <> · <a href={row.permalink} target="_blank" rel="noreferrer">查看作品</a></>}
    </small>)}
  </section>;
}

async function uploadWork(file: File, key: string, progress: (value: number) => void) {
  const path = '/uploads/work-parts/' + key;
  const token = http.getToken();
  const checkSession = () => {
    if (!token || http.getToken() !== token) throw new Error('登录已变更，请重新上传。');
  };
  let part = await http.get<Part>(path, { timeoutMs: 15_000 });
  while (!part.receipt && part.offset < file.size) {
    checkSession();
    const offset = part.offset;
    const payload = new FormData();
    payload.append('file', file.slice(offset, offset + partSize), file.name);
    const response = await fetch(BASE + path, { method: 'POST', body: payload,
      signal: AbortSignal.timeout(180_000), headers: { Authorization: 'Bearer ' + token,
        'X-KPOS-Upload-Size': String(file.size), 'X-KPOS-Upload-Offset': String(offset) } });
    const body = await response.json().catch(() => null);
    if (!response.ok) throw new ApiError(response.status, body?.message || body?.error || '作品上传失败，请重试。');
    if (!body?.receipt && !(body?.offset > offset && body.offset <= file.size)) throw new Error('上传进度异常，请重试。');
    part = body;
    progress(Math.round(100 * part.offset / file.size));
  }
  checkSession();
  if (!part.receipt?.upload_id) throw new Error('服务器尚未确认文件，请重试上传。');
  await http.post('/jobs/import', { upload_id: part.receipt.upload_id, original_filename: file.name });
}

export function Works() {
  return <WorkPointsRoute><WorksList /></WorkPointsRoute>;
}

function WorksList() {
  const [days, setDays] = useState<Days>('1');
  const [show, setShow] = useState<Show>('all');
  const [selected, setSelected] = useState<string>();
  const [upload, setUpload] = useState('');
  const [pointsRevision, setPointsRevision] = useState(0);
  const [error, setError] = useState<Error>();
  const pending = useRef<{ file: File; key: string }[]>([]);
  const running = useRef(false);
  const list = useAsync(() => LIVE ? http.get<WorkList>('/works?' + new URLSearchParams({ days, show }), { timeoutMs: 15_000 })
    : Promise.resolve({ works: [], can_share: false, platforms: [], mine: { today: 0, today_published: 0 } }), [days, show]);
  const visibleWorks = list.data?.works.filter(work => show !== 'unpublished' || work.shares.length === 0);
  useInterval(list.reload, LIVE ? 12_000 : null);

  async function send() {
    if (running.current) return;
    running.current = true;
    setError(undefined);
    try {
      while (pending.current.length) {
        const { file, key } = pending.current[0];
        setUpload(file.name + ' · 0%');
        try {
          await uploadWork(file, key, value => setUpload(value === 100 ? file.name + ' · 正在登记作品' : file.name + ' · ' + value + '%'));
        } catch (failure) {
          if (!(failure instanceof ApiError) || failure.status !== 409 || !failure.message.includes('已上传')) throw failure;
          setError(failure);
        }
        pending.current.shift();
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure : new Error('作品上传失败。'));
    } finally {
      running.current = false;
      setUpload('');
      list.reload();
      setPointsRevision(revision => revision + 1);
    }
  }

  return <>
    <header className="top"><h1>{tr('作品')}</h1><button className="btn ghost" onClick={list.reload}>{tr('刷新')}</button></header>
    <div className="center"><div className="inner">
      <div className="card pad col">
        {LIVE && <WorkUploadPoints revision={pointsRevision} />}
        {LIVE && <label>{tr('上传已剪好的作品')} <input type="file" aria-label={tr('上传已剪好的作品')} accept="video/*,.mov,.mp4,.m4v,.webm,.mkv" multiple disabled={!!upload} onChange={event => {
          const files = Array.from(event.currentTarget.files ?? []);
          event.currentTarget.value = '';
          if (!files.length) return;
          if (files.some(file => !file.size || file.size > maxSize)) { setError(new Error('请选择不超过 200 MB 的有效视频。')); return; }
          if (running.current) return;
          pending.current = files.map(file => ({ file, key: Array.from(crypto.getRandomValues(new Uint8Array(32)), byte => byte.toString(16).padStart(2, '0')).join('') }));
          void send();
        }} /></label>}
        {upload && <span role="status">{upload}</span>}
        {error && <ErrorBox error={error} retry={pending.current.length ? send : undefined} />}
        {list.data && <small>{tr('我今天计入')} {list.data.mine.today} · {tr('已发布')} {list.data.mine.today_published}</small>}
      </div>
      <div className="row wrap">
        <Seg value={days} onChange={value => { setDays(value); setSelected(undefined); }} options={[{v:'1',label:tr('今天')},{v:'3',label:tr('3 天内')},{v:'7',label:tr('7 天内')}]} />
        <Seg value={show} onChange={value => { setShow(value); setSelected(undefined); }} options={[{v:'all',label:tr('全部')},{v:'mine',label:tr('我的')},{v:'unpublished',label:tr('未发布')},{v:'published',label:tr('已发布')},{v:'not_adopted',label:tr('未采纳')}]} />
      </div>
      {list.error ? <ErrorBox error={list.error} retry={list.reload} /> : !list.data ? <Loading rows={5} /> :
        !visibleWorks?.length ? <Empty>{tr('暂无作品')}</Empty> : <div className="card">
          {visibleWorks.map(work => <WorkRow key={work.id} work={work} open={selected === work.id} toggle={() => setSelected(selected === work.id ? undefined : work.id)}
            platforms={list.data!.platforms} onChanged={list.reload} />)}
        </div>}
    </div></div>
  </>;
}

function WorkRow({ work, open, toggle, platforms, onChanged }: { work: WorkItem; open: boolean; toggle: () => void; platforms: string[]; onChanged: () => void }) {
  const cover = useAsync(() => media(workPath(work.id) + '/cover').catch(() => null), [work.id, work.review.state]);
  const reason = adoptionReasons.find(entry => entry.id === work.not_adopted_reason);
  return <div style={{ borderBottom: '1px solid var(--line)' }}>
    <button className="btn ghost row" type="button" aria-expanded={open} onClick={toggle} style={{ width: '100%', height: 'auto', padding: 12, justifyContent: 'flex-start', whiteSpace: 'normal', textAlign: 'left' }}>
      <span style={work.not_adopted ? { filter: 'grayscale(1)', opacity: 0.65 } : undefined}>
        <Thumb w={60} h={70} src={cover.data} />
      </span>
      <span className="col">{work.not_adopted
        ? <strong className="muted"><s>{work.title || tr('作品')}</s></strong>
        : <strong>{work.title || tr('作品')}</strong>}
        <small className="muted">{work.uploader} · {work.day} · {work.seconds}{tr('秒')} · {tr('剩余')} {work.days_left}{tr('天')}</small>
        <small>{(work.tag === '自动采集' || work.tag === '自动现场') && tr(work.tag) + ' · '}{work.pushed && tr('内部推送') + ' · '}{tr(statuses[work.review.state] || work.review.state)}{' · ' + tr(work.shares.length ? '已发布' : '未发布')}{work.not_adopted && ' · ' + tr('未采纳')}{work.not_adopted && reason && ' · ' + tr(reason.label)}</small>
      </span>
    </button>
    {open && <WorkDetail id={work.id} reviewState={work.review.state} notAdopted={work.not_adopted} platforms={platforms} onChanged={onChanged} />}
  </div>;
}

function WorkDetail({ id, reviewState, notAdopted, platforms, onChanged }: {
  id: string; reviewState: string; notAdopted?: boolean; platforms: string[]; onChanged: () => void;
}) {
  const path = workPath(id);
  const detail = useAsync(() => http.get<WorkItem>(path), [id, reviewState, notAdopted]);
  const work = detail.data;
  const { me } = useSession();
  const toast = useToast();
  const [asset, setAsset] = useState<{ url: string; action: 'play' | 'download' }>();
  const [downloaded, setDownloaded] = useState('');
  const [downloadProgress, setDownloadProgress] = useState<number>();
  const [busy, setBusy] = useState(false);
  const [platform, setPlatform] = useState('');
  const [platformToRemove, setPlatformToRemove] = useState<string>();
  const [error, setError] = useState<Error>();
  async function action(fn: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError(undefined);
    try { await fn(); } catch (failure) { setError(failure instanceof Error ? failure : new Error('操作失败。')); }
    finally { setBusy(false); }
  }
  if (detail.error) return <ErrorBox error={detail.error} retry={detail.reload} />;
  if (!work) return <Loading rows={2} />;
  const alreadyPublished = new Set(work.shares.map(entry => entry.platform || '其他'));
  const history = [
    ...(work.share_handoffs ?? []).map(entry => ({ ...entry, action: '已分享' })),
    ...work.shares.map(entry => ({ ...entry, action: '已发布' })),
  ].sort((a, b) => (Date.parse(b.at ?? '') || 0) - (Date.parse(a.at ?? '') || 0));
  const brandTag = me?.workspace.id === 'th' || me?.workspace.id === 'vn' ? '#' + me.workspace.name : '';
  const title = brandTag && work.title.trim() && !work.title.includes(brandTag)
    ? work.title + ' ' + brandTag : work.title;
  function changeAdoption(reason?: AdoptionReason) {
    return action(async () => {
      const updated = await http.put<WorkItem>(path + '/adoption', { not_adopted: !!reason, reason });
      detail.setData(updated);
      setPlatform('');
      onChanged();
    });
  }
  return <div className="pad col" style={{ gap: 10 }}>
    <strong>{tr('作品检查')}</strong>
    {work.review.items.map(check => <span key={check.key} className="small">{check.label} · {tr(statuses[check.state] || check.state)}{check.note && ' · ' + check.note}</span>)}
    {work.grade?.score != null && <span>评分 {work.grade.score} / 100</span>}
    {work.points && <WorkPointsLabel points={work.points} />}
    {history.length > 0 && <section className="col">
      <strong>{tr('分享与发布记录')}</strong>
      {history.map((entry, i) => <small key={i}>
        {entry.by} · {tr(entry.action)} · {entry.platform ?? tr('其他')}
        {entry.at && Number.isFinite(Date.parse(entry.at)) && ' · ' + historyTime.format(new Date(entry.at))}
      </small>)}
      {work.can_correct_publication && alreadyPublished.size > 0 && <details>
        <summary>{tr('更正发布登记')}</summary>
        <div className="row wrap">
          {platforms.filter(value => alreadyPublished.has(value)).map(value =>
            <button key={value} type="button" className="btn ghost" disabled={busy} onClick={() => setPlatformToRemove(value)}>{tr(value)}</button>,
          )}
        </div>
      </details>}
    </section>}
    {platformToRemove && <Modal title={tr('更正发布登记')} onClose={() => setPlatformToRemove(undefined)}
      actions={<>
        <button type="button" className="btn ghost" onClick={() => setPlatformToRemove(undefined)}>{tr('取消')}</button>
        <button type="button" className="btn" disabled={busy} onClick={() => {
          const target = platformToRemove;
          setPlatformToRemove(undefined);
          void action(async () => {
            detail.setData(await http.del<WorkItem>(path + '/shares/' + encodeURIComponent(target)));
            onChanged();
          });
        }}>{tr('撤销登记')}</button>
      </>}>
      <p>{tr(platformToRemove)} · {tr('只更正作品里的登记，平台上的帖子需在原平台处理。')}</p>
    </Modal>}
    {work.can_share && work.shares.length === 0 && (work.not_adopted
      ? <div className="row"><button className="btn ghost" disabled={busy} onClick={() => void changeAdoption()}>{tr('恢复计入')}</button></div>
      : <section className="col">
        <strong>{tr('标记未采纳')}</strong>
        <div className="row wrap">{adoptionReasons.map(reason =>
          <button key={reason.id} className="btn ghost" disabled={busy} onClick={() => void changeAdoption(reason.id)}>{tr(reason.label)}</button>,
        )}</div>
      </section>)}
    <div className="row wrap">
        <button className="btn soft" disabled={busy} onClick={() => void action(async () => {
          if (downloaded) { setAsset({ url: downloaded, action: 'play' }); return; }
          const ticket = await http.post<{ ticket: string }>(path + '/preview');
          setAsset({ url: BASE + path + '/preview?' + new URLSearchParams({ ticket: ticket.ticket }), action: 'play' });
        })}>{tr('播放')}</button>
      {work.can_share && <>
        <button className="btn soft" disabled={busy} onClick={() => void action(async () => {
          setDownloadProgress(0);
          try {
            const latest = await http.get<WorkItem>(path);
            if (!latest.can_share) throw new Error('没有作品下载权限。');
            const url = await media(path + '/video', setDownloadProgress, latest.video_bytes);
            setDownloaded(url);
            setAsset({ url, action: 'download' });
          } finally { setDownloadProgress(undefined); }
        })}>{tr('准备下载')}</button>
        <button className="btn ghost" onClick={async () => toast(await copyText(title) ? '标题已复制' : '请手动复制标题')}>{tr('复制标题')}</button>
      </>}
    </div>
    {asset?.action === 'play' && <video controls controlsList="nodownload" src={asset.url} style={{ maxWidth: '100%', width: 460 }} />}
    {work.can_share && <>
      {downloadProgress !== undefined && <progress aria-label={tr('正在下载')} value={downloadProgress} max={100} />}
      {asset?.action === 'download' && <a className="btn" href={asset.url} download={work.title + '.mp4'}>{tr('保存视频')}</a>}
      {!work.not_adopted && me?.workspace.id === 'th' &&
        <WorkPublication key={id} id={id} title={title} work={work} disabled={busy} onReviewed={detail.reload} />}
      {LIVE && !work.not_adopted && (me?.workspace.id === 'th' || me?.workspace.id === 'vn') &&
        work.review.state !== 'checking' && <DouyinPost key={id} id={id} title={work.title} disabled={busy} />}
      {!work.not_adopted && <div className="row wrap">
        <select aria-label={tr('发布平台')} disabled={work.review.state === 'checking'} value={platform} onChange={event => setPlatform(event.currentTarget.value)}>
          <option value="">{tr('选择发布平台')}</option>
          {platforms.filter(value => !alreadyPublished.has(value)).map(value => <option key={value} value={value}>{value}</option>)}
        </select>
        <button className="btn" disabled={busy || !platform || alreadyPublished.has(platform) || work.review.state === 'checking'} onClick={() => void action(async () => {
          const updated = await http.post<WorkItem>(path + '/shares', { platform, confirmed: true });
          detail.setData(updated); setPlatform(''); onChanged();
        })}>{tr('确认已发布')}</button>
      </div>}
    </>}
    {error && <ErrorBox error={error} />}
  </div>;
}
