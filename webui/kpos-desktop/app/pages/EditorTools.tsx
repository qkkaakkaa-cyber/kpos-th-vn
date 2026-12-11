import type { MixedMaterial, MixedMaterials } from '../types';
import { tr, isThaiInterface } from "../locale";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { go, Link, useRoute } from "../../shared/router";
import { copyText, useAsync, useToast } from "../../shared/ui";
import { BASE, http, options as loadOptions, urlToId, type Options } from "../live";
import { can } from "../api";
import { ProdOptions, usePrefs } from "../components";
import { useSession } from "../session";
import { THAI_NARRATION_RATE, vietnamNarrationRate, type UploadLayout } from "../types";

import { brainDate, type BrainSource, type BrainEvent, type Discovery } from './Brain';
import './Editorial.css';
import { TikTokMonitor } from './TikTokMonitor';
import { OneClickConfirm, type OneClickDraft } from './OneClickConfirm';

import { useToolJob, type ToolJob } from '../useToolJob';

const { get, post } = http;
const Step = ({ n, children }: { n: number; children: ReactNode }) => <h2 className="editorial-step"><span>{n}</span>{children}</h2>;
const Intro = ({ children }: { children: ReactNode }) => <div className="editorial-wait">{children}</div>;

function Styles({ options, chosen, set }: { options: Options; chosen: string[]; set: (values: string[]) => void }) {
  return <div className="row wrap">{(options.script_styles ?? []).map(item => <button className={`btn sm editorial-style ${chosen.includes(item.id) ? 'primary' : 'soft'}`} key={item.id} type="button" title={item.description}
    aria-pressed={chosen.includes(item.id)} onClick={() => set(chosen.includes(item.id) ? chosen.filter(id => id !== item.id) : chosen.length < 3 ? [...chosen, item.id] : chosen)}>{chosen.includes(item.id) && '✓ '}{typeof item.label === "string" ? tr(item.label) : item.label}</button>)}</div>;
}

function sendToVideo(title: string, text: string, rewrite = false) {
  sessionStorage.setItem('kpos.editor.videoDraft', JSON.stringify({ title, text, rewrite }));
  go('/upload?fromTool=1');
}

async function download(path: string, name: string) {
  const response = await fetch(BASE + path, { headers: { Authorization: "Bearer " + http.getToken() } });
  if (!response.ok) throw new Error("文件暂时无法保存，请重新下载。");
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url; link.download = name; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

function Choices<T extends string | number>({ value, options, onChange, tabs = false }: {
  value: T; options: { value: T; label: ReactNode }[]; onChange: (next: T) => void; tabs?: boolean;
}) {
  return <div className={tabs ? "tabs" : "seg"} role={tabs ? "tablist" : "group"}>
    {options.map(item => <button type="button" key={item.value} className={item.value === value ? "on" : ""}
      role={tabs ? "tab" : undefined} aria-selected={tabs ? item.value === value : undefined}
      aria-pressed={tabs ? undefined : item.value === value} onClick={() => onChange(item.value)}>{typeof item.label === "string" ? tr(item.label) : item.label}</button>)}
  </div>;
}

function copy(text: string, message: string, notify: (text: string) => void) {
  void copyText(text).then(ok => notify(ok ? message : "未能复制，请选中文字手动复制。"));
}

type Tool = "download" | "find" | "script" | "restyle" | "oneclick" | "monitor";
interface Issue { value: string; reason: string }
interface Downloaded {
  platform: string; title: string; description: string; author: string; source_url: string;
  published: string; duration: number | null; photo_count: number | null; file_type: string; bytes: number;
}
interface ScriptVariant { style?: string; title: string; script: string; chars: number; seconds: number; check: Issue[] }
interface Scripted extends ScriptVariant { source: string; source_url: string; requested_seconds?: number; scripts?: ScriptVariant[] }
interface DraftSource { id: number; title: string; outlet: string; url: string; facebook?: boolean; cited?: boolean }
interface Draft { chain: { key: string; label: string; value: string; state: string; sources: number; note: string }[]; title: string; text: string; signoff: string; chars?: number; sources?: DraftSource[]; unread?: DraftSource[]; timeline?: { date: string; event: string; source_ids: number[] }[]; queries?: string[]; search_empty?: boolean; check: Issue[] }
interface Restyled { variants: { style: string; title: string; text: string; check: Issue[]; platform?: string; publication_chars?: number }[] }
const publicationPlatforms = [{ value: '', label: '通用改写' }, { value: 'xiaohongshu', label: '小红书' }, { value: 'channels', label: '视频号' }, { value: 'douyin', label: '抖音完整版' }];
let lastResearch: { token: string; query: string; draft: Draft } | undefined;
let activeResearch: { token: string; query: string; job: ToolJob<Draft> } | undefined;

function Issues({ items }: { items: Issue[] }) {
  if (!items.length) return null;
  return <div className="note">{tr("发出前请核对：")}{items.map((item) => `${item.value}（${item.reason}）`).join("；")}</div>;
}

function Working({ text }: { text: string }) {
  return <p role="status" className="row muted">{text}</p>;
}

const oneClickStages: Record<string, string> = { download: '下载视频', recognise: '识别原声', script: '正在写口播', save: '保存素材' };

function OneClickTool({ options }: { options: Options }) {
  const { refreshQueue } = useSession();
  const [input, setInput] = useState('');
  const [profile, setProfile] = useState<string>();
  const profiles = options.one_click_narration_styles ?? [];
  const selectedProfile = profile ?? profiles[0]?.id;
  const [prefs] = usePrefs();
  const { job, result, busy, error, start } = useToolJob<OneClickDraft>('oneclick');
  return <div className="editorial-tool-view"><section className="card pad col">
    <form className="col" onSubmit={event => { event.preventDefault(); if (!busy && input.trim()) void start('/tools/oneclick', { text: input.trim(), style: selectedProfile }); }}>
      <label className="lab">{tr('视频链接')}<input className="in" value={input} disabled={busy} maxLength={4096}
        onChange={event => setInput(event.currentTarget.value)} placeholder={tr('粘贴 Instagram Reels 等公开视频链接或分享文字')} /></label>
      {!!profiles.length && <label className="lab">{tr('口播写法')}<select className="in" value={selectedProfile}
        disabled={busy} onChange={event => setProfile(event.currentTarget.value)}>
        {profiles.map(choice => <option key={choice.id} value={choice.id}>{tr(choice.label)}</option>)}
      </select></label>}
      <button className="btn" type="submit" disabled={busy || !input.trim()}>{tr('开始识别')}</button>
    </form>
    {busy && <Working text={tr(oneClickStages[job?.stage ?? ''] ?? '正在排队…')} />}
    {error && <p role="alert">{error}</p>}
    {result && <OneClickConfirm key={job?.job_id} result={result} defaults={prefs} options={options} onSubmitted={id => {
      refreshQueue(); go('/progress/' + encodeURIComponent(id));
    }} />}
  </section></div>;
}


function DownloadTool({ notify, options, initialLink }: { notify: (text: string) => void; options: Options; initialLink: string }) {
  const [text, setText] = useState(initialLink);
  const [draftSource, setDraftSource] = useState("");
  const [preview, setPreview] = useState('');
  const [previewing, setPreviewing] = useState(false);
  const [kind, setKind] = useState<'quick' | 'deep'>('quick');
  const [seconds, setSeconds] = useState(60);
  const [style, setStyle] = useState(options.default_script_style || '');
  const { job, busy, error, result, start } = useToolJob<Downloaded>("download");
  const script = useToolJob<Scripted>('script');
  const [saving, setSaving] = useState(false);
  const [draft, setDraft] = useState('');
  const source = result ? `视频来源：${result.platform}${result.author ? ` @${result.author}` : ""}` : "";
  const all = result ? [result.title, result.description, source, result.source_url].filter(Boolean).join("\n\n") : "";
  const path = job && `/tools/download/${job.job_id}/file`;
  useEffect(() => { if (script.result) setDraft(script.result.script); }, [script.result]);
  useEffect(() => () => { if (preview) URL.revokeObjectURL(preview); }, [preview]);
  const save = async () => {
    if (!path || !job || !result) return;
    setSaving(true);
    try { await download(path, `素材-${job.job_id.slice(0, 8)}.${result.file_type}`); }
    catch (reason) { notify(reason instanceof Error ? reason.message : "文件已过期，请重新下载。"); }
    finally { setSaving(false); }
  };
  const show = async () => {
    if (!path || previewing) return;
    setPreviewing(true);
    try {
      const response = await fetch(BASE + path, { headers: { Authorization: 'Bearer ' + http.getToken() } });
      if (!response.ok) throw new Error();
      setPreview(URL.createObjectURL(await response.blob()));
    } catch { notify('无法预览，请重试或下载到本机。'); }
    finally { setPreviewing(false); }
  };
  const write = () => script.start('/tools/script', { text: draftSource.trim(), seconds, style });
  return <div className="editorial-split three">
    <section className="editorial-pane col">
      <Step n={1}>{tr("下载")}</Step>
      <form className="col" onSubmit={event => { event.preventDefault(); setPreview(''); start("/tools/download", { text }); }}>
        <textarea className="textarea editorial-short" aria-label={tr("链接或分享文字")} value={text} onChange={event => setText(event.target.value)} placeholder={tr("粘贴视频链接或分享文字")} />
        <button className="btn primary editorial-submit" disabled={busy || previewing || text.trim().length < 12}>{tr("开始下载")}</button>
      </form>
      {busy && <Working text="正在获取素材…" />}
      {error && <p className="note" role="alert">{error}</p>}
      {result && <>
        {result.file_type !== 'zip' && (preview ? <video className="editorial-media" src={preview} controls playsInline /> : <button className="btn soft" type="button" disabled={previewing} onClick={show}>{previewing ? tr("正在加载视频…") : tr("播放预览")}</button>)}
        <small className="muted">{result.platform} · {result.file_type.toUpperCase()} · {(result.bytes / 1048576).toFixed(1)} MB{result.duration ? ` · ${Math.round(result.duration)} 秒` : ''}</small>
        <button className="btn soft" type="button" disabled={saving} onClick={save}>{saving ? tr("正在保存…") : tr("下载到本机")}</button>
      </>}
      <small className="muted">{tr("只下载公开内容，保留来源。")}</small>
    </section>
    <section className="editorial-pane editorial-output col">
      <Step n={2}>{tr("原帖文案")}</Step>
      {result ? <div className="card col editorial-result"><strong>{result.title}</strong><small className="muted">{source}</small><p className="editorial-text">{result.description || tr("原帖没有文字描述。")}</p><button className="btn soft" onClick={() => copy(all, '原帖文案及来源已复制', notify)}>{tr("复制原帖和来源")}</button></div> : <Intro>{tr("下载后在这里查看原帖标题、文案和来源。")}</Intro>}
      <Step n={3}>{tr("输入文案")}</Step>
      <textarea className="textarea editorial-mid" aria-label={tr("制作素材文案")} placeholder={tr("粘贴原始材料、要点或写好的稿子")} value={draftSource} onChange={e => setDraftSource(e.target.value)} />
      {result && <div className="editorial-actions"><button className="btn soft" onClick={() => setDraftSource([result.title, result.description].filter(Boolean).join('\n\n'))}>{tr("带入原帖文案")}</button><Link className="btn soft" to={'/tools?tool=find&q=' + encodeURIComponent(result.title)}>{tr("找相关报道")}</Link></div>}
      <label className="label">{tr("写作风格")}<select className="field" value={style} onChange={e => setStyle(e.target.value)}>{(options.script_styles ?? []).map(item => <option key={item.id} value={item.id}>{tr(item.label)}</option>)}</select></label>
      <label className="label">{tr("口播时长")}<select className="field" value={seconds} onChange={e => setSeconds(+e.target.value)}>{[30, 60, 90].map(n => <option key={n} value={n}>{n}{tr("秒")}</option>)}</select></label>
      <button className="btn primary editorial-submit" disabled={script.busy || draftSource.trim().length < 10} onClick={write}>{tr("写文案")}</button>
    </section>
    <section className="editorial-pane col"><Step n={4}>{tr("确认文案")}</Step>
      {script.busy && <Working text="正在写文案…" />}
      {script.error && <p className="note" role="alert">{script.error}</p>}
      {script.result ? <><h3>{script.result.title}</h3><textarea className="textarea editorial-long" aria-label={tr("确认口播文案")} value={draft} onChange={e => setDraft(e.target.value)} /><Issues items={script.result.check ?? []} />
        <div className="editorial-actions"><button className="btn soft" onClick={write} disabled={script.busy}>{tr("重写一版")}</button><button className="btn soft" onClick={() => copy(draft, '文案已复制', notify)}>{tr("复制")}</button></div>
      </> : <Intro>{tr("写好的口播会显示在这里。确认文案后再做视频。")}</Intro>}
      {result && result.file_type !== 'zip' && <div className="editorial-actions">
        <button className={`btn ${kind === 'quick' ? 'primary' : 'soft'}`} onClick={() => setKind('quick')}>{tr("制作快讯")}</button>
        <button className={`btn ${kind === 'deep' ? 'primary' : 'soft'}`} onClick={() => setKind('deep')}>{tr("制作深度")}</button>
      </div>}
      {result && result.file_type !== 'zip' && <Link className="btn soft" to={`/work/${urlToId(result.source_url)}?mode=video&kind=${kind}`}>{tr("用原帖进入制作设置")}</Link>}
      {!!draft && <button className="btn primary" onClick={() => sendToVideo(script.result?.title || result?.title || '', draft)}>{tr("用这版文案和本机素材做视频")}</button>}
    </section>
  </div>;
}

function ScriptTool({ notify, options }: { notify: (text: string) => void; options: Options }) {
  const [mode, setMode] = useState<"url" | "text">("text");
  const [url, setUrl] = useState("");
  const [text, setText] = useState("");
  const [preset, setPreset] = useState<number | 'custom'>(60);
  const [custom, setCustom] = useState('60');
  const seconds = preset === 'custom' ? Number(custom) : preset;
  const [chosen, setChosen] = useState<string[]>(() => [options.default_script_style || options.script_styles?.[0]?.id || 'standard']);
  const { busy, error, result, start } = useToolJob<Scripted>("script");
  const ready = (mode === "url" ? /^https?:\/\//i.test(url.trim()) : text.trim().length >= 10) && chosen.length > 0 && Number.isInteger(seconds) && seconds >= 15 && seconds <= 180;
  const submit = () => start("/tools/script", { ...(mode === "url" ? { url: url.trim() } : { text: text.trim() }), seconds, styles: chosen });
  const scripts = result?.scripts?.length ? result.scripts : result ? [result] : [];
  return <div className="editorial-split">
    <form className="editorial-pane col" onSubmit={event => { event.preventDefault(); if (ready) submit(); }}>
      <Choices value={mode} onChange={setMode} options={[{ value: "text", label: "粘贴文章" }, { value: "url", label: "文章链接" }]} />
      {mode === "url" ? <label className="label">{tr("文章链接")}<input className="field" value={url} onChange={event => setUrl(event.target.value)} placeholder={tr("粘贴新闻链接")} /></label>
        : <label className="label">{tr("文章")}<textarea className="textarea editorial-long" value={text} onChange={event => setText(event.target.value)} placeholder={tr("粘贴泰语或中文的完整文章")} maxLength={8000} /></label>}
      <label className="label">{tr("口播时长 · 15 到 180 秒")}</label>
      <div className="row wrap">
        <Choices value={String(preset)} onChange={v => setPreset(v === 'custom' ? v : Number(v))} options={[{ value:'30', label:'30 秒' }, { value:'60', label:'60 秒' }, { value:'90', label:'90 秒' }, { value:'custom', label:'自己填' }]} />
        {preset === 'custom' && <input className="field editorial-num" aria-label={tr("口播秒数")} type="number" min={15} max={180} value={custom} onChange={e => setCustom(e.target.value)} />}
      </div>
      <small className="muted">{tr("按风格分别写完整口播，最多选 3 种")}</small><Styles options={options} chosen={chosen} set={setChosen} />
      <button className="btn primary editorial-submit" type="submit" disabled={busy || !ready}>{tr("提取口播")}</button>
    </form>
    <section className="editorial-pane editorial-output col"><h2>{tr("口播")}{scripts.length ? ` · ${scripts.length} 篇` : ''}</h2>
      {busy && <Working text="正在读文章并按所选风格写口播…" />}
      {error && <p className="note" role="alert">{error}</p>}
      {!busy && !scripts.length && <Intro>{tr("提交后在这里对比完整口播，每篇都按目标时长写。")}</Intro>}
      <div className="editorial-results">{scripts.map((item, i) => <article className="card col editorial-result" key={item.style || i}>
        <div className="row wrap"><span className="chip c-g">{options.script_styles?.find(s => s.id === item.style)?.label || tr("口播")}</span><span className="small muted">{tr("约") + " "}{item.seconds}{tr("秒 ·") + " "}{item.chars}{tr("字")}</span></div>
        <h3>{item.title}</h3><p className="editorial-text">{item.script}</p><Issues items={item.check ?? []} />
        <div className="editorial-actions"><button className="btn soft" onClick={() => copy([item.title, item.script].join('\n\n'), '口播已复制', notify)}>{tr("复制")}</button><button className="btn soft" onClick={() => sendToVideo(item.title,item.script)}>{tr("用它做视频")}</button></div>
      </article>)}</div>
      {!!scripts.length && !busy && <div><button className="btn ghost" onClick={submit} disabled={!ready}>{tr("重写一版")}</button></div>}
    </section>
  </div>;
}

function RestyleTool({ notify, options }: { notify: (text: string) => void; options: Options }) {
  const [text, setText] = useState("");
  const [form, setForm] = useState<"script" | "article" | "headline">("article");
  const [chosen, setChosen] = useState<string[]>(() => [options.default_script_style || options.script_styles?.[0]?.id || 'standard']);
  const [instruction, setInstruction] = useState('');
  const [target, setTarget] = useState('');
  const [platform, setPlatform] = useState('');
  const { busy, error, result, start } = useToolJob<Restyled>("restyle");
  const good = text.trim().length >= 12 && chosen.length > 0 && (!target || Number.isInteger(+target) && +target >= 50 && +target <= 950);
  const submit = () => start("/tools/restyle", { text: text.trim(), styles: chosen, form, instruction, ...(target ? { target_chars: +target } : {}), ...(platform ? { platform } : {}) });
  return <div className="editorial-split">
    <form className="editorial-pane col" onSubmit={event => { event.preventDefault(); if (good) submit(); }}>
      <label className="label">{tr("你的文案 ·") + " "}{text.trim().length}{tr("字")}<textarea className="textarea editorial-long" value={text} onChange={event => setText(event.target.value)} placeholder={tr("粘贴一篇完整的文案")} maxLength={8000} /></label>
      <small className="muted">{tr("发布版本")}</small><Choices value={platform} onChange={value => { setPlatform(value); setForm('article'); if (value === 'douyin') setTarget(''); }} options={publicationPlatforms} />
      {platform && <small className="muted">{tr(platform === 'douyin' ? '保留完整内容，结尾自动加报道日期和 #泰国中文社。' : '复制全文不超过 1000 字，含标题、署名和 #泰国中文社。')}</small>}
      {!platform && <><small className="muted">{tr("改成什么")}</small><Choices value={form} onChange={setForm} options={[{ value: "article", label: "图文正文" }, { value: "script", label: "改成口播" }, { value: "headline", label: "换标题" }]} /></>}
      <small className="muted">{tr("选风格 · 最多选 3 种")}</small><Styles options={options} chosen={chosen} set={setChosen} />
      {platform !== 'douyin' && <label className="label">{tr("缩到多少字（可选）")}<input className="field" type="number" min={50} max={950} placeholder={tr("例如 150")} value={target} onChange={e => setTarget(e.target.value)} /></label>}
      <label className="label">{tr("还有什么要求（可选）")}<textarea className="textarea editorial-short" maxLength={300} placeholder={tr("例如：第一句先说抓到人了；不要出现现金金额。")} value={instruction} onChange={e => setInstruction(e.target.value)} /></label>
      <button className="btn primary editorial-submit" type="submit" disabled={busy || !good}>{tr("按我的文案改")}</button>
    </form>
    <section className="editorial-pane editorial-output col"><h2>{tr("改好的文案")}</h2>
      {busy && <Working text="正在按要求改写…" />}{error && <p className="note" role="alert">{error}</p>}
      {!busy && !result && <Intro>{tr("改好的文案在这里显示，能复制全文，也可以继续做视频。")}</Intro>}
      {result?.variants.map(item => <article className="card col editorial-result" key={item.style}>
        <small className="muted">{item.platform && `${publicationPlatforms.find(p => p.value === item.platform)?.label} · `}{options.script_styles?.find(s => s.id === item.style)?.label || item.style} · {item.publication_chars ?? item.text.length}{item.platform && item.platform !== 'douyin' ? '/1000' : ''}{tr("字")}</small><h3>{item.title}</h3><p className="editorial-text">{item.text}</p><Issues items={item.check ?? []} />
        <div className="editorial-actions"><button className="btn primary" onClick={() => copy([item.title,item.text].join('\n\n'), '全文已复制', notify)}>{tr("复制全文")}</button><button className="btn soft" disabled={busy || !good} onClick={submit}>{tr("再改一次")}</button><button className="btn soft" onClick={() => sendToVideo(item.title,item.text)}>{tr("用它做视频")}</button></div>
      </article>)}
    </section>
  </div>;
}

function ResearchResult({ draft, options, notify }: { draft: Draft; options: Options; notify: (text: string) => void }) {
  const sources = draft.sources ?? [];
  const candidates = sources.filter(source => !source.facebook && source.cited !== false);
  const [videoSource, setVideoSource] = useState<number>();
  const article = candidates.find(source => source.id === videoSource) ?? candidates[0];
  function make(kind: 'quick' | 'brief' | 'deep') {
    if (!article) return;
    const id = urlToId(article.url);
    sessionStorage.setItem('kpos.editor.articleDraft', JSON.stringify({ id, title: draft.title, text: draft.text }));
    go(`/work/${id}?mode=video&kind=${kind}&fromResearch=1`);
  }
  return <div className="editorial-pane col">
    <h2>{tr("来龙去脉")}</h2>
    {draft.timeline?.map((point, index) => <div className="editorial-check-row" key={index}>
      <strong>{point.date}</strong><span>{point.event} {point.source_ids.map(id => {
        const source = sources.find(row => row.id === id);
        return source && <a key={id} href={source.url} target="_blank" rel="noreferrer"> [{id}]</a>;
      })}</span>
    </div>)}
    {!draft.timeline?.length && draft.chain.filter(row => row.value).map(row =>
      <div className="editorial-check-row" key={row.key}><strong>{row.label}</strong><span>{row.value}</span></div>)}
    {draft.chain.filter(row => row.state === 'conflict' && row.note).map(row =>
      <p className="note" key={row.key}>{row.label} · {row.note}</p>)}
    <h2>{tr("泰国中文社新闻稿")}</h2>
    <article className="card col editorial-result"><h3>{draft.title}</h3><p className="editorial-text">{draft.text}</p><small>{draft.signoff}</small></article>
    <Issues items={draft.check} />
    {candidates.length > 1 && (can('quick') || can('deep')) && <label className="label">
      {tr("剪辑使用的报道")}
      <select className="field" value={article?.id} onChange={event => setVideoSource(Number(event.target.value))}>
        {candidates.map(source => <option key={source.id} value={source.id}>{source.outlet} · {source.title}</option>)}
      </select>
    </label>}
    <div className="editorial-actions">
      {article && can('quick') && <button className="btn primary" onClick={() => make('quick')}>{tr("生成快讯")}</button>}
      {article && can('deep') && options.brief_video && <button className="btn soft" onClick={() => make('brief')}>{tr("1分钟看懂")}</button>}
      {article && can('deep') && <button className="btn soft" onClick={() => make('deep')}>{tr("深度解析")}</button>}
      {can('upload') && <button className="btn soft" onClick={() => sendToVideo(draft.title, draft.text, true)}>{tr("手工剪辑")}</button>}
      <button className="btn ghost" onClick={() => copy([draft.title, draft.text, draft.signoff].join('\n\n'), '完整新闻稿已复制', notify)}>{tr("复制全文")}</button>
    </div>
    <h2>{tr("报道与素材来源")}</h2>
    {draft.search_empty && <small>{tr("联网搜索未返回新来源，以下按已读取的报道整理。")}</small>}
    {[...sources, ...(draft.unread ?? [])].map(source => <div key={source.id}>
      <a className="editorial-source" href={source.url} target="_blank" rel="noreferrer">
        <span><strong>{source.title}</strong><small>{source.outlet} · {source.cited ? tr("已引用") : sources.includes(source) ? tr("已读取正文") : tr("正文未读取，供人工核对")}</small></span>
      </a>
      {source.facebook && options.download_tools && <Link className="btn ghost sm"
        to={'/tools?' + new URLSearchParams({ tool: 'download', url: source.url })}>{tr("带到下载素材")}</Link>}
    </div>)}
  </div>;
}

function FindTool({ notify, options, initialEvent, initialQuery }: { notify: (text: string) => void; options: Options; initialEvent: string; initialQuery: string }) {
  const { me } = useSession();
  const token = http.getToken();
  const pending = !initialQuery && !initialEvent && activeResearch?.token === token ? activeResearch : undefined;
  const cached = !initialQuery && !initialEvent && lastResearch?.token === token ? lastResearch : undefined;
  const [query, setQuery] = useState(initialQuery || pending?.query || cached?.query || '');
  const [savedDraft, setSavedDraft] = useState(cached);
  const [reports, setReports] = useState<BrainSource[]>([]);
  const [events, setEvents] = useState<BrainEvent[]>([]);
  const [selected, setSelected] = useState<number[]>([]);
  const [sourceError, setSourceError] = useState('');
  const [finding, setFinding] = useState(false);
  const [mixed, setMixed] = useState<{ query: string; result: MixedMaterials }>();
  const [mixing, setMixing] = useState(false);
  const [mixError, setMixError] = useState('');
  const [savingImage, setSavingImage] = useState('');
  const [style, setStyle] = useState(options.default_script_style || options.script_styles?.[0]?.id || 'standard');
  const [reviewFor, setReviewFor] = useState('');
  const review = useToolJob<Draft>('brain-draft');
  const write = useToolJob<Draft>('brain-draft');
  const research = useToolJob<Draft>('brain-draft', pending?.job);
  const [researchFor, setResearchFor] = useState(pending?.query ?? '');
  useEffect(() => {
    if (!researchFor || research.busy || token !== http.getToken()) return;
    if (activeResearch?.token === token && activeResearch.query === researchFor) activeResearch = undefined;
    if (research.result) {
      lastResearch = { token, query: researchFor, draft: research.result };
      setSavedDraft(lastResearch);
    }
  }, [research.busy, research.result, researchFor, token]);
  const request = useRef(0);
  function update(rows: BrainSource[], topics: BrainEvent[], append = false) {
    setReports(old => Array.from(new Map([...(append ? old : []), ...rows].filter(x => x.state !== 'facebook_lead').map(row => [row.id, row])).values()));
    if (!append) { setEvents(topics); setSelected([]); }
  }
  async function readEvent(id: string, append = false, useTitle = false) {
    const serial = ++request.current;
    setFinding(true); setSourceError('');
    try {
      const path = '/brain/events/' + encodeURIComponent(id);
      const [list, detail] = await Promise.all([
        get<{ items: BrainSource[] }>(path + '/sources?limit=30', { timeoutMs: 9000 }),
        useTitle ? get<BrainEvent>(path, { timeoutMs: 9000 }) : Promise.resolve(null)
      ]);
      if (serial !== request.current) return;
      if (detail) setQuery(detail.title);
      update(list.items, [], append);
    } catch (e) { if (serial === request.current) setSourceError((e as Error).message); }
    finally { if (serial === request.current) setFinding(false); }
  }
  useEffect(() => { if (/^\d+$/.test(initialEvent)) void readEvent(initialEvent, false, true); }, [initialEvent]);
  async function find() {
    const serial = ++request.current;
    setFinding(true); setSourceError('');
    try {
      const input = query.trim();
      const data = /^https?:\/\//i.test(input) || input.length <= 16
        ? await get<Discovery>('/brain/search?' + new URLSearchParams({ [/^https?:\/\//i.test(input) ? 'url' : 'q']: input }), { timeoutMs: 9000 })
        : await post<Discovery>('/brain/discover', { text: input });
      if (serial === request.current) update(data.reports ?? data.unassigned_sources ?? [], data.events ?? []);
    } catch (e) { if (serial === request.current) setSourceError((e as Error).message); }
    finally { if (serial === request.current) setFinding(false); }
  }
  async function findMixed() {
    const input = query.trim();
    setMixed(undefined); setMixError(''); setMixing(true);
    try {
      const result = await post<MixedMaterials>('/brain/materials', { text: input });
      if (token === http.getToken()) setMixed({ query: input, result });
    } catch (e) { if (token === http.getToken()) setMixError((e as Error).message); }
    finally { setMixing(false); }
  }
  async function saveMixedImage(item: MixedMaterial) {
    setSavingImage(item.id);
    try {
      const result = await post<{ path: string }>('/brain/materials/picture', { id: item.id });
      if (token === http.getToken()) await download(result.path, item.title.replace(/[\\/:*?"<>|]/g, '_').slice(0, 70) + '.jpg');
    } catch (e) { notify((e as Error).message); }
    finally { setSavingImage(''); }
  }
  const selection = JSON.stringify([query.trim(), selected]);
  const validReview = review.result && reviewFor === selection;
  const startReview = () => {
    setReviewFor(selection);
    return review.start('/brain/draft', { text: query.trim(), source_ids: selected, style, stage: 'review' });
  };
  const [writeFor, setWriteFor] = useState('');
  const draft = validReview && review.job?.job_id === writeFor ? write.result : undefined;
  const writeArticle = () => {
    if (!review.job || !validReview) return;
    setWriteFor(review.job.job_id);
    void write.start('/brain/draft', { review_id: review.job.job_id, stage: 'write', style });
  };
  const groups = [{ title: 'Facebook 监控主页', rows: reports.filter(x => x.facebook || x.state?.startsWith('facebook')) },
    { title: '新闻大脑 · 来源报道', rows: reports.filter(x => !x.facebook && !x.state?.startsWith('facebook')) }];
  return <div className="col">
    <section className="editorial-pane col">
      <form className="col" onSubmit={event => {
        event.preventDefault();
        const input = query.trim();
        if (input.length < 2) return;
        setSavedDraft(undefined);
        setResearchFor(input);
        void research.start('/brain/draft', { text: input, research: true }, job => {
          if (token === http.getToken()) activeResearch = { token, query: input, job };
        });
      }}>
        <label className="label">{tr("新闻线索")}
          <textarea className="textarea editorial-long" value={query} disabled={research.busy}
            onChange={event => setQuery(event.target.value)} maxLength={8000}
            placeholder={tr("粘贴关键词、整段线索、泰文搜索词或 Facebook、媒体报道链接")} />
        </label>
        <div className="editorial-actions">
          <button className="btn primary" disabled={research.busy || query.trim().length < 2}>{tr("联网查证并写新闻稿")}</button>
          <button type="button" className="btn soft" disabled={finding || research.busy || query.trim().length < 2 || query.trim().length > 4000}
            onClick={() => void find()}>{tr("只找已收录报道")}</button>
          {me?.workspace.id === 'th' && <button type="button" className="btn soft"
            disabled={mixing || research.busy || query.trim().length < 2 || query.trim().length > 600}
            onClick={() => void findMixed()}>{mixing ? '正在找图片和视频…' : '图片＋视频混合搜索'}</button>}
        </div>
      </form>
      {research.busy && <Working text={research.job?.stage === 'checking' ? "正在读取原文、核对时间线和写稿…" : "正在联网查找同一事件的报道和通报…"} />}
      {research.error && <p className="note" role="alert">{research.error}</p>}
      {mixError && <p className="note" role="alert">{mixError}</p>}
    </section>
    {mixed?.query === query.trim() && <section className="editorial-pane col">
      <h2>候选图片和视频</h2>
      {!mixed.result.configured ? <p className="note">请在总后台启用 Brave 图片搜索。</p> : <>
        {Boolean(mixed.result.unavailable?.length) && <p className="note">部分搜索暂时不可用，可稍后重试。</p>}
        {!mixed.result.items.length && <p className="note">暂未找到素材，可以补充人物、地点或日期再搜。</p>}
        {mixed.result.items.map(item => <div className="editorial-check-row" key={item.id}>
          {item.thumbnail && <img src={item.thumbnail} alt="" loading="lazy" width={86} />}
          <span><strong>{item.title}</strong><small>{item.kind === 'video' ? '视频' : '图片'} · {item.source}</small></span>
          <span className="row wrap">
            <a className="btn ghost sm" href={item.url} target="_blank" rel="noopener noreferrer">查看来源</a>
            {item.kind === 'video' ? <Link className="btn soft sm" to={'/tools?tool=download&url=' + encodeURIComponent(item.url)}>下载视频</Link>
              : <button type="button" className="btn soft sm" disabled={!!savingImage}
                onClick={() => void saveMixedImage(item)}>{savingImage === item.id ? '下载中…' : '保存原图'}</button>}
          </span>
        </div>)}
      </>}
    </section>}
    {savedDraft?.query === query.trim() && <ResearchResult draft={savedDraft.draft} options={options} notify={notify} />}
    {(finding || sourceError || reports.length > 0 || events.length > 0) && <div className="editorial-split three">
    <section className="editorial-pane col"><Step n={1}>{tr("找报道")}</Step>
      {finding && <Working text="正在读取相关报道…" />}{sourceError && <p className="note" role="alert">{sourceError}</p>}
      {!!events.length && <div className="editorial-sources"><h3>{tr("相关新闻事件")}</h3>{events.map(item => <button className="btn ghost" type="button" disabled={finding} key={item.id} onClick={() => void readEvent(String(item.id), true)}>{item.title} · {item.source_count}{tr("条")}</button>)}</div>}
      {groups.filter(g => g.rows.length).map(g => <div className="editorial-sources" key={g.title}><h3>{tr(g.title)}</h3>{g.rows.map(row => <label className="editorial-check-row" key={row.id}><input type="checkbox" checked={selected.includes(row.id)} disabled={!selected.includes(row.id) && selected.length >= 12} onChange={e => setSelected(old => e.target.checked ? [...old, row.id] : old.filter(id => id !== row.id))} /><span><strong>{isThaiInterface() ? row.title || row.title_zh : row.title_zh || row.title}</strong><small>{row.outlet} {brainDate(row.published_at)}</small></span></label>)}</div>)}
      {!finding && !reports.length && !events.length && <Intro>{tr("查到报道后，请勾选 1 到 12 条来源。")}</Intro>}
      <button className="btn primary editorial-submit editorial-confirm-reports" disabled={review.busy || write.busy || !selected.length || query.trim().length < 4} onClick={startReview}>{tr("核对选中的") + " "}{selected.length}{tr("条报道")}</button>
    </section>
    <section className="editorial-pane editorial-output col"><Step n={2}>{tr("核对链条")}</Step>
      {review.busy && <Working text="正在核对时间地点、人物和各方说法…" />}{review.error && <p className="note" role="alert">{review.error}</p>}
      {!validReview && !review.busy && <Intro>{tr("勾选来源后进行核对。信息冲突和出处缺失会在这里标出。")}</Intro>}
      {validReview && <div className="editorial-sources">{review.result?.chain.map(row => <div className="editorial-check-row" key={row.key}><span className={`editorial-check-mark ${row.state !== 'ok' ? 'warn' : ''}`}>{row.state === 'ok' ? '✓' : '!'}</span><span><strong>{tr(row.label)}</strong><small>{row.note || row.value || tr("来源没有提到")}</small></span><small>{row.sources}{tr("条")}</small></div>)}</div>}
    </section>
    <section className="editorial-pane col"><Step n={3}>{tr("新闻稿 · 选风格")}</Step>
      <Styles options={options} chosen={[style]} set={values => { const newest = values[values.length - 1]; if (newest) setStyle(newest); }} />
      <button className="btn primary editorial-submit" disabled={!validReview || write.busy || review.busy} onClick={writeArticle}>{tr("按核对结果写稿")}</button>
      {write.busy && <Working text="正在写新闻稿…" />}{write.error && <p className="note" role="alert">{write.error}</p>}
      {draft ? <><article className="card col editorial-result"><small className="muted">{draft.chars ?? draft.text.length}{tr("字 · 依据") + " "}{draft.sources?.length ?? selected.length}{tr("条来源")}</small><h3>{draft.title}</h3><p className="editorial-text">{draft.text}</p><small>{draft.signoff}</small></article><Issues items={draft.check ?? []} />
        <Step n={4}>{tr("发出去")}</Step><div className="editorial-actions"><button className="btn soft" onClick={() => sendToVideo(draft.title, draft.text)}>{tr("用它做视频")}</button><button className="btn primary" onClick={() => copy([draft.title,draft.text,draft.signoff].join('\n\n'), '完整新闻稿已复制', notify)}>{tr("复制完整版")}</button></div>
      </> : !write.busy && <Intro>{tr("完成核对后，选风格再生成新闻稿。")}</Intro>}
    </section>
  </div>}
  </div>;
}

const labels: Record<Tool, [string, string]> = {
  monitor: ['自动采集', '监测 TikTok 账号，新视频自动下载到 KPOS'],
  download: ['下载素材', '粘贴链接 → 下载 → 查看原帖和文案 → 确认后制作视频'],
  oneclick: ['一键剪辑', '贴入视频链接，核对文案后生成成片'],
  find: ['找素材', '联网查证、整理时间线、按中文社标准写稿'],
  script: ['提取口播', '给一段泰语或中文原文，按目标时长写成完整口播'],
  restyle: ['改写风格', '给一篇完整文案，告诉我们要怎么改'],
};
export function EditorTools() {
  const { me } = useSession();
  const { data: options, error, loading, reload } = useAsync(loadOptions);
  const { query: params } = useRoute();
  const downloadLink = params.get('url') || '';
  const notify = useToast();
  const available: Tool[] = options ? [...(options.download_tools ? ['download' as const] : []), ...(options.editor_tools ? [...(options.download_tools ? ['oneclick' as const] : []), ...(options.news_brain ? ['find' as const] : []), 'script' as const, 'restyle' as const] : [])] : [];
  if (options?.download_tools && me?.workspace.id === 'th') available.push('monitor');
  const wanted = params.get('tool') as Tool | null;
  const tool = wanted && available.includes(wanted) ? wanted : available[0];
  const [title, subtitle] = tool ? labels[tool] : ['工具', ''];
  return <>
    <header className="top editorial-top"><div><h1>{tr(title)}</h1><small>{tr(subtitle)}</small></div><div className="right"><select className="field" aria-label={tr("切换工具")} value={tool || ''} onChange={e => go('/tools?tool=' + e.target.value)} disabled={!tool}><option value="" hidden>{tr("选择工具")}</option>{available.map(id => <option key={id} value={id}>{tr(labels[id][0])}</option>)}</select></div></header>
    {loading && <p className="editorial-status" role="status">{tr("正在读取工具…")}</p>}
    {error && <p className="editorial-status" role="alert">{error.message} <button className="btn soft" onClick={reload}>{tr("重试")}</button></p>}
    {!loading && !error && !tool && <p className="editorial-status">{tr("当前工作区还没有开放工具。")}</p>}
    {tool && options && <>
      {tool === 'monitor' && <TikTokMonitor />}
      {tool === 'download' && available.includes('monitor') && <div className="editorial-tool-view"><Link className="btn soft" to="/tools?tool=monitor">TikTok 自动采集 · 查看新素材</Link></div>}
      {available.includes('download') && <div className="editorial-tool-view" hidden={tool !== 'download'}><DownloadTool key={downloadLink} notify={notify} options={options} initialLink={downloadLink} /></div>}
      {available.includes('script') && <div className="editorial-tool-view" hidden={tool !== 'script'}><ScriptTool notify={notify} options={options} /></div>}
      {available.includes('restyle') && <div className="editorial-tool-view" hidden={tool !== 'restyle'}><RestyleTool notify={notify} options={options} /></div>}
      {available.includes('oneclick') && <div hidden={tool !== 'oneclick'}><OneClickTool options={options} /></div>}
      {tool === 'find' && <FindTool key={params.get('event') || params.get('q') || ''} notify={notify} options={options} initialEvent={params.get('event') || ''} initialQuery={params.get('q') || ''} />}
    </>}
  </>;
}
