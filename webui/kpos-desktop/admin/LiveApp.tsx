import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { Icon, KMark } from '../shared/icons';
import { ApiError } from '../shared/http';
import { go, Link, useRoute } from '../shared/router';
import { copyText, Empty, ErrorBox, KIND, Loading, Modal, StatusChip, ToastHost, useAsync, useToast } from '../shared/ui';

type Workspace = { id: string; name: string; prefix: string };
type Profile = { name: string; workspaces: Workspace[] };
type Staff = { id: string; code: string; name: string; active: boolean; expired: boolean; expiresAt: string | null; lastLogin: string | null; canShareWorks?: boolean };
type Job = { id: string; title: string; status: string; kind: string; createdAt: string; staffCode?: string | null };
type Audit = { code: string; ip: string; event: string; time: string };
type Blocked = { ip: string; reason: string; created_at: string };
type StaffAction = 'kick' | 'disable' | 'enable';
const ACTION_LABEL: Record<StaffAction, string> = { kick: '踢下线', disable: '停用', enable: '启用' };
const EXPIRED = 'kpos:admin-session-expired';
const date = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Bangkok', dateStyle: 'short', timeStyle: 'short' });

function time(value?: string | null) {
  const timestamp = value ? Date.parse(value) : NaN;
  return Number.isFinite(timestamp) ? date.format(timestamp) : '—';
}

async function request<T>(path: string, body?: object): Promise<T> {
  const response = await fetch('/admin-api' + path, {
    credentials: 'same-origin',
    method: body ? 'POST' : 'GET',
    headers: body ? { Accept: 'application/json', 'Content-Type': 'application/json' } : { Accept: 'application/json' },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.headers.get('content-type')?.includes('application/json')) {
    throw new ApiError(503, '管理接口暂时无法连接。');
  }
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 401 && path !== '/auth/login') window.dispatchEvent(new Event(EXPIRED));
    throw new ApiError(response.status, result.error || '操作失败，请重试。');
  }
  return result;
}

function workspaceUrl(workspace: Workspace, operation: string) {
  return '/workspaces/' + workspace.id + '/' + operation;
}

function useRows<T>(workspace: Workspace, operation: string) {
  return useAsync(() => request<{ items: T[] }>(workspaceUrl(workspace, operation)), [workspace.id, operation]);
}

const NAV = [
  ['overview', 'gauge', '概览'],
  ['jobs', 'film', '剪辑记录'],
  ['news-brain', 'layers', '新闻大脑'],
  ['publishing', 'film', '一键发布'],
  ['accounts', 'users', '员工账号'],
  ['audit', 'doc', '登录记录'],
  ['ips', 'shield', 'IP 封禁'],
] as const;

export function LiveAdminApp() {
  const { path } = useRoute();
  const [profile, setProfile] = useState<Profile | null>(null);
  const [ready, setReady] = useState(false);
  const [workspaceId, setWorkspaceId] = useState('');
  const [startupError, setStartupError] = useState<Error | null>(null);
  const [signingOut, setSigningOut] = useState(false);
  const [logoutError, setLogoutError] = useState('');

  useEffect(() => {
    const expire = () => { setProfile(null); go('/login'); };
    window.addEventListener(EXPIRED, expire);
    request<Profile>('/me').then(setProfile).catch(error => {
      if (!(error instanceof ApiError) || error.status !== 401) setStartupError(error);
    }).finally(() => setReady(true));
    return () => window.removeEventListener(EXPIRED, expire);
  }, []);

  async function signOut() {
    setSigningOut(true);
    setLogoutError('');
    try {
      await request('/auth/logout', {});
      setProfile(null);
      go('/login');
    } catch (error) {
      setLogoutError((error as Error).message);
    } finally {
      setSigningOut(false);
    }
  }

  if (!ready) return <Loading rows={3} />;
  if (!profile) return <Login startupError={startupError} onLogin={value => {
    setProfile(value);
    setStartupError(null);
    go(location.pathname.startsWith('/admin-api/console') ? '/news-brain' : '/overview');
  }} />;
  const workspace = profile.workspaces.find(w => w.id === workspaceId) || profile.workspaces[0];
  const defaultPage = location.pathname.startsWith('/admin-api/console') ? 'news-brain' : 'overview';
  const active = NAV.find(([key]) => key === (path === '/' ? defaultPage : path.slice(1))) || NAV[0];
  const navigation = NAV.filter(([key]) => key !== 'publishing' || workspace.id === 'th');
  let content: ReactNode;
  switch (active[0]) {
    case 'accounts': content = <Accounts workspace={workspace} />; break;
    case 'jobs': content = <Jobs workspace={workspace} />; break;
    case 'news-brain': content = <NewsBrainSettings workspace={workspace} />; break;
    case 'publishing': content = workspace.id === 'th' ? <PostizSettings /> : <Empty>一键发布目前仅对泰国中文社开放。</Empty>; break;
    case 'audit': content = <AuditLog workspace={workspace} />; break;
    case 'ips': content = <IpRules workspace={workspace} />; break;
    default: content = <Overview workspace={workspace} />;
  }
  return <ToastHost>
    <div className="app admin-shell">
      <aside className="side adm" aria-label="总后台菜单">
        <div className="brand"><KMark bg="#FFFFFF" fg="#2E2552" /><span>KPOS<small>中文社传媒 · 总后台</small></span></div>
        <div className="navgap" />
        {navigation.map(([key, icon, label]) => <Link key={key} to={'/' + key} className={'nav' + (key === active[0] ? ' on' : '')}><Icon name={icon} />{label}</Link>)}
        <a className="nav" href="/mika?legacy=1"><Icon name="layers" />配音、模型与系统设置</a>
        <button className="nav" style={{ marginTop: 'auto' }} disabled={signingOut} onClick={signOut}><Icon name="logout" />退出</button>
        {logoutError && <p role="alert" className="small">{logoutError}</p>}
      </aside>
      <main className="main">
        <header className="top"><h1>{active[2]}</h1><div className="right">
          <select className="in" aria-label="工作区" value={workspace.id} onChange={e => setWorkspaceId(e.target.value)}>
            {profile.workspaces.map(w => <option value={w.id} key={w.id}>{w.name} · {w.prefix}</option>)}
          </select>
          <span className="who"><span className="av">管</span>{profile.name}</span>
        </div></header>
        <div className="body" key={workspace.id + active[0]}>{content}</div>
      </main>
      <nav className="admin-mobile-nav" aria-label="管理后台底部菜单">
        {navigation.map(([key, icon, label]) => <Link key={key} to={'/' + key} className={key === active[0] ? 'on' : ''}>
          <Icon name={icon} size={17} />{label}
        </Link>)}
        <a href="/mika?legacy=1"><Icon name="layers" size={17} />系统设置</a>
        <button type="button" disabled={signingOut} onClick={signOut}><Icon name="logout" size={17} />退出</button>
        {logoutError && <span role="alert">{logoutError}</span>}
      </nav>
    </div>
  </ToastHost>;
}

function Login({ startupError, onLogin }: { startupError: Error | null; onLogin: (profile: Profile) => void }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState(startupError?.message || '');
  const [busy, setBusy] = useState(false);
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError('');
    try { onLogin(await request<Profile>('/auth/login', { username: username.trim(), password })); }
    catch (err) { setError((err as Error).message); setPassword(''); }
    finally { setBusy(false); }
  }
  return <div style={{ minHeight: '100vh', display: 'grid', placeItems: 'center', background: 'var(--p-dark)', padding: 16 }}>
    <form className="card col" style={{ width: 400, maxWidth: '100%', padding: 32, gap: 18 }} onSubmit={submit}>
      <div className="row" style={{ gap: 12 }}><KMark size={40} /><span className="col" style={{ gap: 0 }}><b style={{ fontSize: 20 }}>KPOS 总后台</b><span className="small muted">中文社传媒 · 仅管理员</span></span></div>
      <label className="lab">管理员账号<input autoFocus autoComplete="username" className="in" maxLength={32} value={username} onChange={e => setUsername(e.target.value)} /></label>
      <label className="lab">密码<input type="password" autoComplete="current-password" className="in" maxLength={128} value={password} onChange={e => setPassword(e.target.value)} /></label>
      {error && <p role="alert" className="small" style={{ color: 'var(--r)' }}>{error}</p>}
      <button className="btn lg" disabled={busy || !username.trim() || !password}>{busy ? '登录中…' : '进入总后台'}</button>
    </form>
  </div>;
}

type ClaudeTrial = {
  configured: boolean;
  active: boolean;
  startsAt: string | null;
  endsAt: string | null;
};

const CLAUDE_SETTINGS = '/news-brain/claude';

function NewsBrainSettings({ workspace }: { workspace: Workspace }) {
  if (workspace.id !== 'th') return <Empty>请选择泰国中文社工作区管理找图和分拣。</Empty>;
  return <div className="col"><div className="card pad col">
    <h2>热门稿件 · 采集收录提醒</h2>
    <p className="small muted">尚未关联中文社文章的热门事件提示核对采集；已有文章出现较晚报道时提示核对补充，避免重复收录。</p>
    <a href="/admin-api/publishing/auto-facebook/panel#collection" target="_blank" rel="noreferrer">查看待采集与待补充提醒</a>
  </div><ThaiBraveImagesSettings /><ThaiClaudeSettings /></div>;
}

type BraveImagesStatus = { configured: boolean };
const BRAVE_IMAGES_SETTINGS = '/news-brain/brave-images';

function ThaiBraveImagesSettings() {
  const state = useAsync(() => request<BraveImagesStatus>(BRAVE_IMAGES_SETTINGS), []);
  const [saved, setSaved] = useState<BraveImagesStatus | null>(null);
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const toast = useToast();
  const current = saved || state.data;

  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy || !key.trim()) return;
    setBusy(true);
    setError('');
    try {
      setSaved(await request<BraveImagesStatus>(BRAVE_IMAGES_SETTINGS, { apiKey: key.trim() }));
      setKey('');
      toast('Brave 图片搜索已启用');
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <section className="col" style={{ maxWidth: 560 }}>
    <form className="card pad col" onSubmit={save}>
      <div className="row wrap"><h2>Brave 图片搜索</h2>
        {current && <span className="small muted" role="status">{current.configured ? '已启用' : '待配置'}</span>}
      </div>
      <div className="small muted">「一键找图」配图不足时，自动用 Brave 补找。候选图片会经过现有的审图和去重。</div>
      {!current ? state.error ? <ErrorBox error={state.error} retry={state.reload} /> : <Loading rows={2} /> : <>
        <label className="lab">Brave Search API Key
          <input className="in" type="password" autoComplete="new-password" spellCheck={false}
            placeholder={current.configured ? '输入新 Key 以更换' : '粘贴 Brave Search API Key'}
            value={key} onChange={event => setKey(event.target.value)} maxLength={256} disabled={busy} />
        </label>
        {error && <div className="small" role="alert" style={{ color: 'var(--r)' }}>{error}</div>}
        <div><button className="btn" disabled={busy || !key.trim()}>
          {busy ? '正在验证…' : current.configured ? '验证并更换 Key' : '验证并启用'}
        </button></div>
      </>}
    </form>
  </section>;
}

type PostizState = {
  configured: boolean;
  enabled: boolean;
  keySaved: boolean;
  channels: { id: string; name: string; platform: string; draft_only: boolean }[];
  channelError?: string;
};

function PostizSettings() {
  const state = useAsync(() => request<PostizState>('/publishing/postiz'), []);
  const [saved, setSaved] = useState<PostizState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const current = saved || state.data;
  async function change() {
    if (!current || busy) return;
    setBusy(true);
    setError('');
    try {
      const reply = await request<PostizState>('/publishing/postiz', { enabled: !current.enabled });
      setSaved({ ...reply, channels: current.channels, channelError: current.channelError });
    } catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  }
  if (!current) {
    if (state.error) return <ErrorBox error={state.error} retry={state.reload} />;
    return <Loading rows={3} />;
  }
  return <section className="col" style={{ maxWidth: 640 }}>
    <div className="card pad col">
      <h2>泰国中文社 · 一键发布</h2>
      <p className="small muted">在作品或图文的分享区点「一键发布」，提交到选中的平台。原有手动分享继续可用。</p>
      <p className="small muted">图文只推送 Facebook，TikTok 和 YouTube 仅推送视频。</p>
      <div className="row wrap" style={{ justifyContent: 'space-between', gap: 12 }}>
        <span role="status">{current.configured ? current.enabled ? '一键发布已开启' : '一键发布已关闭' : '平台尚未配置'}</span>
        <button type="button" className="btn" role="switch" aria-checked={current.enabled && current.configured}
          aria-label="允许一键发布" disabled={busy || (!current.configured && !current.enabled)} onClick={change}>
          {busy ? '正在保存…' : current.enabled ? '关闭一键发布' : '开启一键发布'}
        </button>
      </div>
      <p className="small muted">关闭后，服务器停止接收新的发布请求，尚未提交到平台的任务也会跳过。已提交到平台的任务可能继续处理，已发布内容保留。</p>
      <p className="small muted">Postiz 密钥：{current.keySaved ? '已保存在服务器后台，不显示密钥' : '尚未配置'}。开关设置保存后持续生效。</p>
      {error && <p className="small" role="alert" style={{ color: 'var(--r)' }}>{error}</p>}
    </div>
    <div className="card pad col">
      <h2>已连接的平台账号</h2>
      {current.channels.map(channel => <div key={channel.id} className="row wrap" style={{ gap: 8 }}>
        <b>{channel.platform.startsWith('tiktok') ? 'TikTok' : channel.platform === 'youtube' ? 'YouTube' : channel.platform === 'x' ? 'X' : 'Facebook'}</b>
        <span>{channel.name}</span><span className="small muted">{channel.draft_only ? '仅保存草稿' : channel.platform === 'youtube' ? '视频直接发布' : '支持直接发布'}</span>
      </div>)}
      {current.channelError && <p className="small" role="alert">{current.channelError}</p>}
      {!current.channels.length && !current.channelError && <p className="small muted">尚未读取到可用的发布账号。</p>}
      <a href="https://platform.postiz.com/" target="_blank" rel="noreferrer">前往 Postiz 管理账号授权</a>
    </div>
    <DailyFxSettings masterEnabled={current.configured && current.enabled} />
    <div className="card pad col">
      <h2>自动发帖 · 新闻大脑</h2>
      <p className="small muted">常规图文定时发布，突发快讯核对来源后优先发布；每天约20篇，包含每日汇率。</p>
      <a href="/admin-api/publishing/auto-facebook/panel" target="_blank" rel="noreferrer">自动发帖、采集提醒与发布记录</a>
    </div>
  </section>;
}

type FxState = { enabled: boolean; active: boolean; time: string; timezone: string; previewReady: boolean;
  day: string | null; quoteDate: string | null; state: string; permalink: string | null; error: string };

function DailyFxSettings({ masterEnabled }: { masterEnabled: boolean }) {
  const load = useAsync(() => request<FxState>('/publishing/daily-fx'), []);
  const [saved, setSaved] = useState<FxState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const current = saved || load.data;
  async function change() {
    if (!current || busy) return;
    setBusy(true); setError('');
    try { setSaved(await request<FxState>('/publishing/daily-fx', { enabled: !current.enabled })); }
    catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  }
  if (!current) return load.error ? <ErrorBox error={load.error} retry={load.reload} /> : <Loading rows={2} />;
  const labels: Record<string, string> = { preview: '预览已生成', prepared: '图片已准备', submitted: '平台处理中',
    published: '已发布', sending: '正在提交', unconfirmed: '待核对', failed: '提交失败', skipped: '已跳过', not_prepared: '等待准备图片' };
  return <div className="card pad col">
    <h2>每日汇率 · Facebook</h2>
    <p className="small muted">每天 08:00（泰国时间）自动发布一条。07:50 准备9种货币的汇率图片，配标题和泰国中文社汇率栏目链接。仅发布到 Facebook。</p>
    <div className="row wrap" style={{ justifyContent: 'space-between', gap: 12 }}>
      <span role="status">{current.enabled && masterEnabled ? '每日汇率已开启' : current.enabled ? '已暂停（发布总开关关闭）' : '每日汇率已关闭'}</span>
      <button type="button" className="btn" role="switch" aria-label="每日汇率自动发布" aria-checked={current.enabled}
        disabled={busy} onClick={change}>{busy ? '正在保存…' : current.enabled ? '关闭每日汇率' : '开启每日汇率'}</button>
    </div>
    <p className="small muted">图片标明当天08:00发布时间，使用最新已公布报价，来源数据日期可在官网核对。超过7天或数据校验失败则暂停当天发布。此任务也受发布总开关控制。</p>
    {current.day && <p className="small">{current.day} · 报价日期 {current.quoteDate} · {labels[current.state] || current.state}
      {current.permalink && <> · <a href={current.permalink} target="_blank" rel="noreferrer">查看 Facebook 帖子</a></>}</p>}
    {current.previewReady && <a href="/admin-api/publishing/daily-fx/preview" target="_blank" rel="noreferrer">查看今日汇率图片预览</a>}
    <a href="https://thais.com/exchange-rates/" target="_blank" rel="noreferrer">打开泰国中文社汇率栏目</a>
    {(error || current.error) && <p className="small" role="alert" style={{ color: 'var(--r)' }}>{error || current.error}</p>}
  </div>;
}

function ThaiClaudeSettings() {
  const trial = useAsync(() => request<ClaudeTrial>(CLAUDE_SETTINGS), []);
  const [saved, setSaved] = useState<ClaudeTrial | null>(null);
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const current = saved || trial.data;

  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy || !key.trim()) return;
    setBusy(true);
    setError('');
    try {
      setSaved(await request<ClaudeTrial>(CLAUDE_SETTINGS, { apiKey: key.trim() }));
      setKey('');
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!current) {
    if (trial.error) return <ErrorBox error={trial.error} retry={trial.reload} />;
    return <Loading rows={3} />;
  }
  const label = current.active ? '试用中' : current.configured ? '试用已结束' : '待配置';
  return <section className="col" style={{ maxWidth: 560 }}>
    <form className="card pad col" onSubmit={save}>
      <div className="row wrap"><h2>泰国新闻分拣</h2><span className="muted small" role="status">{label}</span></div>
      <div className="small muted">Claude Haiku 5.5 优先分拣。调用失败或结果校验未通过时，由 DeepSeek 接手。</div>
      {current.startsAt && <div className="small muted">试用时间 {time(current.startsAt)} 至 {time(current.endsAt)}（泰国时间）</div>}
      <label className="lab">Anthropic API Key
        <input className="in" type="password" autoComplete="new-password" spellCheck={false}
          placeholder={current.configured ? '输入新的 Key 以更换' : '粘贴 Anthropic API Key'}
          value={key} onChange={event => setKey(event.target.value)} maxLength={263} />
      </label>
      {error && <div className="small" role="alert" style={{ color: 'var(--r)' }}>{error}</div>}
      <div><button className="btn" disabled={busy || !key.trim()}>
        {busy ? '正在验证…' : current.active ? '更换 Key' : '保存并开始 30 天试用'}
      </button></div>
    </form>
  </section>;
}

function Overview({ workspace }: { workspace: Workspace }) {
  const staff = useRows<Staff>(workspace, 'accounts');
  const jobs = useRows<Job>(workspace, 'jobs');
  if (staff.error || jobs.error) return <ErrorBox error={(staff.error || jobs.error)!} retry={() => { staff.reload(); jobs.reload(); }} />;
  if (!staff.data || !jobs.data) return <Loading rows={3} />;
  const rows = jobs.data.items;
  const metrics = [
    ['可用工号', staff.data.items.filter(s => s.active && !s.expired).length],
    ['近期剪辑记录', rows.length],
    ['排队和剪辑中', rows.filter(j => j.status === 'running' || j.status === 'queued').length],
    ['已完成', rows.filter(j => j.status === 'done').length],
  ];
  return <section className="col grow"><div className="small muted">按当前工作区统计，最多读取最近 100 条剪辑记录。</div>
    <div className="row wrap">{metrics.map(([label, value]) => <div className="card pad col" key={label} style={{ flex: '1 0 150px' }}><span className="lab">{label}</span><b className="num" style={{ fontSize: 26 }}>{value}</b></div>)}</div>
  </section>;
}

function Jobs({ workspace }: { workspace: Workspace }) {
  const rows = useRows<Job>(workspace, 'jobs');
  const [query, setQuery] = useState('');
  if (rows.error) return <ErrorBox error={rows.error} retry={rows.reload} />;
  if (!rows.data) return <Loading rows={6} />;
  const search = query.trim();
  const items = rows.data.items.filter(row => row.title.includes(search) || row.staffCode?.includes(search.toUpperCase()));
  return <section className="col grow">
    <div className="row"><input className="in" aria-label="搜索剪辑标题或工号" placeholder="搜索标题或工号" value={query} onChange={e => setQuery(e.target.value)} /><button className="btn ghost" onClick={rows.reload}>刷新</button></div>
    <div className="card" style={{ overflowX: 'auto' }}><table className="t">
      <thead><tr><th>工号</th><th>标题</th><th>类型</th><th>状态</th><th>提交时间（泰国）</th></tr></thead>
      <tbody>{items.map(job => <tr key={job.id}><td className="num" style={{ whiteSpace: 'nowrap' }}>{job.staffCode || '—'}</td><td>{job.title}</td><td>{KIND[job.kind]}</td><td><StatusChip status={job.status} /></td><td>{time(job.createdAt)}</td></tr>)}</tbody>
    </table>{!items.length && <Empty>没有符合条件的剪辑记录。</Empty>}</div>
  </section>;
}

function Accounts({ workspace }: { workspace: Workspace }) {
  const rows = useRows<Staff>(workspace, 'accounts');
  const toast = useToast();
  const [name, setName] = useState('');
  const [code, setCode] = useState('');
  const [validity, setValidity] = useState('');
  const [query, setQuery] = useState('');
  const [created, setCreated] = useState<{ name: string; fullCode: string } | null>(null);
  const [confirm, setConfirm] = useState<{ staff: Staff; action: StaffAction } | null>(null);
  const [busy, setBusy] = useState(false);
  const [shown, setShown] = useState<{ id: string; code: string }>();
  const [loadingCode, setLoadingCode] = useState<string>();
  const revealSequence = useRef(0);
  const validCode = !code || (code.startsWith(workspace.prefix) && code.length === 7);
  const filtered = rows.data?.items.filter(staff => staff.name.includes(query.trim())) ?? [];
  const hasWorkSharing = workspace.id === 'th' || rows.data?.items.some(staff => staff.canShareWorks !== undefined);

  function hideCode() {
    revealSequence.current++;
    setShown(undefined);
    setLoadingCode(undefined);
  }

  useEffect(() => {
    window.addEventListener('blur', hideCode);
    return () => { revealSequence.current++; window.removeEventListener('blur', hideCode); };
  }, []);
  useEffect(() => {
    if (!shown) return;
    const timer = window.setTimeout(hideCode, 30000);
    return () => window.clearTimeout(timer);
  }, [shown]);

  async function toggleCode(staff: Staff) {
    hideCode();
    if (shown?.id === staff.id) return;
    const seq = ++revealSequence.current;
    setLoadingCode(staff.id);
    try {
      const result = await request<{ fullCode: string }>(workspaceUrl(workspace, 'staff-code'), { id: staff.id });
      if (revealSequence.current === seq) setShown({ id: staff.id, code: result.fullCode });
    } catch (error) {
      if (revealSequence.current === seq) toast((error as Error).message);
    } finally {
      if (revealSequence.current === seq) setLoadingCode(undefined);
    }
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    if (busy || !name.trim() || !validCode) return;
    setBusy(true);
    try {
      setCreated(await request(workspaceUrl(workspace, 'accounts'), { name, code, validityHours: validity ? Number(validity) : null }));
      setName('');
      setCode('');
      rows.reload();
    } catch (error) { toast((error as Error).message); }
    finally { setBusy(false); }
  }

  async function changeStatus() {
    if (busy || !confirm) return;
    setBusy(true);
    try {
      await request(workspaceUrl(workspace, 'staff-action'), { id: confirm.staff.id, action: confirm.action });
      toast('已' + ACTION_LABEL[confirm.action]);
      setConfirm(null);
      rows.reload();
    } catch (error) { toast((error as Error).message); }
    finally { setBusy(false); }
  }

  async function changeSharing(staff: Staff, enabled: boolean) {
    setBusy(true);
    try {
      await request(workspaceUrl(workspace, 'works-sharing'), { id: staff.id, enabled });
      rows.reload();
      toast(enabled ? '已允许分享作品' : '已关闭分享权限');
    } catch (error) { toast((error as Error).message); }
    finally { setBusy(false); }
  }

  return <>
    <section className="col" style={{ flex: '1 1 0', minWidth: 0 }}>
      <div className="row"><input className="in" aria-label="搜索员工姓名" placeholder="搜索姓名" value={query} onChange={e => { hideCode(); setQuery(e.target.value); }} /><button className="btn ghost" onClick={() => { hideCode(); rows.reload(); }}>刷新</button></div>
      {rows.error ? <ErrorBox error={rows.error} retry={rows.reload} /> : !rows.data ? <Loading rows={6} /> :
        <div className="card" style={{ overflowX: 'auto' }}><table className="t">
          <thead><tr><th>工号</th><th>姓名</th><th>状态</th><th>有效期至</th><th>最近登录</th>{hasWorkSharing && <th>作品分享</th>}<th>操作</th></tr></thead>
          <tbody>{filtered.map(staff => <tr key={staff.id}>
            <td className="num b"><div className="row" style={{ gap: 4, whiteSpace: 'nowrap' }}>
              <span>{shown?.id === staff.id ? shown.code : staff.code}</span>
              <button type="button"
                className="btn ghost sm" style={{ paddingInline: 7 }} disabled={loadingCode === staff.id}
                aria-label={shown?.id === staff.id ? '隐藏工号' : '查看工号'}
                title={shown?.id === staff.id ? '隐藏工号' : '查看工号'}
                onClick={() => void toggleCode(staff)}><Icon name={shown?.id === staff.id ? 'eyeoff' : 'eye'} size={16} /></button>
            </div></td><td>{staff.name}</td>
            <td><span className={'chip ' + (staff.active && !staff.expired ? 'c-m' : 'c-r')}>{staff.expired ? '已过期' : staff.active ? '正常' : '已停用'}</span></td>
            <td className="small">{staff.expiresAt ? time(staff.expiresAt) : '长期'}</td><td className="small">{time(staff.lastLogin)}</td>
            {hasWorkSharing && <td><input type="checkbox" aria-label={staff.name + '的作品分享权限'}
              checked={staff.canShareWorks === true} disabled={busy || rows.loading || staff.canShareWorks === undefined}
              onChange={event => void changeSharing(staff, event.target.checked)} /></td>}
            <td><div className="row">
              {staff.active && !staff.expired && <button className="back small" disabled={busy} onClick={() => { hideCode(); setConfirm({ staff, action: 'kick' }); }}>踢下线</button>}
              {!staff.expired && <button className="back small" disabled={busy} onClick={() => { hideCode(); setConfirm({ staff, action: staff.active ? 'disable' : 'enable' }); }}>{staff.active ? '停用' : '启用'}</button>}
            </div></td>
          </tr>)}</tbody>
        </table>{!filtered.length && <Empty>暂无符合条件的员工。</Empty>}</div>}
    </section>
    <form className="card pad col" style={{ flex: '0 0 340px', alignSelf: 'flex-start' }} onSubmit={create}>
      <span className="h2">新开工号</span>
      <span className="small muted">{workspace.name} · {workspace.prefix} 开头</span>
      <label className="lab">姓名<input className="in" maxLength={80} value={name} onChange={e => setName(e.target.value)} /></label>
      <label className="lab">指定工号（选填）<input className="in num" inputMode="numeric" maxLength={7} value={code} onChange={e => setCode(e.target.value.replace(/[^0-9]/g, ''))} placeholder={workspace.prefix + ' 后接数字，留空自动生成'} /></label>
      {!validCode && <span className="small" style={{ color: 'var(--r)' }}>请输入以 {workspace.prefix} 开头的 7 位数字。</span>}
      <label className="lab">有效期<select className="in" aria-label="有效期" value={validity} onChange={e => setValidity(e.target.value)}><option value="">长期</option><option value="1">1 小时</option><option value="24">24 小时</option></select></label>
      <button className="btn" disabled={busy || rows.loading || !!rows.error || !name.trim() || !validCode}>开通</button>
    </form>
    {created && <Modal title="工号开好了" onClose={() => setCreated(null)} actions={<button className="btn" onClick={() => setCreated(null)}>我记下了</button>}>
      <span className="muted">{created.name} · 请把工号交给员工本人</span>
      <div className="row"><b className="num grow">{created.fullCode}</b><button className="btn soft sm" onClick={async () => toast(await copyText(created.fullCode) ? '已复制' : '请手动复制')}>复制</button></div>
    </Modal>}
    {confirm && <Modal title={ACTION_LABEL[confirm.action] + ' ' + confirm.staff.name} onClose={() => { if (!busy) setConfirm(null); }} actions={<>
      <button className="btn ghost" disabled={busy} onClick={() => setConfirm(null)}>取消</button>
      <button className="btn" disabled={busy} onClick={changeStatus}>确认{ACTION_LABEL[confirm.action]}</button>
    </>}>{confirm.action === 'kick' ? '撤销当前登录，员工仍可重新登录。' : confirm.action === 'disable' ? '撤销当前登录，并禁止该工号再次登录。' : '允许该工号重新登录。'}</Modal>}
  </>;
}

function AuditLog({ workspace }: { workspace: Workspace }) {
  const rows = useRows<Audit>(workspace, 'audit');
  if (rows.error) return <ErrorBox error={rows.error} retry={rows.reload} />;
  if (!rows.data) return <Loading rows={6} />;
  return <section className="col grow"><div className="row"><span className="small muted grow">最近 100 条登录记录</span><button className="btn ghost" onClick={rows.reload}>刷新</button></div>
    <div className="card" style={{ overflowX: 'auto' }}><table className="t">
      <thead><tr><th>工号</th><th>IP 地址</th><th>结果</th><th>时间（泰国）</th></tr></thead>
      <tbody>{rows.data.items.map((row, i) => <tr key={i}><td>{row.code}</td><td className="num">{row.ip}</td><td>{row.event}</td><td>{time(row.time)}</td></tr>)}</tbody>
    </table>{!rows.data.items.length && <Empty>暂无登录记录。</Empty>}</div>
  </section>;
}

function IpRules({ workspace }: { workspace: Workspace }) {
  const rows = useRows<Blocked>(workspace, 'ips');
  const toast = useToast();
  const [address, setAddress] = useState('');
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  async function update(action: 'block' | 'unblock', ip: string) {
    if (busy) return;
    setBusy(true);
    try {
      await request(workspaceUrl(workspace, 'ips'), { action, address: ip, reason: action === 'block' ? reason : '' });
      if (action === 'block') { setAddress(''); setReason(''); }
      rows.reload();
      toast(action === 'block' ? '已封禁' : '已解封');
    } catch (error) { toast((error as Error).message); }
    finally { setBusy(false); }
  }
  return <>
    <section className="col grow">{rows.error ? <ErrorBox error={rows.error} retry={rows.reload} /> : !rows.data ? <Loading /> :
      <div className="card" style={{ overflowX: 'auto' }}><table className="t">
        <thead><tr><th>IP 地址</th><th>备注</th><th>封禁时间（泰国）</th><th>操作</th></tr></thead>
        <tbody>{rows.data.items.map(row => <tr key={row.ip}><td className="num">{row.ip}</td><td>{row.reason}</td><td>{time(row.created_at)}</td><td><button className="back" disabled={busy} onClick={() => update('unblock', row.ip)}>解封</button></td></tr>)}</tbody>
      </table>{!rows.data.items.length && <Empty>没有被封禁的 IP。</Empty>}</div>}
    </section>
    <form className="card pad col" style={{ flex: '0 0 340px', alignSelf: 'flex-start' }} onSubmit={e => { e.preventDefault(); update('block', address.trim()); }}>
      <span className="h2">封禁 IP</span>
      <label className="lab">IP 地址<input className="in" maxLength={45} value={address} onChange={e => setAddress(e.target.value)} /></label>
      <label className="lab">备注<input className="in" maxLength={200} value={reason} onChange={e => setReason(e.target.value)} /></label>
      <button className="btn" disabled={busy || !address.trim() || !rows.data}>封禁</button>
    </form>
  </>;
}
