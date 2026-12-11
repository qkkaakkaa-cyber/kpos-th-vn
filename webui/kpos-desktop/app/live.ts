// 正式模式：把员工端页面要的数据，换算成服务器现有的 /api/mobile/v1（App 用的同一套接口）
// 页面还是调 api.xxx()，字段和演示数据一样；服务器还没有的功能抛出「暂不可用」，不拿演示数据冒充
import { ApiError, createClient } from '../shared/http';
import { uploadManualMaterial } from './manualUpload';
import type { Language } from './locale';
import { THAI_NARRATION_RATE } from './types';
import type { Article, CreateJobInput, DeepDraft, DraftAdaptation, EventLead, Job, Me, NewsItem, NewsPage, NewsTab, Prefs, QueueInfo, QueueItem, Scene, ScriptStyle, SmartResult, Story, TuwenCopy, TuwenCopyFormat, UploadLayout, WechatItem, Workspace } from './types';

export const TRIAL = import.meta.env.VITE_KPOS_TRIAL === '1';
export const BASE = (TRIAL ? '/kpos-trial' : '') + '/api/mobile/v1';
export const AUTH_EXPIRED = 'kpos:auth-expired';

export const http = createClient({
  base: BASE,
  tokenKey: TRIAL ? 'kpos.trial.token' : 'kpos.token',
  onUnauthorized: () => {
    http.setToken(null);
    window.dispatchEvent(new Event(AUTH_EXPIRED));
  },
});

/** 服务器还没有的功能。页面用它决定显示「暂不可用」 */
export const MISSING = {
  review: '深度稿审阅暂不可用：服务器现在写完稿子会直接配音剪辑，不会停下来等确认。要先在后端加「写好稿子后暂停 + 确认出片」。',
  smart: '智能剪辑暂未开放。可以在「新闻」选择文章，或在「手动上传」使用自己的素材。',
  foreign: '外站新闻列表暂不可用：服务器只有中文社的新闻分栏。外站的新闻链接可以直接贴到上面的输入框打开。',
  workspace: '切换工作区暂不可用：服务器按工号自动进入所属国家，还不能在登录后切换。',
  tuwen: '这个工作区还没开通图文功能（来龙去脉、一键找图）。',
};
export function unavailable(text: string): never { throw new ApiError(501, text); }

/* ---------- 小工具 ---------- */

/** 文章 id 就是新闻链接（base64url），刷新页面也能打开 */
export function urlToId(url: string) {
  return btoa(unescape(encodeURIComponent(url))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
export function idToUrl(id: string) {
  try {
    const b = id.replace(/-/g, '+').replace(/_/g, '/');
    return decodeURIComponent(escape(atob(b + '==='.slice((b.length + 3) % 4))));
  } catch { throw new ApiError(404, '链接不对，回到新闻列表重新打开。'); }
}

const blobs = new Map<string, Promise<string>>();
const workVideoExpiry = new Map<string, number>();
const workVideoTTL = 3 * 86_400_000;
let mediaToken = '';

async function localWorkVideo(path: string, token: string, expectedBytes: number) {
  if (!token || !window.caches || !crypto.subtle) return;
  try {
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(token));
    const account = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
    const cache = await caches.open('kpos-work-videos-v1');
    const key = new URL('/_kpos-local/works', location.origin);
    key.search = new URLSearchParams({ account, path: BASE + path, size: String(expectedBytes) }).toString();
    const now = Date.now();
    const read = async (request: Request | URL) => {
      const entry = await cache.match(request);
      const expires = Number(entry?.headers.get('X-KPOS-Expires'));
      if (entry && expires > now) return { entry, expires };
      if (entry) await cache.delete(request);
    };
    void cache.keys().then(entries => Promise.all(entries.map(read))).catch(() => {});
    const found = await read(key);
    const blob = await found?.entry.blob();
    if (blob && blob.size !== expectedBytes) await cache.delete(key);
    return { cache, key, blob: blob?.size === expectedBytes ? blob : undefined, expires: found?.expires };
  } catch {
    return;
  }
}

/** 图片、视频接口要登录，<img>/<video> 不能直接写地址：先带登录取回来，再给 blob 地址 */
export function media(path: string, onProgress?: (percent: number) => void, workBytes = 0): Promise<string> {
  if (!path) return Promise.resolve('');
  const token = http.getToken();
  if (token !== mediaToken) {
    for (const cached of blobs.values()) cached.then(URL.revokeObjectURL, () => {});
    blobs.clear();
    workVideoExpiry.clear();
    mediaToken = token;
  }
  const key = workBytes > 0 ? `${path}#${workBytes}` : path;
  const expires = workVideoExpiry.get(key);
  if (expires !== undefined && expires <= Date.now()) {
    blobs.get(key)?.then(URL.revokeObjectURL, () => {});
    blobs.delete(key);
    workVideoExpiry.delete(key);
  }
  let hit = blobs.get(key);
  if (!hit) {
    hit = (async () => {
      const local = workBytes > 0 ? await localWorkVideo(path, token, workBytes) : undefined;
      if (local?.blob && local.expires) {
        workVideoExpiry.set(key, local.expires);
        return URL.createObjectURL(local.blob);
      }
      const blob = await fetch(BASE + path, {
        headers: { Authorization: 'Bearer ' + token },
        signal: AbortSignal.timeout(onProgress ? 600_000 : 120_000),
      })
      .then(async r => {
        if (!r.ok) {
          const body = await r.json().catch(() => null);
          throw new ApiError(r.status, body?.message || body?.error || `服务器返回 ${r.status}`);
        }
        const total = Number(r.headers.get('Content-Length'));
        if (!onProgress || !r.body || typeof TransformStream === 'undefined' ||
            !Number.isFinite(total) || total <= 0 || r.headers.get('Content-Encoding')) return r.blob();
        let received = 0;
        let previous = -1;
        const tracked = r.body.pipeThrough(new TransformStream<Uint8Array, Uint8Array>({
          transform(chunk, stream) {
            received += chunk.byteLength;
            const percent = Math.min(99, Math.floor(received * 100 / total));
            if (percent !== previous) { onProgress(percent); previous = percent; }
            stream.enqueue(chunk);
          },
        }));
        return new Response(tracked, { headers: { 'Content-Type': r.headers.get('Content-Type') || '' } }).blob();
      });
      if (token !== http.getToken()) throw new Error('登录已变更，请重新加载。');
      if (workBytes > 0) {
        if (blob.size !== workBytes) throw new Error('视频没有下载完整，请再试一次。');
        const expires = Date.now() + workVideoTTL;
        workVideoExpiry.set(key, expires);
        if (local) {
          await local.cache.put(local.key, new Response(blob, {
            headers: { 'Content-Type': blob.type, 'X-KPOS-Expires': String(expires) },
          })).catch(() => {});
        }
      }
      return URL.createObjectURL(blob);
    })();
    const request = hit;
    hit.catch(() => { if (blobs.get(key) === request) blobs.delete(key); });
    blobs.set(key, hit);
  }
  return hit;
}
const mediaOrNull = (path: string) => media(path).catch(() => null);

export function loadJobVideo(id: string, onProgress?: (percent: number) => void) {
  return media(`/jobs/${encodeURIComponent(id)}/video`, onProgress);
}

export function loadJobCover(id: string) {
  return mediaOrNull(`/jobs/${encodeURIComponent(id)}/cover`);
}

const pad = (n: number) => String(n).padStart(2, '0');
function hhmm(d: Date) { return `${pad(d.getHours())}:${pad(d.getMinutes())}`; }
function dayOf(d: Date): Job['day'] {
  const start = new Date(); start.setHours(0, 0, 0, 0);
  if (d >= start) return 'today';
  return d.getTime() >= start.getTime() - 86_400_000 ? 'yesterday' : 'earlier';
}
function ago(iso: string) {
  const t = Date.parse(iso);
  if (!t) return '';
  const m = Math.max(0, Math.round((Date.now() - t) / 60000));
  if (m < 60) return `${m || 1}分钟前`;
  if (m < 1440) return `${Math.round(m / 60)}小时前`;
  return `${Math.round(m / 1440)}天前`;
}
function sourceType(url: string): Article['sourceType'] {
  if (/mp\.weixin\.qq\.com/.test(url)) return 'wechat';
  try { if (/(^|\.)(thais|damanews|yuenan)\.com$/.test(new URL(url).hostname)) return 'site'; } catch { /* 不是网址 */ }
  return 'foreign';
}
function local<T>(key: string, fallback: T): T {
  try { const v = localStorage.getItem(key); return v ? { ...fallback, ...JSON.parse(v) } : fallback; } catch { return fallback; }
}
function saveLocal(key: string, v: unknown) { try { localStorage.setItem(key, JSON.stringify(v)); } catch { /* 私密窗口 */ } }

/** 图文慢任务：每 2 秒问一次，直到 done */
async function slow<T>(path: string, maxSeconds = 360, retry = false): Promise<T> {
  const end = Date.now() + maxSeconds * 1000;
  for (;;) {
    const r = await http.get<{ state: string; step: string; error: string; result: T }>(retry ? path + '&retry=1' : path);
    retry = false;
    if (r.state === 'done') return r.result;
    if (r.state === 'error') throw new ApiError(500, r.error || '处理失败，请稍后重试。');
    if (Date.now() > end) throw new ApiError(504, '等太久了，稍后再试一次。');
    await new Promise(res => setTimeout(res, 2000));
  }
}

/* ---------- 登录和我 ---------- */

const WS: Record<string, Workspace> = {
  th: { id: 'th', name: '泰国中文社', short: '泰', site: 'thais.com', signoff: '泰国中文社' },
  my: { id: 'my', name: '大马中文社', short: '马', site: 'damanews.com', signoff: '大马中文社' },
  vn: { id: 'vn', name: '越南中文社', short: '越', site: 'yuenan.com', signoff: '越南中文社' },
};
const ROLE: Record<string, [Me['role'], string]> = {
  admin: ['admin', '管理员'], chief: ['chief', '主编'], editor: ['editor', '编辑'], intern: ['intern', '实习编辑'],
};
type ServerUser = { employee_id: string; name: string; role: string; workspace?: string; features?: string[]; interface_language?: Language };
let workspaceSite = WS.th.site;
let features = new Set<string>(['quick', 'deep', 'tuwen', 'upload']);
export const hasFeature = (f: string) => features.has(f);

function toMe(u: ServerUser): Me {
  const ws = WS[u.workspace || 'th'] || WS.th;
  workspaceSite = ws.site;
  const [role, roleName] = ROLE[u.role] || ['editor', '编辑'];
  features = new Set(u.features || ['quick', 'deep', 'tuwen', 'upload']);
  const prefix = /^(?:MK-?)?([0-9]{2})[0-9]{5}$/i.exec(u.employee_id)?.[1];
  return { name: u.name || '员工', language: u.interface_language, role, roleName, codeMask: prefix ? `MK${prefix}••` : 'MK••', workspace: ws, workspaces: [ws] };
}

/* ---------- 新闻 ---------- */

type FeedRow = { title: string; url: string; date: string; media: string; topic: string; media_count: number; move: string; move_by: number; image?: string; chinese?: boolean };
type Feed = { fetched_at: string; sections: { id: string; name: string; items: FeedRow[]; error: string }[] };
const seen = new Map<string, FeedRow>(); // 从列表进工作台时，带上分类、几家媒体

const TAB_SECTION: Record<NewsTab, string> = { recommend: 'recommended', h24: 'hot_day', week: 'hot_week', huaren: 'huaren', society: 'society', entertainment: 'entertainment', 'industry-investment': 'industry-investment', deep: 'deep', latest: 'latest' };
const CHINESE_RELEVANCE = /中国人|中国籍|中国公民|中国游客|中国留学生|中国商人|中国企业|中国使馆|中国大使馆|中国驻|中资|华人|华侨|华裔|华商|华文|华校/;
const SOCIETY_NEWS = /警方|警察|火灾|诈骗|救援|失踪|车祸|法院|居民|社区|公交|医院/;

async function loadNews(tab: NewsTab, page: number, source: string, hours?: 3 | 24): Promise<NewsPage> {
  if (source === 'foreign') unavailable(MISSING.foreign);
  // 带封面图的 /tuwen/feed 只有开通图文的工作区有；深度话题只在 /feeds 里
  const useTuwen = workspaceSite === WS.th.site && hasFeature('tuwen') && tab !== 'deep';
  const feed = await http.get<Feed>(useTuwen ? '/tuwen/feed' : '/feeds');
  const huaren = new Set((feed.sections.find(s => s.id === 'huaren')?.items || []).map(r => r.url));
  const isChineseRelated = (r: FeedRow) => !!r.chinese || huaren.has(r.url) || CHINESE_RELEVANCE.test(r.title);
  const byDate = (a: FeedRow, b: FeedRow) => (Date.parse(b.date) || 0) - (Date.parse(a.date) || 0);
  let rows: FeedRow[];
  if (tab === 'society' || tab === 'recommend' || tab === 'huaren' || tab === 'entertainment') {
    const all = new Map<string, FeedRow>();
    for (const section of feed.sections) {
      if (section.id === 'deep') continue;
      for (const row of section.items) if (!all.has(row.url)) all.set(row.url, row);
    }
    const articles = [...all.values()];
    if (tab === 'entertainment') {
      const published = feed.sections.find(section => ['entertainment', 'thai_entertainment'].includes(section.id))?.items;
      rows = (published ? [...published] : articles.filter(row => /泰娱|娱乐|บันเทิง/.test(row.topic))).sort(byDate);
    } else if (tab === 'society') {
      const published = feed.sections.find(section => section.id === 'society')?.items;
      rows = (published ? [...published] : articles.filter(row => /社会/.test(row.topic) || SOCIETY_NEWS.test(row.title))).sort(byDate);
    } else {
      const chinese = articles.filter(isChineseRelated).sort(byDate);
      if (tab === 'huaren') {
        rows = chinese;
      } else {
        const recommended = feed.sections.find(section => section.id === 'recommended')?.items ?? [];
        const cutoff = (Date.parse(feed.fetched_at) || Date.now()) - 7 * 86400000;
        const relevant = chinese.filter(row => Date.parse(row.date) >= cutoff || recommended.some(item => item.url === row.url));
        const urls = new Set(relevant.map(row => row.url));
        rows = [...relevant, ...recommended.filter(row => !urls.has(row.url))];
      }
    }
  } else {
    const sec = feed.sections.find(s => s.id === TAB_SECTION[tab]);
    if (!sec) unavailable('这个分栏服务器还没有。');
    if (!sec.items.length && sec.error) throw new ApiError(503, sec.error);
    rows = tab === 'latest' ? [...sec.items].sort(byDate) : sec.items;
  }
  if (hours && tab !== 'deep') {
    const now = Date.now();
    rows = rows.filter(row => {
      const date = Date.parse(row.date);
      return date >= now - hours * 3_600_000 && date <= now;
    });
  }
  const size = 20;
  const slice = rows.slice((page - 1) * size, page * size);
  const items: NewsItem[] = await Promise.all(slice.map(async (r, i) => {
    seen.set(r.url, r);
    return {
      id: urlToId(r.url), title: r.title, cat: r.topic || '新闻', huaren: isChineseRelated(r),
      medias: r.media_count || 0, ago: ago(r.date), rank: (page - 1) * size + i + 1,
      move: r.move === 'up' ? `▲${r.move_by || ''}` : r.move === 'down' ? `▼${r.move_by || ''}` : r.move === 'new' ? '新' : '–',
      images: -1, // 列表接口不带原图张数，进工作台才知道
      thumb: r.image ? await mediaOrNull(r.image) : null,
    };
  }));
  const at = feed.fetched_at ? new Date(feed.fetched_at) : null;
  return { items, total: rows.length, page, pageSize: size, updatedAt: at && !isNaN(+at) ? hhmm(at) : '', nextAt: '' };
}

type ServerArticle = { quick_title_tag_default?: boolean; url: string; title: string; title_native?: string; source: string; date: string; chars: number; paragraphs: string[]; images: string[]; foreign: boolean; minimum_article_images?: number; reference?: Article['reference'] };
const articles = new Map<string, Promise<ServerArticle>>();
function rawArticle(url: string, allowReference = false) {
  if (allowReference) return http.get<ServerArticle>('/article?allow_reference=1&url=' + encodeURIComponent(url), { timeoutMs: 50_000 });
  let hit = articles.get(url);
  if (!hit) {
    hit = http.get<ServerArticle>('/article?url=' + encodeURIComponent(url));
    hit.catch(() => articles.delete(url));
    articles.set(url, hit);
  }
  return hit;
}

async function article(id: string): Promise<Article> {
  const url = idToUrl(id);
  const a = await rawArticle(url);
  const row = seen.get(url);
  const images = await Promise.all(a.images.map(async p => ({ id: p, src: await mediaOrNull(p) })));
  return {
    id, title: a.title, nativeTitle: a.title_native, cat: row?.topic || '', source: a.source, sourceType: sourceType(a.url || url),
    date: (a.date || '').slice(0, 10), medias: row?.media_count || 0, url: a.url || url, paras: a.paragraphs, images,
    minimumImages: a.minimum_article_images, quickTitleTagDefault: a.quick_title_tag_default,
  };
}

export async function previewCollectedArticle(id: string): Promise<Article> {
  const url = idToUrl(id);
  const a = await rawArticle(url, true);
  return { id, title: a.title, nativeTitle: a.title_native, source: a.source, sourceType: sourceType(a.url || url),
    cat: '', date: (a.date || '').slice(0, 10), medias: 0, url: a.url || url, paras: a.paragraphs,
    images: await Promise.all(a.images.map(async p => ({ id: p, src: await mediaOrNull(p) }))),
    minimumImages: a.minimum_article_images, quickTitleTagDefault: a.quick_title_tag_default, reference: a.reference };
}

/* ---------- 图文 ---------- */

type ServerStory = { title: string; summary: string; now: string; timeline: { date: string; text: string }[]; facts: { label: string; value: string }[]; related: { title: string; date: string; url?: string }[] };

async function story(id: string, retry = false): Promise<Story> {
  if (!hasFeature('tuwen')) unavailable(MISSING.tuwen);
  const url = idToUrl(id);
  const site = workspaceSite;
  const s = await slow<ServerStory>('/tuwen/story?url=' + encodeURIComponent(url), 360, retry);
  return {
    headline: s.title, summary: s.summary,
    stats: s.facts.map(f => ({ v: f.value, l: f.label })),
    timeline: s.timeline.map(t => ({ d: t.date, t: t.text })),
    latest: s.now,
    refs: s.related.map(r => ({ date: r.date, title: r.title, url: r.url?.startsWith(`https://${site}/`) ? r.url : `https://${site}/?s=` + encodeURIComponent(r.title) })),
    images: [],
  };
}

async function shareCopy(id: string, format: TuwenCopyFormat, retry = false): Promise<TuwenCopy> {
  if (!hasFeature('tuwen')) unavailable(MISSING.tuwen);
  const query = new URLSearchParams({ url: idToUrl(id), format });
  return slow<TuwenCopy>('/tuwen/copy?' + query, 600, retry);
}

async function adaptDraft(id: string, draft: DraftAdaptation): Promise<TuwenCopy> {
  if (!hasFeature('tuwen')) unavailable(MISSING.tuwen);
  const url = idToUrl(id);
  const query = new URLSearchParams({ url });
  const job = await http.post<{ id: string }>('/tuwen/copy/adapt?' + query, draft);
  query.set('id', job.id);
  return slow<TuwenCopy>('/tuwen/copy/adapt?' + query, 600);
}

type Found = { images: { path: string; source: string }[]; removed: { duplicates: number; unsuitable: number } };
/** 一键找图：原文和相关媒体都找，去重、去掉不能用的；2–3 分钟 */
async function findImages(id: string, retry = false): Promise<{ images: Story['images']; note: string }> {
  if (!hasFeature('tuwen')) unavailable(MISSING.tuwen);
  const r = await slow<Found>('/tuwen/images?url=' + encodeURIComponent(idToUrl(id)), 600, retry);
  const images = await Promise.all(r.images.map(async im => ({ id: im.path, src: await mediaOrNull(im.path), from: im.source || '找到的图', picked: true })));
  const gone = r.removed.duplicates + r.removed.unsuitable;
  return { images, note: `找到 ${images.length} 张能用的${gone ? `，去掉了 ${gone} 张重复或不合适的` : ''}` };
}

/* ---------- 任务 ---------- */

type ServerJob = {
  script_style?: ScriptStyle;
  id: string; state: 'processing' | 'complete' | 'failed' | 'cancelled' | 'review'; author_draft?: Job['authorDraft']; progress: number; error: string; title: string;
  publication_title: string; source_url: string; uploaded: boolean; created_at: string; has_video: boolean; has_cover: boolean; in_works?: boolean; finished_work?: boolean;
  title_editable?: boolean;
  deep: boolean; brief?: boolean; script_ready: boolean; phase?: string; steps: { key: string; name: string; state: string; detail: string }[];
};
type ServerScript = { segments: string[]; chars: number; seconds: number; editable: boolean; ready: boolean };
type ServerVisuals = { editable: boolean; reason: string; items: { key: string; kind: string; seconds: number; frame: string; exists: boolean }[] };

const STATUS: Record<ServerJob['state'], Job['status']> = { processing: 'running', complete: 'done', failed: 'failed', cancelled: 'cancelled', review: 'review' };

function toJob(s: ServerJob): Job {
  const created = new Date(s.created_at);
  const now = s.steps.find(x => x.state === 'running') || s.steps.find(x => x.state !== 'done');
  const p = s.state === 'complete' ? 100 : s.progress;
  return {
    id: s.id, brief: s.brief, kind: s.deep ? 'deep' : s.uploaded ? 'upload' : 'quick',
    title: s.title || '新闻视频',
    status: STATUS[s.state] || 'running', progress: p, authorDraft: s.author_draft,
    stage: s.state === 'processing' ? (s.phase || now?.name || '处理中') : '',
    phase: p < 30 ? 0 : p < 80 ? 1 : 2,
    eta: '', createdAt: hhmm(created), day: dayOf(created),
    failReason: s.error || undefined,
    articleId: s.source_url ? urlToId(s.source_url) : undefined,
    sourceUrl: s.source_url || undefined,
    publishTitle: s.publication_title || s.title,
    titleEditable: s.title_editable,
    hasVideo: s.has_video,
    inWorks: s.in_works,
    finishedWork: s.finished_work,
    hasCover: s.has_cover,
    scriptStyle: s.script_style,
  };
}

const scripts = new Map<string, ServerScript>();
const scenesOf = new Map<string, Scene[]>();

async function job(id: string, full = false): Promise<Job> {
  const s = await http.get<ServerJob>(`/jobs/${id}`);
  const j = toJob(s);
  if (s.script_ready) {
    try {
      const sc = scripts.get(id) || await http.get<ServerScript>(`/jobs/${id}/script`);
      if (s.state === 'complete') scripts.set(id, sc);
      j.script = sc.segments;
      j.duration = sc.seconds || undefined;
    } catch { /* 文案还没好 */ }
  }
  if (full && s.state === 'complete') {
    if (s.deep) {
      // 服务器没装换画面接口时，这个地址会返回网页而不是 JSON
      const got = await http.get<ServerVisuals>(`/jobs/${id}/visuals`).catch(() => null);
      const v = got && Array.isArray(got.items) ? got : null;
      const scenes: Scene[] = v ? await Promise.all(v.items.map(async (x, i) => ({
        n: i + 1, key: x.key, type: (x.kind === 'video' ? '视频片段' : x.kind === 'card' ? '图表卡' : '照片') as Scene['type'],
        sec: x.seconds, src: await mediaOrNull(x.frame),
      }))) : [];
      scenesOf.set(id, scenes);
      j.scenes = scenes;
      if (!v) j.scenesNote = '暂时无法加载可编辑画面。';
      else if (!v.editable) j.scenesNote = v.reason || '这条视频的画面不能再换了。';
    } else {
      j.scenes = [];
      j.scenesNote = '只有深度解析视频可以换画面；快讯改口播后会重新配画面。';
    }
  }
  return j;
}

async function jobs(filter: 'all' | 'active' | 'failed'): Promise<Job[]> {
  const r = await http.get<{ jobs: ServerJob[] }>('/jobs?limit=100');
  const list = r.jobs.map(toJob);
  if (filter === 'active') return list.filter(j => j.status === 'running' || j.status === 'queued');
  if (filter === 'failed') return list.filter(j => j.status === 'failed' || j.status === 'cancelled');
  return list;
}

async function queue(): Promise<QueueInfo> {
  const r = await http.get<{ jobs: ServerJob[] }>('/jobs?limit=50');
  const list = r.jobs.map(toJob);
  const running: QueueItem[] = list.filter(j => j.status === 'running')
    .map(j => ({ id: j.id, title: j.title, kind: j.kind, status: 'running', progress: j.progress, stage: j.stage }));
  const today = list.filter(j => j.day === 'today' && j.status !== 'cancelled');
  return {
    running, queued: [], limit: 5,
    // 服务器现在不限每天条数（limit: null 显示「不限」）；这个工作区不能做深度时 limit 0
    quota: {
      quick: { used: today.filter(j => j.kind !== 'deep').length, limit: null },
      deep: { used: today.filter(j => j.kind === 'deep').length, limit: hasFeature('deep') ? null : 0 },
    },
  };
}

/* ---------- 制作选项 ---------- */

export type AudioRange = { default: number; min: number; max: number; step: number };
export type Options = { one_click_source_audio?: boolean; one_click_narration_styles?: ScriptStyleOption[]; manual_subtitle_translation?: boolean; voices: { id: string; name: string; code: string; provider: string }[]; providers: { id: string; ready: boolean }[]; default_voice: string; music: { id: string; name: string }[]; default_music: string; bgm_volume: { default: number; max: number }; durations: number[]; upload_durations: number[]; default_duration: number; source_volume?: { default: number; max: number }; manual_source_intro_seconds?: number; deep_durations?: number[]; brief_durations?: number[]; brief_video?: boolean; quick_title_tag?: boolean; default_deep_duration?: number; voice_deliveries?: { id: string; label: string; description: string }[]; voice_rate?: AudioRange; voice_volume_percent?: AudioRange; voice_preview?: boolean; deep_guidance?: boolean; deep_event_leads?: boolean; upload_limits?: { video_mb: number; image_mb?: number }; script_styles?: ScriptStyleOption[]; default_script_style?: string; news_brain?: boolean; editor_tools?: boolean; web_workflow?: boolean; download_tools?: boolean; works_board?: boolean; upload_layouts?: UploadLayoutOption[]; manual_subtitle_layouts?: UploadLayoutOption[] };
export type ScriptStyleOption = { id: ScriptStyle; label: string; description: string };
export async function loadTuwenCover(title: string, picture?: string) {
  const { path } = await http.post<{ path: string }>('/tuwen/cover', { title: Array.from(title.trim()).slice(0, 100).join(''), picture });
  return media(path);
}

export async function eventLeads(url: string, articleTitle?: string): Promise<EventLead[]> {
  const query = new URLSearchParams({ url });
  if (articleTitle !== undefined) {
    query.set('article', '1');
    query.set('title', articleTitle.slice(0, 140));
    query.set('complete_keywords', '1');
  }
  return (await http.get<{ searches: EventLead[] }>('/tuwen/leads?' + query)).searches;
}
export type UploadLayoutOption = { id: UploadLayout; name: string; available: boolean };
type WireOptions = Omit<Options, 'voice_rate'> & { voice_rate?: AudioRange | number; voice_rate_control?: AudioRange };
let optionRequest: { token: string; promise: Promise<Options> } | undefined;
export function options() {
  const token = http.getToken();
  if (optionRequest?.token === token) return optionRequest.promise;
  const vietnam = workspaceSite === WS.vn.site;
  const promise = http.get<WireOptions>('/options', { timeoutMs: 9000 }).then(({ voice_rate, voice_rate_control, ...options }) => ({
    ...options,
    voice_rate: voice_rate_control ?? (typeof voice_rate === 'number'
      ? vietnam ? { default: voice_rate, min: 0.8, max: 1.5, step: 0.05 } : undefined
      : voice_rate),
  }));
  optionRequest = { token, promise };
  promise.catch(() => { if (optionRequest?.promise === promise) optionRequest = undefined; });
  return promise;
}

export async function previewVoice(prefs: Prefs, signal: AbortSignal) {
  const token = http.getToken();
  const response = await fetch(BASE + '/options/voice-preview', {
    method: 'POST',
    signal,
    headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
    body: JSON.stringify({ voice: prefs.voice, voice_rate: prefs.speed, voice_volume_percent: prefs.voiceVol }),
  });
  if (response.status === 401 && http.getToken() === token) {
    http.setToken(null);
    window.dispatchEvent(new Event(AUTH_EXPIRED));
  }
  if (!response.ok || !response.headers.get('Content-Type')?.startsWith('audio/')) {
    const data = await response.json().catch(() => null);
    throw new ApiError(response.status, data?.error || '试听暂时不可用，请稍后重试。');
  }
  return response.blob();
}

const PREFS_KEY = 'kpos.prefs';
async function prefs(): Promise<Prefs> {
  const o = await options();
  const p = local<Prefs>(PREFS_KEY, { length: o.default_duration || 60, voice: o.default_voice, speed: o.voice_rate?.default ?? 1, voiceVol: o.voice_volume_percent?.default ?? 100, music: o.default_music, musicVol: o.bgm_volume.default });
  if (!o.voices.some(v => v.id === p.voice)) p.voice = o.default_voice;
  if (!o.music.some(m => m.id === p.music)) p.music = o.default_music;
  if (workspaceSite === WS.th.site) p.speed = THAI_NARRATION_RATE;
  p.musicVol = Math.min(p.musicVol, o.bgm_volume.max);
  return p;
}
async function savePrefs(patch: Partial<Prefs>) {
  const update = { ...patch };
  if (workspaceSite === WS.th.site) delete update.speed;
  saveLocal(PREFS_KEY, { ...local<Partial<Prefs>>(PREFS_KEY, {}), ...update });
  return prefs();
}

async function settings(p?: Partial<Prefs>, kind: 'standard' | 'deep' | 'brief' = 'standard') {
  const o = await options();
  const durations = kind === 'deep' ? (o.deep_durations ?? [180])
    : kind === 'brief' ? (o.brief_durations ?? [60]) : o.upload_durations;
  const preferred = kind === 'deep' ? (o.default_deep_duration ?? 180) : o.default_duration;
  const fallback = durations?.includes(preferred) ? preferred : durations?.[0];
  const duration = durations?.includes(p?.length ?? -1) ? p?.length : fallback;
  return {
    voice: p?.voice, music: p?.music, bgm_volume: p?.musicVol,
    duration, target_duration: duration, voice_delivery: p?.voiceDelivery,
    voice_rate: o.voice_rate || workspaceSite === WS.vn.site ? p?.speed : undefined,
    voice_volume_percent: o.voice_volume_percent ? p?.voiceVol : undefined,
  };
}

/* ---------- 公众号 ---------- */

const RECENT_KEY = 'kpos.wechat.recent';
function recent(): WechatItem[] {
  try {
    const all = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]') as (WechatItem & { savedAt: number })[];
    return all.filter(w => Date.now() - w.savedAt < 7 * 86_400_000);
  } catch { return []; }
}

async function wechatExtract(urls: string[]): Promise<WechatItem[]> {
  if (!urls.length) throw new ApiError(400, '先贴公众号文章链接。');
  if (urls.length > 5) throw new ApiError(400, '一次最多 5 条。');
  const out: WechatItem[] = [];
  for (const url of urls) {
    const a = await rawArticle(url);
    out.push({ id: urlToId(a.url || url), title: a.title, account: a.source, at: (a.date || '').slice(0, 10), images: a.images.length, chars: a.chars, summary: (a.paragraphs[0] || '').slice(0, 90) });
  }
  const keep = [...out.map(w => ({ ...w, savedAt: Date.now() })), ...recent().filter(r => !out.some(o => o.id === r.id))].slice(0, 30);
  saveLocal(RECENT_KEY, keep);
  return out;
}

/* ---------- 改口播、换画面 ---------- */

export type GenerationSettings = Omit<Awaited<ReturnType<typeof settings>>, 'duration'> & {
  source_volume?: number;
  automatic_duration_available?: boolean;
};
export async function originalGenerationSettings(id: string) {
  return http.get<GenerationSettings>(`/jobs/${id}/generation-settings`);
}
export async function rerenderSettings(prefs: Prefs, job: Pick<Job, "kind" | "brief">, sourceVolume?: number, automaticDuration = false) {
  const sound = await settings(prefs, job.brief ? 'brief' : job.kind === 'deep' ? 'deep' : 'standard');
  return { ...sound, source_volume: sourceVolume, ...(automaticDuration && prefs.length === 0 ? { target_duration: 0 } : {}) };
}

async function regenerate(id: string, b: { script: string; scenes: Scene[]; generationSettings?: GenerationSettings }): Promise<Job> {
  const before = scenesOf.get(id) || [];
  const segments = b.script.split(/\n{2,}/).map(x => x.trim()).filter(Boolean);
  const oldScript = (scripts.get(id)?.segments || []).join('\n\n');
  const scriptChanged = b.script !== oldScript;
  const changes: { key: string; action: 'remove' | 'replace'; upload?: string; picture?: string }[] = [];
  for (const s of before) if (s.key && !b.scenes.some(x => x.key === s.key)) changes.push({ key: s.key, action: 'remove' });
  for (const s of b.scenes) {
    if (!s.changed || !s.key) continue;
    if (s.replacementPicture) {
      changes.push({ key: s.key, action: 'replace', picture: s.replacementPicture });
      continue;
    }
    if (!s.src || !s.src.startsWith('blob:')) throw new ApiError(400, '请重新选择替换图片。');
    const file = await fetch(s.src).then(r => r.blob());
    const form = new FormData();
    form.append('file', file, `scene-${s.n}.${(file.type.split('/')[1] || 'jpg').replace('jpeg', 'jpg')}`);
    const up = await http.post<{ upload_id: string }>('/uploads', form);
    changes.push({ key: s.key, action: 'replace', upload: up.upload_id });
  }
  const r = changes.length
    ? await http.post<ServerJob>(`/jobs/${id}/revisuals`, { changes, ...(scriptChanged ? { segments } : {}), generation_settings: b.generationSettings })
    : await http.post<ServerJob>(`/jobs/${id}/rescript`, { segments, generation_settings: b.generationSettings });
  return toJob(r);
}

/* ---------- 手动上传 ---------- */

async function uploadJob(b: { blobs?: File[]; mode: 'rewrite' | 'verbatim'; layout?: UploadLayout; scriptStyle?: ScriptStyle; titleTag?: boolean; text: string; title: string; date: string; signoff: boolean; origVol: number; sourceIntroSeconds?: number; prefs: Prefs }): Promise<Job> {
  const ids: string[] = [];
  for (const f of b.blobs || []) {
    ids.push(await uploadManualMaterial(f, http, BASE));
  }
  const { duration, target_duration, ...production } = await settings(b.prefs);
  const r = await http.post<ServerJob>('/jobs/upload', {
    upload_ids: ids, mode: b.mode, layout: b.layout, title_tag: b.titleTag, text: b.text, title: b.title, date: b.date, signoff: b.signoff,
    source_volume: b.origVol, source_intro_seconds: b.sourceIntroSeconds, script_style: b.mode === 'rewrite' ? b.scriptStyle : undefined, ...production,
    ...(b.prefs.length !== 0 ? { duration, target_duration } : {}),
  });
  return toJob(r);
}

/* ---------- 对外：和演示模式的 api 同一套函数 ---------- */

export const liveApi = {
  login: async (code: string, _remember: boolean) => {
    const r = await http.post<{ token: string; user: ServerUser }>('/login', { employee_id: code });
    return { token: r.token, me: toMe(r.user) };
  },
  logout: () => http.post('/logout'),
  me: async () => toMe((await http.get<{ user: ServerUser }>('/me')).user),
  switchWorkspace: async (_id: string): Promise<Me> => unavailable(MISSING.workspace),

  queue,
  prefs,
  savePrefs,
  creativeStyle: () => http.get<{ style: ScriptStyle }>('/creative-style'),
  saveCreativeStyle: (style: ScriptStyle) => http.put<{ style: ScriptStyle }>('/creative-style', { style }),

  news: loadNews,
  resolve: async (url: string) => {
    if (!/^https?:\/\//i.test(url)) throw new ApiError(400, '请贴完整的新闻链接（http 开头）。');
    const a = await rawArticle(url);
    return { id: urlToId(a.url || url) };
  },
  article,
  story,
  shareCopy,
  adaptDraft,
  findImages,

  createJob: async (b: CreateJobInput) => {
    if (!b.articleId) throw new ApiError(400, '缺少新闻链接。');
    const p = b.prefs || await prefs();
    const deep = b.kind === 'deep';
    const payload = { url: idToUrl(b.articleId), deep: deep && !b.brief, brief: b.brief, script_style: b.scriptStyle, title_tag: deep ? undefined : b.titleTag,
      original_pictures: b.originalPictures, reference_pictures: b.referencePictures, story_background: b.storyBackground,
      ...await settings(p, b.brief ? "brief" : deep ? "deep" : "standard") };
    let referenceId = b.articleVideoUploadId;
    if (deep && (b.referenceFile || b.referenceUrl || b.referenceUrls?.length)) {
      const o = await options();
      if (!o.deep_guidance) unavailable('这个工作区暂不支持参考视频。');
      if (b.referenceUrls?.length && !o.deep_event_leads) unavailable('这个工作区暂不支持多个参考视频链接。');
      if (b.referenceFile && !referenceId) {
        const max = o.upload_limits?.video_mb ?? 200;
        if (b.referenceFile.size > max * 1024 * 1024) throw new ApiError(400, `参考视频不能超过 ${max} MB。`);
        const form = new FormData();
        form.append('file', b.referenceFile, b.referenceFile.name);
        const result = await http.post<{ upload_id: string; kind: string }>('/uploads', form);
        if (result.kind !== 'video') throw new ApiError(400, '请选择视频文件。');
        referenceId = result.upload_id;
      }
    }
    const r = await http.post<ServerJob>('/jobs', {
      ...payload,
      author_review: workspaceSite === WS.th.site && !deep,
      ...(deep ? { deep_focus: b.hint, deep_video_url: b.referenceUrl, deep_video_urls: b.referenceUrls, deep_video_upload_id: referenceId }
        : { quick_video_upload_id: b.articleVideoUploadId }),
    });
    return toJob(r);
  },
  jobs,
  job: (id: string) => job(id),
  jobFull: (id: string) => job(id, true),
  cancel: async (id: string) => toJob(await http.post<ServerJob>(`/jobs/${id}/cancel`)),
  retry: async (id: string, generationSettings?: GenerationSettings) => toJob(await http.post<ServerJob>(`/jobs/${id}/retry`, { idempotency_key: `${id}-${Date.now()}`, generation_settings: generationSettings })),
  regenerate,

  draft: async (_id: string): Promise<DeepDraft> => unavailable(MISSING.review),
  saveDraft: async (_id: string, _b: unknown): Promise<DeepDraft> => unavailable(MISSING.review),
  rewritePara: async (_id: string, _key: string): Promise<DeepDraft> => unavailable(MISSING.review),
  confirm: async (_id: string): Promise<Job> => unavailable(MISSING.review),
  confirmAuthor: async (id: string, title: string, script: string) =>
    toJob(await http.post<ServerJob>(`/jobs/${id}/author/confirm`, { title, script })),
  generateAuthor: async (id: string) => toJob(await http.post<ServerJob>(`/jobs/${id}/author/generate`)),


  wechatExtract,
  wechatRecent: async () => recent(),

  smartSearch: async (_b: unknown): Promise<SmartResult> => unavailable(MISSING.smart),
  smartJob: async (_b: unknown): Promise<Job> => unavailable(MISSING.smart),

  uploadJob,
};
