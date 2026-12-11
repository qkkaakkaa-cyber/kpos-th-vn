import { tr } from "../locale";
// 工作台：一篇文章在这里做视频（快讯 / 深度，可写提示）或做图文（来龙去脉、找图、分享文案）
import { useRef, useState } from 'react';
import { Icon } from '../../shared/icons';
import { go, Link } from '../../shared/router';
import { copyText, ErrorBox, Loading, Seg, Thumb, useAsync, useToast } from '../../shared/ui';
import { api, can, LIVE } from '../api';
import { ArticleCard, ProdOptions, RemovablePicture, usePrefs, useProductionOptions } from '../components';
import { WorkspaceSwitch } from '../layout/Shell';
import { useSession } from '../session';
import { ScriptStylePicker, useCreationStyle } from '../ScriptStyle';
import { eventLeads, loadTuwenCover, previewCollectedArticle } from '../live';
import { useThaiReading } from '../ThaiReading';
import { vietnamNarrationRate } from '../types';
import { ArticleMaterials } from './ArticleMaterials';
import type { Article, DraftFormat, JobKind, NewsroomStyle, Story } from '../types';

const HINTS = ['讲清楚时间线', '对华人、游客有什么影响', '各方怎么说', '和以前类似的事对比', '多用官方数字', '接下来会怎样'];

type TextTool = 'story' | 'images' | 'copy';

export function Workbench({ id, mode, kind: kind0, returnTo, tool = 'copy', fromResearch = false }: { id: string; mode: 'video' | 'text'; kind: JobKind | 'brief'; returnTo: string; tool?: TextTool; fromResearch?: boolean }) {
  const collected = LIVE && returnTo.startsWith('/brain/');
  let storyBackground: string | undefined;
  if (fromResearch) {
    try {
      const saved = JSON.parse(sessionStorage.getItem('kpos.editor.articleDraft') || 'null');
      if (saved?.id === id && typeof saved.text === 'string') storyBackground = saved.text.slice(0, 6000);
    } catch { /* Article remains usable without a local draft. */ }
  }
  const { data: a, error, loading, reload } = useAsync(() => collected ? previewCollectedArticle(id) : api.article(id), [id, collected]);
  const switchMode = (mode: 'video' | 'text') => {
    const query = new URLSearchParams(location.hash.split('?')[1] || '');
    query.set('mode', mode);
    go(`/work/${id}?${query}`);
  };
  return (
    <>
      <header className="top">
        <Link to={returnTo} className="back"><Icon name="left" />{tr("换一条")}</Link>
        <h1>{tr("工作台")}</h1><span className="sub">{tr("第 2 步：选择怎么做")}</span>
        <div className="right">{a?.url && <a className="btn ghost" href={a.url} target="_blank" rel="noreferrer noopener"><Icon name="out" size={16} color="#6A55A0" />{tr("原网页")}</a>}<WorkspaceSwitch /></div>
      </header>
      {loading ? <Loading rows={6} /> : error ? <div className="body"><ErrorBox error={error} retry={reload} /></div> :
        a?.reference ? <CollectedArticle a={a} returnTo={returnTo} retry={reload} /> : a && <WorkbenchArticle key={a.id} a={a} mode={mode} kind={kind0} tool={tool} switchMode={switchMode} storyBackground={storyBackground} />}
    </>
  );
}

function CollectedArticle({ a, returnTo, retry }: { a: Article; returnTo: string; retry: () => void }) {
  const { language, me } = useSession();
  const { keywords, loading } = useArticleKeywords(a);
  const title = language === 'th' && a.nativeTitle ? a.nativeTitle : a.title;
  const summary = a.reference?.summary;
  const { reading } = useThaiReading([title, summary]);
  return <div className="body"><section className="card pad col" style={{ gap: 14, width: '100%', maxWidth: 760 }}>
    <div className="note" role="status">{tr("来源网站无法读取全文。这里显示新闻大脑已收录的信息。")}</div>
    <h2>{reading(title)}</h2>
    <div className="muted">{a.source} · {a.date}</div>
    {summary && <><strong>{tr("事件摘要（并非该篇原文）")}</strong><p>{reading(summary)}</p></>}
    {LIVE && me?.workspace.id === 'th' && <ArticleMaterials key={a.id} keywords={keywords} />}
    <ArticleSocialSearch keywords={keywords} loading={loading} thai={me?.workspace.id === 'th'} />
    <div className="row wrap">
      <Link to={returnTo} className="btn primary">{tr("回事件查看其他来源")}</Link>
      <a className="btn ghost" href={a.url} target="_blank" rel="noreferrer">{tr("在原站打开")}</a>
      <button className="btn soft" onClick={retry}>{tr("重新读取原文")}</button>
    </div>
    <small className="muted">{tr("新闻网站无法读取全文时，请选同一事件的其他来源制作。")}</small>
  </section></div>;
}

function useArticleKeywords(article: Article) {
  const title = article.title.trim() || article.nativeTitle?.trim() || '';
  const { data, loading } = useAsync(async () =>
    LIVE && article.url ? eventLeads(article.url, title) : [], [article.url, title]);
  const fallback = article.nativeTitle?.trim() || title;
  const terms = (data ?? []).slice(0, 3).map(lead => lead.keyword);
  const keywords = terms.length ? terms : fallback ? [fallback] : [];
  return { keywords, loading };
}

function ArticleSocialSearch({ keywords, loading, thai }: { keywords: string[]; loading: boolean; thai?: boolean }) {
  return <div className="col" role="group" aria-label={tr("搜索关键词")} style={{ gap: 8, minWidth: 0 }}>
    <strong className="small">{tr("搜索关键词")}</strong>
    {loading && <small className="muted" role="status">{tr("正在整理关键词…")}</small>}
    {keywords.map(keyword => {
      const query = new URLSearchParams({ q: keyword });
      return <div key={keyword} className="row wrap" style={{ gap: 8 }}>
        <span className="sb">{keyword}</span>
        {(thai ? [
          [tr('搜索 Facebook'), 'https://www.facebook.com/search/videos/?' + query],
          [tr('搜索 YouTube'), 'https://www.youtube.com/results?' + new URLSearchParams({ search_query: keyword })],
        ] : [
          ['TikTok', 'https://www.tiktok.com/search/video'],
          ['Facebook', 'https://www.facebook.com/search/posts/'],
          ['X', 'https://x.com/search'],
        ].map(([name, url]) => [name, `${url}?${query}`])).map(([platform, url]) => <a key={platform} aria-label={`${keyword} · ${platform}`}
          className="btn soft sm" href={url} target="_blank" rel="noopener noreferrer">
          {platform}<Icon name="out" size={14} />
        </a>)}
      </div>;
    })}
  </div>;
}

function WorkbenchArticle({ a, mode, kind, tool, switchMode, storyBackground }: {
  a: Article; mode: 'video' | 'text'; kind: JobKind | 'brief'; tool: TextTool; switchMode: (mode: 'video' | 'text') => void; storyBackground?: string;
}) {
  const { me } = useSession();
  const { keywords, loading } = useArticleKeywords(a);
  const [candidates, setCandidates] = useState<Story['images']>();
  const [removed, setRemoved] = useState<string[]>([]);
  const originals = a.images.filter(picture => !removed.includes(picture.id));
  const pictures = [...new Map((candidates ?? [])
    .filter(picture => !removed.includes(picture.id)).map(picture => [picture.id, picture])).values()];
  const remove = (id: string) => setRemoved(current => [...current, id]);
  const search = LIVE && me?.workspace.id === 'th' && a.url
    ? <ArticleMaterials keywords={keywords} />
    : undefined;
  return <div className="body">
    <ArticleCard a={mode === 'video' ? { ...a, images: originals } : a} actions={search} onRemovePicture={mode === 'video' ? remove : undefined}>
      <ArticleSocialSearch keywords={keywords} loading={loading} thai={me?.workspace.id === 'th'} />
      <div hidden={mode !== 'video'}>
        {can('tuwen') && <VideoPictureCandidates articleId={a.id} pictures={pictures} searched={candidates !== undefined}
          onFound={rows => setCandidates(rows.slice(0, 8))} onRemove={remove} />}
        {!!removed.length && <button type="button" className="btn ghost sm" onClick={() => setRemoved(current => current.slice(0, -1))}>{tr("撤销上次删图")}</button>}
      </div>
    </ArticleCard>
    <aside className="card col" style={{ flex: '0 0 440px', gap: 0 }}>
      <div className="pad col" style={{ gap: 12, paddingBottom: 0 }}>
        <span className="h2">{tr("制作区")}</span>{mode === 'video' && <small className="muted">{tr("成片语言：中文（口播和字幕）")}</small>}
        <div className="seg" style={{ display: 'flex' }}>
          <button style={{ flex: 1 }} className={mode === 'video' ? 'on' : ''} onClick={() => switchMode('video')}>{tr("做视频")}</button>
          <button style={{ flex: 1 }} className={mode === 'text' ? 'on' : ''} onClick={() => switchMode('text')}>{tr("做图文")}</button>
        </div>
      </div>
      {mode === 'video' ? <MakeVideo key={kind} a={{ ...a, images: originals }} kind0={kind} pictures={pictures} storyBackground={storyBackground}
        pictureSelectionEdited={!!(removed.length || pictures.length)} /> : <MakeTextInner key={tool} a={a} initialTool={tool} />}
    </aside>
  </div>;
}

function VideoPictureCandidates({ articleId, pictures, searched, onFound, onRemove }: {
  articleId: string; pictures: Story['images']; searched: boolean;
  onFound: (pictures: Story['images']) => void; onRemove: (id: string) => void;
}) {
  const [finding, setFinding] = useState(false);
  const [error, setError] = useState<Error>();
  async function find() {
    setFinding(true);
    setError(undefined);
    try {
      const result = await api.findImages(articleId, !!error);
      onFound(result.images.filter(picture => picture.from !== '原文' && (picture.src || !LIVE)).slice(0, 8));
    } catch (e) {
      setError(e instanceof Error ? e : new Error('找图失败，请重试。'));
    } finally {
      setFinding(false);
    }
  }
  return <div className="col" style={{ gap: 8 }}>
    <div className="row wrap" style={{ gap: 8 }}>
      <button type="button" className="btn soft sm" disabled={finding || searched} onClick={() => void find()}>
        <Icon name="image" size={16} />{finding ? tr("正在找图…") : tr("一键找图")}
      </button>
      <span className="small muted" role="status">{finding ? tr("正在查找同一事件的配图") : searched ? `已保留 ${pictures.length} 张候选图` : ''}</span>
    </div>
    {error && <ErrorBox error={error} />}
    {!!pictures.length && <div className="row wrap" style={{ gap: 8 }} aria-label={tr("候选图")}>
      {pictures.map((picture, i) => <div key={picture.id} className="col" style={{ width: 96, gap: 3 }}>
        <RemovablePicture src={picture.src} index={i} label={`删除候选图 ${i + 1}`} remove={() => onRemove(picture.id)} />
        <span className="small muted ell" title={picture.from}>{picture.from || tr("相关报道")}</span>
      </div>)}
    </div>}
  </div>;
}

function MakeVideo({ a, kind0, pictures, pictureSelectionEdited, storyBackground }: {
  a: Article; kind0: JobKind | 'brief'; pictures: Story['images']; pictureSelectionEdited: boolean; storyBackground?: string;
}) {
  const { queue, refreshQueue, me } = useSession();
  const toast = useToast();
  const [titleTagOverride, setTitleTagOverride] = useState<boolean>();
  const titleTag = titleTagOverride ?? a.quickTitleTagDefault ?? false;
  const [selectedKind, setKind] = useState<JobKind | "brief">(kind0);
  const { value: scriptStyle, choose: setScriptStyle, loading: styleLoading } = useCreationStyle();
  const [hint, setHint] = useState('');
  const [referenceUrl, setReferenceUrl] = useState('');
  const [referenceUrls, setReferenceUrls] = useState(['']);
  const [referenceFile, setReferenceFile] = useState<File>();
  const referenceInput = useRef<HTMLInputElement>(null);
  const productionOptions = useProductionOptions();
  const vietnam = me?.workspace.id === 'vn';
  const [prefs, setPrefs] = usePrefs(vietnam ? vietnamNarrationRate() : undefined);
  const [deepLength, setDeepLength] = useState(0);
  const [briefLength, setBriefLength] = useState(0);
  const [busy, setBusy] = useState(false);
  const qq = queue?.quota;
  const left = (k: 'quick' | 'deep') => !qq ? '' : qq[k].limit === null ? '今天不限' : `今天 ${qq[k].used}/${qq[k].limit}`;
  const noDeep = qq?.deep.limit === 0;
  const kind = (noDeep && (selectedKind === 'deep' || selectedKind === 'brief')) ||
    (selectedKind === 'brief' && productionOptions?.brief_video === false) ? 'quick' : selectedKind;
  const standardDuration = kind !== 'deep' && kind !== 'brief';
  const selectedPrefs = standardDuration ? prefs : { ...prefs, length: kind === 'deep' ? deepLength : briefLength };
  const full = !!queue && queue.running.length + queue.queued.length >= queue.limit;
  const minimumImages = pictureSelectionEdited ? Math.max(2, a.minimumImages ?? 2) : a.minimumImages ?? 2;
  const tooFew = a.images.length + pictures.length < minimumImages;

  async function submit() {
    setBusy(true);
    try {
      const guidance = kind === 'deep' ? {
        hint: hint.trim(), referenceFile,
        ...(productionOptions?.deep_event_leads
          ? { referenceUrls: referenceUrls.map(url => url.trim()).filter(Boolean) }
          : { referenceUrl: referenceUrl.trim() || undefined }),
      } : {};
      const j = await api.createJob({ kind: kind === 'brief' ? 'deep' : kind, brief: kind === 'brief', articleId: a.id, scriptStyle, storyBackground, ...guidance, prefs: selectedPrefs,
        titleTag: kind === "quick" && productionOptions?.quick_title_tag ? titleTag : undefined,
        originalPictures: pictureSelectionEdited ? a.images.map(picture => picture.id) : undefined,
        referencePictures: pictures.length ? pictures.map(picture => picture.id) : undefined });
      refreshQueue();
      go('/progress/' + j.id);
    } catch (e: any) { toast(e.message); } finally { setBusy(false); }
  }

  return (
    <div className="pad col" style={{ gap: 16 }}>
      {storyBackground && <details className="note">
        <summary>{tr("已带入查证稿")}</summary>
        <p style={{ whiteSpace: 'pre-wrap' }}>{storyBackground}</p>
      </details>}
      <div className="col" style={{ gap: 10 }} role="radiogroup" aria-label={tr("做成哪种视频")}>
        <button type="button" className={'opt' + (kind === 'quick' ? ' on' : '')} onClick={() => setKind('quick')} role="radio" aria-checked={kind === 'quick'}>
          <span className="radio" /><span className="col grow" style={{ gap: 0 }}><b style={{ fontSize: 16 }}>{tr("快讯")}</b><span className="small muted">{tr("按原文改写 · 约 3 分钟做好")}</span></span><span className="small muted">{left('quick')}</span>
        </button>
        {productionOptions?.brief_video && !noDeep && <button type="button" className={'opt' + (kind === 'brief' ? ' on' : '')}
          onClick={() => setKind('brief')} role="radio" aria-checked={kind === 'brief'}>
          <span className="radio" /><span className="col grow"><b>{tr("1分钟看懂")}</b><span className="small muted">{tr("讲清一个名词或手法")}</span></span>
          <span className="small muted">{left('deep')}</span>
        </button>}
        <button type="button" className={'opt' + (kind === 'deep' ? ' on' : '')} disabled={noDeep} onClick={() => setKind('deep')} role="radio" aria-checked={kind === 'deep'} style={noDeep ? { opacity: .55 } : undefined}>
          <span className="radio" /><span className="col grow" style={{ gap: 0 }}><b style={{ fontSize: 16, color: kind === 'deep' ? 'var(--p-deep)' : undefined }}>{tr("深度解析")}</b><span className="small muted">{tr("2 到 3 分钟，自动查来龙去脉、配现场画面 · 约 9 分钟做好")}</span></span><span className="small muted">{noDeep ? (LIVE ? '这个工作区没开通' : `${me?.roleName}不能做`) : left('deep')}</span>
        </button>
      </div>

      {kind === 'quick' && productionOptions?.quick_title_tag && <label className="row small">
        <input type="checkbox" checked={titleTag} disabled={busy} onChange={e => setTitleTagOverride(e.target.checked)} />
        {tr("封面和画面加「THAIS快讯」标签")}
      </label>}
      {kind === 'brief' && <small className="muted">{tr("封面和画面带黄色「1分钟看懂」标签")}</small>}
      {kind === 'deep' && <small className="muted">{tr("封面和画面带蓝色「深度解析」标签")}</small>}
      <ScriptStylePicker value={scriptStyle} onChange={setScriptStyle} />

      {kind === 'deep' && (
        <div className="col" style={{ gap: 8 }}>
          <label className="lab">{tr("给深度的提示") + " "}<span className="small muted" style={{ fontWeight: 500 }}>{tr("（可选）想让这条深度重点讲什么")}</span>
            <textarea className="in" rows={3} value={hint} maxLength={300} onChange={e => setHint(e.target.value)} placeholder={tr("比如：重点讲对清莱华人和游客的影响，交代清楚污染从哪来")} style={{ fontSize: 14, lineHeight: '22px' }} />
          </label>
          <span className="small muted">{tr("点一下加到提示里：")}</span>
          <span className="row wrap" style={{ gap: 6 }}>
            {HINTS.map(h => <button key={h} type="button" className="chip c-p" style={{ border: 0, padding: '3px 10px', fontSize: 12 }} onClick={() => setHint(t => (t ? t.replace(/[，。\s]*$/, '，') : '') + h)}>＋ {tr(h)}</button>)}
          </span>
          <span className="small muted">{tr("提示只决定讲哪些角度；资料里查不到的不会编进文案。")}</span>
          {productionOptions?.deep_guidance && <>
            {productionOptions.deep_event_leads
              ? <FieldVideos url={a.url} links={referenceUrls} onChange={setReferenceUrls} busy={busy} />
              : <label className="lab">{tr("参考视频链接（可选）")}<input className="in" type="url" value={referenceUrl} maxLength={2048} disabled={busy}
                onChange={e => setReferenceUrl(e.target.value)} placeholder={tr("公开的 YouTube 视频链接")} />
            </label>}
            <div className="row wrap">
              <button className="btn ghost sm" type="button" disabled={busy} onClick={() => referenceInput.current?.click()}>
                {referenceFile ? tr("更换参考视频") : tr("上传参考视频（可选）")}
              </button>
              {referenceFile && <span className="small muted">{referenceFile.name}</span>}
              <input type="file" ref={referenceInput} accept=".mp4,.mov,.avi,.flv,.mkv,.webm" hidden disabled={busy}
                onChange={e => { if (e.target.files?.[0]) setReferenceFile(e.target.files[0]); }} />
            </div>
            {referenceFile && <button className="btn ghost sm" type="button" disabled={busy}
              onClick={() => {
                if (referenceInput.current) referenceInput.current.value = '';
                setReferenceFile(undefined);
              }}>{tr("移除") + " "}{referenceFile.name}</button>}
            <span className="small muted">{tr("参考视频通过同一事件的画面核对后才会采用。")}</span>
          </>}
        </div>
      )}

      <ProdOptions value={selectedPrefs} onChange={next => {
        if (kind === 'deep') setDeepLength(next.length);
        if (kind === 'brief') setBriefLength(next.length);
        setPrefs(standardDuration ? next : { ...next, length: prefs.length });
      }} lengths={kind === 'deep' ? [180] : kind === 'brief' ? [60] : [30, 45, 60, 90]}
        durationMode={kind === 'deep' || kind === 'brief' ? kind : 'standard'} persistLength={standardDuration} persistRate={!vietnam} />

      {a.minimumImages === 0 && <div className="tip small">{tr("制作前先搜索同事件的视频和图片，剪辑时优先使用核对通过的素材。")}</div>}
      {kind === 'deep' && a.minimumImages !== 0 && <div className="tip small">{tr("深度解析会自动做这些：查")}{me?.workspace.name}{tr("之前的相关报道 → 理出来龙去脉 → 写口播 →") + " "}{LIVE ? '' : '稿子写好后等你确认 → '}{tr("找现场视频 → 配音剪辑。")}</div>}
      {tooFew && <div className="note">{tr("这篇新闻需要至少") + " "}{minimumImages}{tr("张可用图片。")}{can('tuwen') ? tr("可以点原图旁的「一键找图」补图。") : tr("可以换一条，或在「手动上传」使用自己的素材。")}</div>}
      {full && <div className="note">{tr("同时最多") + " "}{queue!.limit}{tr("条在做，等前面做完一条再提交。")}</div>}

      <button className="btn lg" style={{ height: 54, fontSize: 16 }} disabled={busy || styleLoading || tooFew || full || (kind === 'deep' && noDeep)} onClick={submit}>
        {busy ? tr("提交中…") : kind === 'deep' ? tr("一键生成深度视频") : kind === 'brief' ? tr("生成1分钟看懂") : tr("一键生成快讯")}
      </button>
      <span className="small muted" style={{ textAlign: 'center' }}>{tr("提交后可以先做别的，做好了在「生成记录」里")}</span>
    </div>
  );
}

function FieldVideos({ url, links, onChange, busy }: {
  url?: string; links: string[]; onChange: (links: string[]) => void; busy: boolean;
}) {
  const leads = useAsync(() => url ? eventLeads(url) : Promise.resolve([]), [url]);
  return <div className="col" style={{ gap: 8 }}>
    <b className="lab">{tr("现场视频") + " "}<span className="small muted">{tr("（可选，最多 3 条）")}</span></b>
    {!!leads.data?.length && <div className="col" style={{ gap: 8 }}>
      <span className="small muted">{tr("用文章已有的关键词找现场画面：")}</span>
      {leads.data.map(lead => <div className="row wrap" style={{ gap: 6 }} key={lead.keyword}>
        <span className="small">{lead.keyword}</span>
        {(['facebook', 'tiktok', 'youtube'] as const).map((site, i) => {
          const href = lead[site];
          const hosts = ['https://www.facebook.com/search/videos/', 'https://www.tiktok.com/search/video', 'https://www.youtube.com/results'];
          return href?.startsWith(hosts[i] + '?') && <a className="btn ghost sm" href={href} key={site} target="_blank" rel="noopener noreferrer">
            {['Facebook', 'TikTok', 'YouTube'][i]}
          </a>;
        })}
      </div>)}
    </div>}
    {links.map((link, i) => <div className="row" style={{ gap: 6 }} key={i}>
      <input className="in grow" type="url" aria-label={`现场视频链接 ${i + 1}`} placeholder={tr("粘贴公开的 Facebook、TikTok 或 YouTube 视频链接")}
        value={link} maxLength={2048} disabled={busy} onChange={e => onChange(links.map((value, n) => n === i ? e.target.value : value))} />
      {links.length > 1 && <button className="btn ghost sm" type="button" disabled={busy}
        aria-label={`移除现场视频链接 ${i + 1}`} onClick={() => onChange(links.filter((_, n) => n !== i))}>{tr("移除")}</button>}
    </div>)}
    {links.length < 3 && <div><button className="btn ghost sm" type="button" disabled={busy}
      onClick={() => onChange([...links, ''])}>{tr("＋ 添加视频链接")}</button></div>}
  </div>;
}

type ShareFormat = 'original' | 'story' | 'full';
type ShareDraft = { title: string; body: string; topics?: string };
const COPY_LABEL = { original: '原文', platform: '小红书版', full: '完整版', story: '来龙去脉' };
const ADAPT_FORMATS: { value: DraftFormat; label: string }[] = [
  { value: 'full', label: '完整版' }, { value: 'platform', label: '小红书版' }, { value: 'story', label: '来龙去脉' },
];
const NEWSROOM_STYLES: { value: NewsroomStyle; label: string }[] = [
  { value: 'standard', label: '中文社标准' }, { value: 'bbc', label: 'BBC 式 · 事实与背景' },
  { value: 'cnn', label: 'CNN 式 · 进展与回应' }, { value: 'nikkei', label: '日经式 · 数据与影响' },
];

function exportDraft(draft: ShareDraft) {
  return [draft.title, draft.body, draft.topics].filter(part => part?.trim()).join('\n\n');
}

function saveDraft(draft: ShareDraft, label: string) {
  const name = draft.title.trim().replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_').slice(0, 65) || '图文';
  const url = URL.createObjectURL(new Blob(['\ufeff', exportDraft(draft)], { type: 'text/plain;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `${name}-${label}.txt`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
}

function MakeTextInner({ a, initialTool }: { a: Article; initialTool: TextTool }) {
  const toast = useToast();
  const research = can('tuwen');
  const [tab, setTab] = useState<TextTool>(initialTool === 'story' && !research ? 'copy' : initialTool);
  const [storyRun, setStoryRun] = useState(0);
  const { data: story, error, loading } = useAsync(() => storyRun ? api.story(a.id, storyRun > 1) : Promise.resolve(undefined), [storyRun, a.id]);
  const { reading: storyReading } = useThaiReading(story ? [story.headline, story.summary, story.latest, ...story.timeline.map(t => t.t), ...story.stats.flatMap(s => [s.l, s.v]), ...story.refs.map(r => r.title)] : []);
  const [format, setFormat] = useState<ShareFormat>(research ? 'full' : 'original');
  const [drafts, setDrafts] = useState<Partial<Record<ShareFormat, ShareDraft>>>({});
  const [generating, setGenerating] = useState(false);
  const [copyError, setCopyError] = useState<Error>();
  const [additional, setAdditional] = useState<Story['images']>([]);
  const [overrides, setOverrides] = useState<Record<string, boolean>>({});
  const originals = a.images.filter(im => im.src || !LIVE).map(im => ({ ...im, from: '原文', picked: true }));
  const images = [...new Map([...originals, ...additional.filter(im => (im.src || !LIVE) && (!originals.length || im.from !== '原文'))].map(im => [im.id, im])).values()]
    .map(im => ({ ...im, picked: overrides[im.id] ?? im.picked }));
  const picked = images.filter(x => x.picked);
  const storyBody = story ? [story.summary, story.timeline.map(t => `${t.d}　${t.t}`).join('\n'), story.latest ? '最新进展：' + story.latest : ''].filter(Boolean).join('\n\n') : '';
  const draft = drafts[format] ?? (format === 'original' ? { title: a.title, body: a.paras.join('\n\n') } : format === 'story' && story ? { title: story.headline, body: storyBody } : undefined);
  const startStory = () => setStoryRun(run => run || 1);
  const retryStory = () => setStoryRun(run => run + 1);
  function updateDraft(change: Partial<ShareDraft>) {
    if (draft) setDrafts(prev => ({ ...prev, [format]: { ...draft, ...change } }));
  }
  async function generateCopy() {
    if (generating) return;
    setGenerating(true);
    setCopyError(undefined);
    try {
      const result = await api.shareCopy(a.id, 'full', !!copyError);
      setDrafts(prev => ({ ...prev, full: {
        title: result.title,
        body: [result.body, result.signoff].filter(Boolean).join('\n\n'),
      } }));
    } catch (e) {
      setCopyError(e instanceof Error ? e : new Error('文案生成失败，请重试。'));
    } finally {
      setGenerating(false);
    }
  }
  async function copy(value: string, label: string) {
    toast(await copyText(value) ? `${label}已复制` : '复制不了，请手动选中复制');
  }
  function download() {
    picked.forEach((im, i) => {
      if (!im.src || !LIVE) return;
      const link = document.createElement('a');
      link.href = im.src;
      link.download = `配图-${i + 1}.jpg`;
      document.body.appendChild(link);
      link.click();
      link.remove();
    });
    toast(`开始下载 ${picked.length} 张图`);
  }
  return (
    <div className="pad col" style={{ gap: 16 }}>
      <Seg value={tab} onChange={setTab} options={[{ v: 'copy', label: '分享文案' }, { v: 'images', label: <>{research ? tr("一键找图") : tr("原文配图")} <span className="num">{images.length}</span></> }, ...(research ? [{ v: 'story' as const, label: '事件详情' }] : [])]} />
      {tab === 'story' && (!storyRun ? <button type="button" className="btn" onClick={startStory}>{tr("生成来龙去脉")}</button>
        : error ? <ErrorBox error={error} retry={retryStory} /> : (loading || !story) && <>
        <span className="small muted">{tr("正在查之前的报道、整理来龙去脉… 可以先找图或复制原文。")}</span><Loading rows={5} />
      </>)}
      {tab === 'story' && story && <>
        <div className="col" style={{ gap: 6 }}><b style={{ fontSize: 17, lineHeight: '25px' }}>{storyReading(story.headline)}</b><span className="muted" style={{ fontSize: 13, lineHeight: '21px' }}>{storyReading(story.summary)}</span></div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0,1fr))', gap: 8 }}>
          {story.stats.map(x => <div key={x.l} style={{ padding: '10px 12px', borderRadius: 10, background: 'var(--p-sel)' }}><div className="num b" style={{ fontSize: 20, color: 'var(--p-deep)' }}>{storyReading(x.v)}</div><div className="small muted">{storyReading(x.l)}</div></div>)}
        </div>
        <div className="col" style={{ gap: 4 }}>
          <div className="row"><span className="h2" style={{ fontSize: 14 }}>{tr("时间线")}</span><button className="btn ghost sm" style={{ marginLeft: 'auto' }} onClick={async () => toast((await copyText(story.timeline.map(t => `${t.d}　${t.t}`).join('\n'))) ? '时间线已复制' : '复制不了，请手动选中复制')}><Icon name="copy" size={14} />{tr("复制")}</button></div>
          {story.timeline.map((t, i) => (
            <div key={i} className="row" style={{ alignItems: 'flex-start', gap: 12 }}>
              <span className="col" style={{ alignItems: 'center', gap: 0, alignSelf: 'stretch' }}><span className="dot" style={{ width: 10, height: 10, marginTop: 6, background: i === story.timeline.length - 1 ? 'var(--m)' : 'var(--input)' }} />{i < story.timeline.length - 1 && <span style={{ flex: 1, width: 2, background: 'var(--line2)' }} />}</span>
              <span className="col" style={{ gap: 0, paddingBottom: 10 }}><span className="small num b" style={{ color: 'var(--m-deep)' }}>{t.d}</span><span style={{ fontSize: 13, lineHeight: '20px' }}>{storyReading(t.t)}</span></span>
            </div>
          ))}
        </div>
        <div className="col" style={{ gap: 4 }}><span className="small b">{tr("最新进展")}</span><span style={{ fontSize: 13 }}>{storyReading(story.latest)}</span></div>
        <div className="col" style={{ gap: 4 }}><span className="small muted">{tr("根据之前的报道")}</span>{story.refs.map((r, i) => <a key={i} className="small" href={r.url} target="_blank" rel="noreferrer noopener">{r.date} {storyReading(r.title)} ↗</a>)}</div>
        <div className="row" style={{ gap: 8 }}>
          <button className="btn ghost grow" onClick={() => copy([story.headline, storyBody].join('\n\n'), '来龙去脉')}><Icon name="copy" size={16} />{tr("复制来龙去脉")}</button>
          <button className="btn grow" onClick={() => { setFormat('story'); setTab('copy'); }}><Icon name="share" size={16} />{tr("编辑或下载文案")}</button>
        </div>
      </>}
      <div hidden={tab !== 'images'}>
        <ImagePicker research={research} images={images} articleId={a.id} onFound={setAdditional} onPick={im => setOverrides(prev => ({ ...prev, [im.id]: !im.picked }))} download={download} />
      </div>
      <div className="col" hidden={tab !== 'copy'} style={{ gap: 16, display: tab === 'copy' ? undefined : 'none' }}>
        {research && <div className="col" style={{ gap: 8 }}>
          <div className="row wrap" role="group" aria-label={tr("文案类型")} style={{ gap: 6 }}>
            <button type="button" aria-pressed={format === 'full'} className={`btn sm ${format === 'full' ? '' : 'ghost'}`}
              onClick={() => setFormat('full')}>{tr("完整新闻稿")}</button>
            <button type="button" aria-pressed={format === 'original'} className={`btn sm ${format === 'original' ? '' : 'ghost'}`}
              onClick={() => setFormat('original')}>{tr("查看原文")}</button>
          </div>
        </div>}
        {format === 'full' && <span className="small muted">{tr("先整理最新进展和来龙去脉，再从这份稿子生成其他版本。")}</span>}
        {format === 'full' && !draft && (copyError
          ? <ErrorBox error={copyError} retry={() => void generateCopy()} />
          : <button type="button" className="btn" disabled={generating} onClick={() => void generateCopy()}>
            {generating ? tr("正在生成完整新闻稿…") : tr("生成完整新闻稿")}
          </button>)}
        {format === 'story' && !draft && (error
          ? <ErrorBox error={error} retry={retryStory} />
          : <span className="small muted" role="status">{tr("正在整理来龙去脉… 现在也可以切换文案或下载配图。")}</span>)}
        {draft && <>
          <label className="col" style={{ gap: 6 }}><span className="small b">{tr("新闻标题")}</span>
            <input className="in" value={draft.title} onChange={e => updateDraft({ title: e.target.value })} />
          </label>
          <label className="col" style={{ gap: 6 }}><span className="small b">{tr("新闻正文")}</span>
            <textarea className="in" rows={10} value={draft.body} onChange={e => updateDraft({ body: e.target.value })} style={{ fontSize: 13, lineHeight: '21px' }} />
          </label>
          <div className="row wrap" style={{ gap: 8 }}>
            <button className="btn soft grow" disabled={!draft.title.trim()} onClick={() => copy(draft.title, '标题')}><Icon name="copy" size={16} />{tr("复制标题")}</button>
            <button className="btn soft grow" disabled={!draft.body.trim()} onClick={() => copy(draft.body, '正文')}><Icon name="copy" size={16} />{tr("复制正文")}</button>
            <button className="btn soft grow" disabled={!exportDraft(draft)} onClick={() => copy(exportDraft(draft), '全文')}><Icon name="copy" size={16} />{tr("复制全文")}</button>
            <button className="btn grow" disabled={!exportDraft(draft)} onClick={() => saveDraft(draft, format === 'full' ? '完整新闻稿' : COPY_LABEL[format])}><Icon name="dl" size={16} />{tr("下载文案")}</button>
          </div>
        </>}
        {draft && <TuwenCover title={draft.title} picture={picked[0]?.id} />}
        {drafts.full && <div hidden={format !== 'full'}><DraftVariants articleId={a.id} master={drafts.full} picture={picked[0]?.id} /></div>}
        <div className="row wrap" style={{ gap: 8 }}>
          <span className="small muted grow">{tr("分享用的配图 · 已选") + " "}{picked.length}{tr("张")}</span>
          <button className="btn soft" disabled={!picked.length} onClick={download}><Icon name="dl" size={16} />{tr("下载配图")}</button>
        </div>
        <div className="row wrap" style={{ gap: 8 }}>{picked.map((im, i) => <Thumb key={im.id} w={84} h={84} i={i} src={im.src} />)}</div>
      </div>
    </div>
  );
}

function TuwenCover({ title, picture }: { title: string; picture?: string }) {
  const { me } = useSession();
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ key: string; src: string }>();
  const [error, setError] = useState<Error>();
  const key = JSON.stringify([title, picture]);
  const current = result?.key === key ? result.src : undefined;
  if (!LIVE || me?.workspace.id !== 'th') return null;
  async function render() {
    setBusy(true); setError(undefined);
    try { setResult({ key, src: await loadTuwenCover(title, picture) }); }
    catch (e) { setError(e instanceof Error ? e : new Error('图文封面未能生成，请重试。')); }
    finally { setBusy(false); }
  }
  return <div className="col" style={{ gap: 8 }}>
    <button type="button" className="btn soft" disabled={busy || !title.trim()} onClick={() => void render()}>
      {busy ? tr("正在生成封面…") : tr("生成图文封面")}
    </button>
    {error && <ErrorBox error={error} />}
    {current && <div className="row wrap" style={{ gap: 12 }}>
      <img src={current} alt={tr("图文封面预览")} style={{ width: 108, borderRadius: 8 }} />
      <a className="btn soft" href={current} download="图文封面.jpg"><Icon name="dl" size={16} />{tr("下载图文封面")}</a>
    </div>}
  </div>;
}

function DraftVariants({ articleId, master, picture }: { articleId: string; master: ShareDraft; picture?: string }) {
  const toast = useToast();
  const [format, setFormat] = useState<DraftFormat>('full');
  const [style, setStyle] = useState<NewsroomStyle>('standard');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const [result, setResult] = useState<{ draft: ShareDraft; label: string; input: string }>();
  const input = JSON.stringify([master.title, master.body, format, style]);
  const output = result?.input === input ? result : undefined;
  async function generate() {
    if (busy || !master.title.trim() || !master.body.trim()) return;
    setBusy(true);
    setError(undefined);
    try {
      const copy = await api.adaptDraft(articleId, { title: master.title, body: master.body, format, style });
      const draft = {
        title: copy.title,
        body: [copy.body, copy.signoff].filter(Boolean).join('\n\n'),
        topics: format === 'platform' ? copy.tags.map(tag => '#' + tag).join(' ') : undefined,
      };
      setResult({ draft, label: COPY_LABEL[format], input });
    } catch (e) {
      setError(e instanceof Error ? e : new Error('生成失败，请重试。'));
    } finally {
      setBusy(false);
    }
  }
  return <section className="col" aria-label={tr("从完整新闻稿生成其他版本")} style={{ gap: 10 }}>
    <b>{tr("从这份新闻稿生成其他版本")}</b>
    <div className="col" style={{ gap: 6 }}>
      <span className="small b">{tr("输出格式")}</span>
      <div className="row wrap" role="group" aria-label={tr("输出格式")} style={{ gap: 6 }}>
        {ADAPT_FORMATS.map(({ value, label }) => <button key={value} type="button" disabled={busy}
          aria-pressed={format === value} className={`btn sm ${format === value ? 'soft' : 'ghost'}`}
          onClick={() => { setFormat(value); setError(undefined); }}>{label}</button>)}
      </div>
    </div>
    <div className="col" style={{ gap: 6 }}>
      <span className="small b">{tr("报道写法")}</span>
      <div className="row wrap" role="group" aria-label={tr("报道写法")} style={{ gap: 6 }}>
        {NEWSROOM_STYLES.map(({ value, label }) => <button key={value} type="button" disabled={busy}
          aria-pressed={style === value} className={`btn sm ${style === value ? 'soft' : 'ghost'}`}
          onClick={() => { setStyle(value); setError(undefined); }}>{label}</button>)}
      </div>
    </div>
    {error && <ErrorBox error={error} />}
    <button type="button" className="btn soft" disabled={busy || !master.title.trim() || !master.body.trim()} onClick={() => void generate()}>
      {busy ? tr("正在生成所选版本…") : format === 'story' ? tr("提取来龙去脉") : tr("生成所选版本")}
    </button>
    {output && <>
      <label className="col">{tr("改写标题")}<input className="in" value={output.draft.title} onChange={e => setResult({ ...output, draft: { ...output.draft, title: e.target.value } })} />
      </label>
      <label className="col">{tr("改写正文")}<textarea className="in" rows={8} value={output.draft.body} onChange={e => setResult({ ...output, draft: { ...output.draft, body: e.target.value } })} />
      </label>
      {output.draft.topics && <span className="small muted">{output.draft.topics}</span>}
      <TuwenCover title={output.draft.title} picture={picture} />
      <div className="row wrap">
        <button type="button" className="btn soft grow" disabled={!exportDraft(output.draft)} onClick={async () => toast(await copyText(exportDraft(output.draft)) ? '版本已复制' : '复制不了，请手动选中复制')}>{tr("复制此版本")}</button>
        <button type="button" className="btn grow" disabled={!exportDraft(output.draft)} onClick={() => saveDraft(output.draft, output.label)}>{tr("下载此版本")}</button>
      </div>
    </>}
  </section>;
}

function ImagePicker({ research, images, articleId, onFound, onPick, download }: {
  research: boolean;
  images: Story['images']; articleId: string; onFound: (images: Story['images']) => void;
  onPick: (image: Story['images'][number]) => void; download: () => void;
}) {
  const toast = useToast();
  const count = images.filter(im => im.picked).length;
  const [finding, setFinding] = useState(false);
  const [found, setFound] = useState('');
  async function find() {
    setFinding(true);
    try {
      const r = await api.findImages(articleId);
      onFound(r.images);
      setFound(r.note);
    } catch (e: any) { toast(e.message); } finally { setFinding(false); }
  }
  return (
    <div className="col" style={{ gap: 10 }}>
      {research && !found && <button className="btn soft" disabled={finding} onClick={find}><Icon name="image" size={16} />{finding ? tr("正在找图…") : tr("搜索更多配图")}</button>}
      <span className="small muted">{found || tr("下面是文章里的原图；点图片选中或取消")}</span>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0,1fr))', gap: 8 }}>
        {images.map((im, i) => {
          const on = im.picked;
          return (
            <button key={im.id} type="button" aria-pressed={on} onClick={() => onPick(im)}
              className="col" style={{ gap: 4, border: 0, background: 'none', padding: 0, textAlign: 'left' }}>
              <Thumb w="100%" h={78} i={i} src={im.src} style={{ outline: on ? '3px solid var(--p)' : 'none', outlineOffset: -3 }}
                label={on ? <span style={{ position: 'absolute', right: 6, top: 6, width: 20, height: 20, borderRadius: 6, background: 'var(--p)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}><Icon name="check" size={12} color="#fff" sw={3} /></span> : undefined} />
              <span className="small muted">{im.from}</span>
            </button>
          );
        })}
      </div>
      <button className="btn soft" disabled={!count} onClick={download}><Icon name="dl" size={16} />{tr("下载选中的") + " "}{count}{tr("张")}</button>
    </div>
  );
}
