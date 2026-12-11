import { useEffect, useId, useRef, useState } from 'react';
import { tr } from '../locale';
import { http, media, type Options } from '../live';
import { ProdOptions } from '../components';
import { useSession } from '../session';
import { THAI_NARRATION_RATE, vietnamNarrationRate, type UploadLayout } from '../types';
const { post } = http;
type Cue = { id: string; start: number; end: number; original: string; text: string };
type SubtitleDraft = { state: 'processing' | 'ready' | 'failed'; cues?: Cue[]; message?: string };
export interface OneClickDraft {
  upload_id: string; title: string; script: string; seconds: number; duration: number; source_url?: string;
  has_audio?: boolean;
  layout?: UploadLayout; frame_fit?: string; script_basis?: string; max_script_chars?: number;
  research_note?: string; sources?: { url: string; title: string }[];
  should_generate_narration?: boolean; footage_type?: string; caption?: string; review_items?: string[];
  check?: { value: string; reason: string }[];
}
function Issues({ items }: { items: { value: string; reason: string }[] }) {
  return items.length ? <p className="note">{tr('发出前请核对：')}{items.map(i => `${i.value}（${i.reason}）`).join('；')}</p> : null;
}

export function OneClickConfirm({ result, defaults, options, onSubmitted, workspaceId }: {
  result: OneClickDraft; defaults: import('../types').Prefs; options: Options; onSubmitted: (id: string) => void; workspaceId?: string;
}) {
  const { me } = useSession();
  const workspace = workspaceId || me?.workspace.id;
  const vietnam = workspace === 'vn';
  const supportsSourceAudio = options.one_click_source_audio === true;
  const layouts = supportsSourceAudio ? options.manual_subtitle_layouts ?? options.upload_layouts : options.upload_layouts;
  const fullscreen = result.layout === 'fullscreen' &&
    layouts?.some(layout => layout.id === 'fullscreen' && layout.available);
  const layoutUnavailable = result.layout === 'fullscreen' && !fullscreen;
  const [title, setTitle] = useState(result.title);
  const [script, setScript] = useState(result.script);
  const [confirmed, setConfirmed] = useState(false);
  const [narrationEnabled, setNarrationEnabled] = useState(false);
  const canTranslateSource = options.manual_subtitle_translation === true && result.has_audio !== false;
  const [translateSource, setTranslateSource] = useState(false);
  const [subtitleID, setSubtitleID] = useState('');
  const [subtitleDraft, setSubtitleDraft] = useState<SubtitleDraft>();
  const [subtitleEdits, setSubtitleEdits] = useState<Record<string, string>>({});
  const [previewURL, setPreviewURL] = useState('');
  const [previewBusy, setPreviewBusy] = useState(false);
  const preview = useRef<HTMLVideoElement>(null);
  const audioChoice = useId();
  const [trim, setTrim] = useState(0);
  const [sourceVolume, setSourceVolume] = useState(options.source_volume?.default ?? 10);
  const speed = vietnam ? vietnamNarrationRate(fullscreen ? 'fullscreen' : 'newsroom')
    : workspace === 'th' ? THAI_NARRATION_RATE : 1.02;
  const [prefs, setPrefs] = useState({ ...defaults, voice: options.voices.some(voice => voice.id === defaults.voice) ? defaults.voice : options.default_voice, music: options.music.some(track => track.id === defaults.music) ? defaults.music : options.default_music, length: 0, speed });
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const requestKey = useRef(crypto.randomUUID());
  const subtitleKey = useRef(crypto.randomUUID());
  const usesNarration = !supportsSourceAudio || narrationEnabled;
  const usesTranslation = !usesNarration && canTranslateSource && translateSource;
  const captionOnly = result.script_basis === 'title_description';
  const maxChars = result.max_script_chars ?? Math.max(10, Math.max(1, Math.floor(result.duration * .9) - 3) * 4.2 - 4);
  const overlong = usesNarration && (captionOnly || result.max_script_chars != null) &&
    script.replace(/\s/g, '').length > maxChars;
  const spokenSeconds = Math.max(1, Math.round(script.replace(/\s/g, '').length / 4.6));
  const valid = !!result.upload_id && title.trim().length > 0 && title.trim().length <= 100 &&
    (!usesNarration || (confirmed && script.trim().length >= 10 && script.trim().length <= 800));
  const subtitlesReady = subtitleDraft?.state === 'ready' &&
    Object.values(subtitleEdits).some(text => text.trim());
  useEffect(() => {
    if (!usesTranslation || !subtitleID || subtitleDraft?.state !== 'processing') return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const next = await http.get<SubtitleDraft>('/subtitles/' + subtitleID);
        if (stopped) return;
        setSubtitleDraft(next);
        if (next.state === 'ready') {
          setSubtitleEdits(Object.fromEntries((next.cues ?? []).map(cue => [cue.id, cue.text])));
        }
      } catch (failure) {
        if (!stopped) setSubtitleDraft({ state: 'failed', message: failure instanceof Error ? failure.message : '读取字幕失败。' });
      }
    };
    timer = setTimeout(() => void poll(), 1600);
    return () => { stopped = true; clearTimeout(timer); };
  }, [usesTranslation, subtitleID, subtitleDraft]);

  async function previewSource() {
    setPreviewBusy(true);
    try { setPreviewURL(await media('/subtitles/' + subtitleID + '/source')); }
    catch { setError('原片预览暂不可用，可以继续校对字幕。'); }
    finally { setPreviewBusy(false); }
  }
  async function submit() {
    if (!valid || submitting || layoutUnavailable || overlong) return;
    setSubmitting(true);
    setError('');
    try {
      if (usesTranslation) {
        if (!subtitleID) {
          const draft = await post<{ id: string }>('/subtitles', {
            idempotency_key: subtitleKey.current, upload_ids: [result.upload_id], source_trim_start: trim,
          });
          setSubtitleID(draft.id);
          setSubtitleDraft({ state: 'processing' });
        } else if (subtitleDraft?.state === 'failed') {
          const next = await post<SubtitleDraft>('/subtitles/' + subtitleID + '/retry', {});
          setSubtitleDraft(next.state === 'ready' ? { state: 'processing' } : next);
        } else if (subtitlesReady) {
          const job = await post<{ id: string }>('/subtitles/' + subtitleID + '/export', {
            title: title.trim(), layout: fullscreen ? 'fullscreen' : undefined,
            frame_fit: fullscreen ? result.frame_fit : undefined, subtitles: subtitleEdits, subtitle_enabled: true,
          });
          onSubmitted(job.id);
        }
        return;
      }
      const job = await post<{ id: string }>('/jobs/upload', {
        idempotency_key: requestKey.current, upload_ids: [result.upload_id], mode: usesNarration ? 'verbatim' : 'source',
        layout: fullscreen ? 'fullscreen' : undefined, frame_fit: fullscreen ? result.frame_fit : undefined,
        title: title.trim(), source_trim_start: trim,
        ...(usesNarration ? {
          text: script.trim(), signoff: true, source_volume: sourceVolume,
          voice: prefs.voice, voice_rate: prefs.speed, voice_volume_percent: prefs.voiceVol, voice_delivery: prefs.voiceDelivery,
          music: prefs.music, bgm_volume: prefs.musicVol, target_duration: prefs.length || undefined,
        } : {}),
      });
      onSubmitted(job.id);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '生成失败，请重试。');
    } finally { setSubmitting(false); }
  }
  return <div className="col">
    <h2>{tr(usesNarration ? '确认口播文案' : '确认成片')}</h2>
    {supportsSourceAudio && <div className="row" role="radiogroup" aria-label={tr('声音')}>
      <label className="row"><input type="radio" name={audioChoice} checked={!narrationEnabled} disabled={submitting}
        onChange={() => setNarrationEnabled(false)} />{tr('不口播（原声）')}</label>
      <label className="row"><input type="radio" name={audioChoice} checked={narrationEnabled} disabled={submitting}
        onChange={() => setNarrationEnabled(true)} />{tr('加口播')}</label>
    </div>}
    {!usesNarration && canTranslateSource && <label className="row">
      <input type="checkbox" checked={translateSource} disabled={submitting}
        onChange={event => setTranslateSource(event.currentTarget.checked)} />
      {tr('识别原声并翻译成中文字幕')}
    </label>}
    <p className="small muted">{result.layout === 'fullscreen' ? tr('竖屏素材 · 全屏竖版') : tr('横屏或方形素材 · 中文社版式')}</p>
    {layoutUnavailable && <p role="alert">{tr('竖屏品牌版式暂不可用，请联系管理员；不会自动改用横屏模板。')}</p>}
    <small>{tr('原视频')} {result.duration}{tr('秒')}{usesNarration && <> · {tr('预计口播正文')} {spokenSeconds}{tr('秒')}</>}</small>
    {overlong && <p role="alert">{tr('口播长于原视频可用时长，请先缩短文案，避免声音说不完。')}</p>}
    {(usesNarration || result.should_generate_narration === false) && result.research_note &&
      <p className="small muted" role="status">{result.research_note}</p>}
    {usesNarration && result.footage_type && <small>{tr('稿件类型')} {result.footage_type}</small>}
    {(usesNarration || result.should_generate_narration === false) && !!result.review_items?.length &&
      <p className="note">{tr('待核对')} · {result.review_items.join('；')}</p>}
    {result.should_generate_narration != null && result.source_url &&
      <a href={result.source_url} target="_blank" rel="noreferrer noopener">{tr('查看原视频')}</a>}
    {usesNarration && <Issues items={result.check ?? []} />}
    {usesNarration && !!result.sources?.length && <ul>{result.sources.map(source => <li key={source.url}>
      <a href={source.url} target="_blank" rel="noreferrer noopener">{source.title}</a>
    </li>)}</ul>}
    <label className="lab">{tr('发布标题')}<input className="in" maxLength={100} value={title}
      onChange={event => { setTitle(event.currentTarget.value); setConfirmed(false); }} /></label>
    {usesNarration && <label className="lab">{tr('口播文案')}<textarea className="in" rows={8} maxLength={800} value={script}
      onChange={event => { setScript(event.currentTarget.value); setConfirmed(false); }} /></label>}
    {usesNarration && result.caption && <label className="lab">{tr('配文')}
      <textarea className="in" rows={3} value={result.caption} readOnly /></label>}
    <label className="lab">{tr('裁掉片头秒数')}<input className="in" type="number" min={0}
      disabled={usesTranslation && !!subtitleID}
      max={Math.max(0, Math.floor((result.duration - 1) * 10) / 10)} step={0.1} value={trim}
      onChange={event => {
        setTrim(Math.min(Number(event.currentTarget.max), Math.max(0, +event.currentTarget.value)));
        subtitleKey.current = crypto.randomUUID();
        setSubtitleID(''); setSubtitleDraft(undefined); setPreviewURL('');
      }} /></label>
    {usesTranslation && subtitleDraft && <section className="col" aria-label={tr('校对中文字幕')}>
      {subtitleDraft.state !== 'ready' && <p role="status">
        {subtitleDraft.message ?? tr('正在识别原声并翻译中文字幕…')}
      </p>}
      <button type="button" className="btn ghost" disabled={submitting} onClick={() => {
        subtitleKey.current = crypto.randomUUID();
        setSubtitleID(''); setSubtitleDraft(undefined); setPreviewURL('');
      }}>{tr('重新调整片头裁剪')}</button>
      {subtitleDraft.state === 'ready' && <>
        {previewURL ? <video ref={preview} src={previewURL} controls preload="metadata"
          style={{ maxWidth: '100%', maxHeight: 360 }} />
          : <button type="button" className="btn ghost" disabled={previewBusy} onClick={() => void previewSource()}>
            {tr(previewBusy ? '正在读取原片…' : '试听原片')}
          </button>}
        {(subtitleDraft.cues ?? []).map(cue => <div className="col" key={cue.id}>
          <button type="button" className="btn ghost" disabled={!previewURL} onClick={() => {
            if (preview.current) { preview.current.currentTime = cue.start; void preview.current.play().catch(() => {}); }
          }}>{cue.start.toFixed(1)}–{cue.end.toFixed(1)} {tr('秒')}</button>
          <small>{cue.original}</small>
          <textarea className="in" rows={2} maxLength={100} aria-label={tr('中文字幕') + ' ' + cue.id}
            value={subtitleEdits[cue.id] ?? ''} onChange={event =>
              setSubtitleEdits({ ...subtitleEdits, [cue.id]: event.currentTarget.value })} />
        </div>)}
      </>}
    </section>}
    {usesNarration && <>
      <label className="lab">{tr('视频原声音量')} {sourceVolume}%<input type="range" min={0} max={options.source_volume?.max ?? 100}
        value={sourceVolume} onChange={event => setSourceVolume(+event.currentTarget.value)} /></label>
      <ProdOptions value={prefs} onChange={setPrefs} lengths={options.upload_durations} durationMode="standard" persist={false} automaticLength />
      <label className="row"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.currentTarget.checked)} />
        {tr('我已核对口播正文和事实')}</label>
    </>}
    {error && <p role="alert">{error}</p>}
    <button className="btn" disabled={!valid || submitting || layoutUnavailable || overlong ||
      (usesTranslation && !!subtitleID && subtitleDraft?.state !== 'failed' && !subtitlesReady)} onClick={() => void submit()}>
      {tr(submitting ? '正在提交…' : usesTranslation && !subtitleID ? '识别并翻译字幕'
        : usesTranslation && subtitleDraft?.state === 'failed' ? '重新识别字幕' : '生成成片')}</button>
  </div>;
}

