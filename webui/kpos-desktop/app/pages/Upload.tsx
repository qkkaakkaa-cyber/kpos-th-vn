import { tr, isThaiInterface } from "../locale";
// 手动上传：用自己拍的图片、视频做新闻视频
import { useRef, useState } from 'react';
import { Icon } from '../../shared/icons';
import { go, useRoute } from '../../shared/router';
import { Seg, useToast } from '../../shared/ui';
import { api } from '../api';
import { ProdOptions, Slider, usePrefs, useProductionOptions } from '../components';
import { WorkspaceSwitch } from '../layout/Shell';
import { useSession } from '../session';
import { ScriptStylePicker, useCreationStyle } from '../ScriptStyle';
import { ProductionSources } from '../ProductionSources';
import { vietnamNarrationRate, type UploadLayout } from '../types';

type F = { id: string; file: File; url: string; video: boolean };
const MAX = 8;
const VIDEO_EXT = /\.(mp4|mov|avi|flv|mkv|webm)$/i;
const IMAGE_EXT = /\.(jpe?g|png|webp)$/i;
const ACCEPT = '.mp4,.mov,.avi,.flv,.mkv,.webm,.jpg,.jpeg,.png,.webp';

export function Upload() {
  const toast = useToast();
  const { query } = useRoute();
  const [editorDraft] = useState<{ text?: string; title?: string; rewrite?: boolean }>(() => {
    if (query.get('fromTool') !== '1') return {};
    try { return JSON.parse(sessionStorage.getItem('kpos.editor.videoDraft') || '{}'); } catch { return {}; }
  });
  const { refreshQueue, me } = useSession();
  const [files, setFiles] = useState<F[]>([]);
  const [drag, setDrag] = useState(false);
  const [selectedMode, setMode] = useState<'rewrite' | 'verbatim'>(!editorDraft.rewrite && editorDraft.text && editorDraft.text.length <= 800 ? 'verbatim' : 'rewrite');
  const { value: scriptStyle, choose: setScriptStyle, loading: styleLoading } = useCreationStyle();
  const [text, setText] = useState(editorDraft.text || '');
  const thaiInput = /[ก-๙]/.test(text) && !/[\u3400-\u9fff]/.test(text);
  const mode = thaiInput ? 'rewrite' : selectedMode;
  const [title, setTitle] = useState(editorDraft.title || '');
  const [date, setDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [signoff, setSignoff] = useState(true);
  const [origVol, setOrigVol] = useState(10);
  const [keepSourceIntro, setKeepSourceIntro] = useState(false);
  const [prefs, setPrefs] = usePrefs();
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const options = useProductionOptions();
  const sourceIntroSeconds = files[0]?.video ? options?.manual_source_intro_seconds : undefined;
  const vietnam = me?.workspace.id === 'vn';
  const thaiManual = me?.workspace.id === 'th';
  const [manualDuration, setManualDuration] = useState(0);
  const [layout, setLayout] = useState<UploadLayout>('newsroom');
  const [voiceRate, setVoiceRate] = useState<number>();
  const layouts = vietnam ? options?.upload_layouts?.filter(option => option.available) ?? [] : [];
  const selectedLayout = layouts.some(option => option.id === layout) ? layout : 'newsroom';
  const generationPrefs = vietnam ? { ...prefs, speed: voiceRate ?? vietnamNarrationRate(selectedLayout) }
    : thaiManual ? { ...prefs, length: manualDuration } : prefs;
  const [titleTag, setTitleTag] = useState(false);
  const limits = options?.upload_limits;
  const videoMB = limits?.video_mb ?? 200;
  const imageMB = limits?.image_mb ?? 15;
  const chooseFiles = () => input.current?.click();
  const [lo, hi] = mode === 'rewrite' ? [40, 6000] : [10, 800];

  function add(list: FileList | null) {
    if (!list || busy) return;
    const supported = Array.from(list).filter(f => VIDEO_EXT.test(f.name) || IMAGE_EXT.test(f.name));
    const ok = supported.filter(f => f.size <= (VIDEO_EXT.test(f.name) ? videoMB : imageMB) * 1024 * 1024);
    if (supported.length < list.length) toast('请选择支持的图片或视频格式。');
    if (ok.length < supported.length) toast(`单个视频最多 ${videoMB} MB，单张图片最多 ${imageMB} MB。`);
    const room = MAX - files.length;
    if (ok.length > room) toast(`最多 ${MAX} 个，多的没加`);
    setFiles(fs => [...fs, ...ok.slice(0, room).map(f => ({ id: Math.random().toString(36).slice(2), file: f, url: URL.createObjectURL(f), video: VIDEO_EXT.test(f.name) }))]);
  }

  async function submit() {
    setBusy(true);
    try {
      const j = await api.uploadJob({ files: files.map(f => ({ name: f.file.name, size: f.file.size, type: f.file.type })), blobs: files.map(f => f.file), mode, layout: selectedLayout === 'fullscreen' ? selectedLayout : undefined, titleTag: options?.quick_title_tag ? titleTag : undefined, scriptStyle: mode === 'rewrite' ? scriptStyle : undefined, text, title, date, signoff, origVol, sourceIntroSeconds: keepSourceIntro ? sourceIntroSeconds : undefined, prefs: generationPrefs });
      refreshQueue(); go('/progress/' + j.id);
    } catch (e: any) { toast(e.message); } finally { setBusy(false); }
  }

  return (
    <>
      <header className="top"><h1>{tr("手工剪辑")}</h1><span className="sub">{tr("用自己拍的图片、视频做新闻视频")}</span><div className="right"><WorkspaceSwitch /></div></header>
      <div className="body">
        <section className="card pad col" style={{ flex: '1 1 0', gap: 14 }}>
          <ProductionSources active="upload" selectFiles={chooseFiles} disabled={busy || files.length >= MAX} />
          <div className="row"><span className="h2">{tr("素材")}</span><span className="small muted">{tr("已选") + " "}{files.length}{tr("个 · 最多") + " "}{MAX}{tr("个，视频和图片都可以")}</span></div>
          <div onDragOver={e => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)} onDrop={e => { e.preventDefault(); setDrag(false); add(e.dataTransfer.files); }}
            style={{ border: '2px dashed ' + (drag ? 'var(--p)' : 'var(--input)'), background: drag ? 'var(--p-sel)' : 'var(--bg)', borderRadius: 14, padding: 28, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 8 }}>
            <Icon name="upload" size={28} color="#6A55A0" />
            <span>{tr("把图片、视频拖到这里")}</span>
            <button type="button" className="btn ghost" disabled={busy || files.length >= MAX} onClick={chooseFiles}>{tr("选择文件")}</button>
            <span className="small muted">{tr("单个视频最多") + " "}{videoMB}{tr("MB，单张图片最多") + " "}{imageMB} MB</span>
            <input ref={input} type="file" multiple accept={ACCEPT} hidden onChange={e => { add(e.target.files); e.target.value = ''; }} />
          </div>
          {files.length > 0 && (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0,1fr))', gap: 10 }}>
              {files.map(f => (
                <div key={f.id} className="col" style={{ gap: 4, position: 'relative' }}>
                  <div style={{ aspectRatio: '16/10', borderRadius: 10, overflow: 'hidden', background: 'var(--line)' }}>
                    {f.video ? <video src={f.url} muted style={{ width: '100%', height: '100%', objectFit: 'cover' }} /> : <img src={f.url} alt="" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />}
                  </div>
                  <span className="small muted ell">{f.video ? tr("视频") : tr("图片")} · {f.file.name}</span>
                  <button aria-label={`移除 ${f.file.name}`} disabled={busy} onClick={() => { URL.revokeObjectURL(f.url); setFiles(files.filter(x => x.id !== f.id)); }} style={{ position: 'absolute', right: 6, top: 6, width: 24, height: 24, borderRadius: 9999, border: 0, background: 'rgba(38,40,51,.7)', color: '#FFFFFF', display: 'flex', alignItems: 'center', justifyContent: 'center' }}><Icon name="x" size={12} sw={3} /></button>
                </div>
              ))}
            </div>
          )}
          <div className="row wrap" style={{ justifyContent: 'space-between' }}><span className="col" style={{ gap: 0 }}><span className="sb" style={{ fontSize: 13 }}>{tr("视频原声音量")}</span><span className="small muted">{tr("现场声音小一点，盖不住配音")}</span></span><Slider v={origVol} max={100} onChange={setOrigVol} /></div>
          {!!options?.manual_source_intro_seconds && files.some(f => f.video) && <div className="col" style={{ gap: 4 }}>
            <label className="row small"><input type="checkbox" checked={keepSourceIntro && !!sourceIntroSeconds}
              disabled={busy || !sourceIntroSeconds}
              onChange={e => setKeepSourceIntro(e.target.checked)} />{tr("片头保留 5 秒原声")}</label>
            <small className="muted">{tr(sourceIntroSeconds ? "适合现场声或采访。口播、字幕和配乐在原声之后接入。"
              : "请把至少 5 秒、带声音的视频放在第一位。")}</small>
          </div>}
        </section>
        <aside className="card pad col" style={{ flex: '0 0 clamp(520px, 40%, 680px)', gap: 14 }}>
          <span className="h2">{tr("制作区")}</span>
          <div className="col" style={{ gap: 8 }}>
            <span className="small sb muted">{tr("文案怎么来")}</span><small className="muted">{tr("成片语言：中文（口播和字幕）")}</small>
            <Seg value={mode} onChange={setMode} options={thaiInput ? [{v: 'rewrite', label: '按模板改写'}] : [{ v: 'rewrite', label: '按模板改写' }, { v: 'verbatim', label: '原样配音' }]} />
            <span className="small muted">{isThaiInterface() ? tr("手工上传说明") : <>按模板改写：贴新闻资料或文稿（40–6000 字），系统按{me?.workspace.name}格式写口播。原样配音：文案一字不改（10–800 字）。</>}</span>
          </div>
          {mode === 'rewrite' && <ScriptStylePicker value={scriptStyle} onChange={setScriptStyle} />}
          <label className="lab">{mode === 'rewrite' ? tr("新闻资料或文稿") : tr("口播文案（一字不改）")}
            <textarea className="in" rows={6} value={text} maxLength={hi} onChange={e => setText(e.target.value)} placeholder={mode === 'rewrite' ? tr("把现场情况、警方通报、采访内容贴在这里……") : tr("这段会原样配音")} style={{ fontSize: 14, lineHeight: '22px' }} />
            <span className="small num" style={{ textAlign: 'right', fontWeight: 500, color: text.length && text.length < lo ? 'var(--r)' : 'var(--grey)' }}>{text.length} / {hi}{tr("字")}{text.length > 0 && text.length < lo ? `，至少 ${lo} 字` : ''}</span>
          </label>
          <div className="row" style={{ gap: 10 }}>
            <label className="lab grow">{tr("标题（可不填）")}<input className="in" value={title} onChange={e => setTitle(e.target.value)} placeholder={tr("不填就自动起")} /></label>
            <label className="lab">{tr("报道日期")}<input className="in" type="date" value={date} onChange={e => setDate(e.target.value)} /></label>
          </div>
          <label className="small row" style={{ gap: 8 }}><input type="checkbox" checked={signoff} onChange={e => setSignoff(e.target.checked)} />{isThaiInterface() ? tr("结尾加报道署名") : <>结尾加“{me?.workspace.name}X月X日报道”</>}</label>
          {options?.quick_title_tag && <label className="row small">
            <input type="checkbox" checked={titleTag} disabled={busy} onChange={e => setTitleTag(e.target.checked)} />
            {tr("封面和画面加「THAIS快讯」标签")}
          </label>}
          {layouts.length > 1 && <div className="col">
            <span className="small sb muted">{tr("成片版式")}</span>
            <Seg value={selectedLayout} onChange={setLayout} options={layouts.map(option => ({ v: option.id, label: option.name }))} />
          </div>}
          <ProdOptions value={generationPrefs} onChange={next => {
            if (vietnam && next.speed !== generationPrefs.speed) setVoiceRate(next.speed);
            if (thaiManual) setManualDuration(next.length);
            setPrefs(thaiManual ? { ...next, length: prefs.length } : next);
          }} lengths={[30, 45, 60, 90]} durationMode="standard" persistRate={!vietnam}
            persistLength={!thaiManual} automaticLength={thaiManual} manualNarration={thaiManual} />
          {thaiInput && <small className="muted">{tr("泰语素材请用「按模板改写」，系统会生成中文口播。")}</small>}
          <button className="btn lg" disabled={busy || (mode === 'rewrite' && styleLoading) || !files.length || text.length < lo} onClick={submit}>{busy ? tr("上传中…") : tr("一键生成视频")}</button>
          <span className="small muted" style={{ textAlign: 'center' }}>{tr("先上传素材，再写口播、配音、剪辑")}</span>
        </aside>
      </div>
    </>
  );
}
