import { useThaiReading } from './ThaiReading';
import { tr } from "./locale";
// 员工端几个页面共用的块：制作选项、文章卡片
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Icon } from '../shared/icons';
import { ErrorBox, Loading, Modal, Seg, Thumb, useAsync, useToast } from '../shared/ui';
import { api, LIVE } from './api';
import { options as serverOptions, previewVoice, originalGenerationSettings, rerenderSettings, type GenerationSettings, type Options } from './live';
import type { Article, Job, Prefs } from './types';

const VOICES = ['欣怡女声 · 新闻播报', '子豪男声 · 新闻播报', '小雅女声 · 轻松'];
const MUSIC = ['自动选 · 新闻节奏 03', '新闻节奏 01', '轻快 02', '不要背景音乐'];

type Choice = { id: string; name: string };
type Choices = { voices: Choice[]; music: Choice[]; musicMax: number; options?: Options };
const DEMO: Choices = { voices: VOICES.map(v => ({ id: v, name: v })), music: MUSIC.map(v => ({ id: v, name: v })), musicMax: 60 };

export function publicVoiceName(name?: string) {
  if (!name) return '默认配音';
  if (/^Hsin[- ]?Yi\b/i.test(name)) return '欣怡 · 女声 · 新闻口播';
  return name.replace(/\s*·\s*(?:ElevenLabs|MiniMax|OpenAI|Edge(?: TTS)?)\b.*$/i, '');
}

/** 配音、音乐的选项：演示模式用上面的；正式模式读服务器 /options（配音没配 Key 的不列出来） */
export function useProductionOptions() {
  const [options, setOptions] = useState<Options>();
  useEffect(() => {
    if (!LIVE) return;
    let active = true;
    serverOptions().then(value => { if (active) setOptions(value); }).catch(() => {});
    return () => { active = false; };
  }, []);
  return options;
}

function useChoices(): Choices {
  const options = useProductionOptions();
  if (!LIVE) return DEMO;
  if (!options) return { voices: [], music: [], musicMax: 10 };
  const ready = new Set(options.providers.filter(p => p.ready).map(p => p.id));
  return {
    voices: options.voices.filter(v => ready.has(v.provider)).map(v => ({ id: v.id, name: publicVoiceName(v.name) })),
    music: options.music, musicMax: options.bgm_volume.max, options,
  };
}

/** 制作选项：改了会记住，下次默认。lengths 传 null 表示长度自动 */
export function ProdOptions({ value, onChange, lengths, defaultOpen = true, durationMode, persistLength = true, persistRate = true, persist = true, automaticLength = false, manualNarration = false }: {
  value: Prefs; onChange: (p: Prefs) => void; lengths: number[]; defaultOpen?: boolean; persistLength?: boolean;
  durationMode?: 'standard' | 'deep' | 'brief'; persistRate?: boolean; persist?: boolean; automaticLength?: boolean; manualNarration?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const toast = useToast();
  const choices = useChoices();
  const rate = choices.options?.voice_rate;
  const volume = choices.options?.voice_volume_percent;
  const availableLengths = (durationMode === 'deep' ? choices.options?.deep_durations
    : durationMode === 'brief' ? choices.options?.brief_durations : choices.options?.upload_durations) ?? lengths;
  const preferredLength = durationMode === 'deep' ? choices.options?.default_deep_duration ?? 180
    : choices.options?.default_duration ?? 60;
  const selectedLength = (automaticLength && value.length === 0) || availableLengths.includes(value.length) ? value.length
    : availableLengths.includes(preferredLength) ? preferredLength : availableLengths[0];
  const nameOf = (list: Choice[], id: string, fallback: string) => list.find(x => x.id === id)?.name || fallback;
  const set = (patch: Partial<Prefs>) => {
    const next = { ...value, ...patch };
    onChange(next);
    if (!persist) return;
    const saved = { ...patch };
    if (!persistLength) delete saved.length;
    if (!persistRate) delete saved.speed;
    if (!Object.keys(saved).length) return;
    api.savePrefs(saved).catch(() => toast('选项没存上，下次可能要重新选'));
  };
  const summary = LIVE ? `${nameOf(choices.voices, value.voice, '默认配音').split(' · ')[0]} · ${nameOf(choices.music, value.music, '默认配乐')}`
    : `${value.voice.split(' · ')[0]} · ${value.music.replace('自动选 · ', '')} · 语速 ${value.speed.toFixed(2)}`;
  return (
    <div style={{ border: '1px solid var(--line)', borderRadius: 12 }}>
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
        style={{ width: '100%', minHeight: 48, padding: '0 14px', display: 'flex', alignItems: 'center', gap: 8, border: 0, background: 'none', textAlign: 'left' }}>
        <Icon name={open ? 'down' : 'right'} size={16} color="#6A55A0" />
        <span className="sb" style={{ color: 'var(--p-deep)' }}>{tr("制作选项")}</span>
        <span className="small muted ell" style={{ marginLeft: 'auto' }}>{open && persist ? tr("改了会记住，下次默认") : summary}</span>
      </button>
      {open && (
        <div className="col" style={{ gap: 14, padding: '4px 14px 16px' }}>
          <Row label={tr(manualNarration ? "口播时长" : "成片时长上限")}>
            <Seg value={String(selectedLength)} onChange={v => set({ length: Number(v) })}
              options={[...(automaticLength ? [{ v: '0', label: tr(manualNarration ? '自动' : '按口播长度') }] : []), ...availableLengths.map(l => ({ v: String(l), label: l + '秒' }))]} />
          </Row>
          {manualNarration && <span className="small muted">{tr("自动按文案判断。改写时选了时长，资料充足会尽量用到约九成。")}</span>}
          {!!choices.options?.voice_deliveries?.length && <Row label={tr("口播风格")}>
            <Seg value={value.voiceDelivery || 'auto'} onChange={v => set({ voiceDelivery: v })}
              options={[{ v: 'auto', label: '随文案风格' }, ...choices.options.voice_deliveries.map(item => ({ v: item.id, label: item.label }))]} />
          </Row>}
          <Row label={tr("配音")}>
            <span className="row" style={{ gap: 6 }}>
              <select className="in" value={value.voice} onChange={e => set({ voice: e.target.value })} style={{ height: 34, fontSize: 13, maxWidth: 230 }}>{choices.voices.map(v => <option key={v.id} value={v.id}>{tr(v.name)}</option>)}</select>
              {!LIVE && <button type="button" className="btn ghost sm" onClick={() => toast('试听：' + value.voice)}><Icon name="play" size={12} color="#6A55A0" />{tr("试听")}</button>}
            </span>
          </Row>
          {LIVE ? <>
            {rate && <Row label={tr("语速")}>
              <input type="range" min={rate.min} max={rate.max} step={rate.step} value={value.speed}
                aria-label={tr("语速")} onChange={e => set({ speed: Number(e.target.value) })} />
              <span className="small num">{value.speed.toFixed(2)}{tr("倍")}</span>
            </Row>}
            {volume && <Row label={tr("配音音量")}><Slider v={value.voiceVol} min={volume.min} max={volume.max} step={volume.step}
              label={tr("配音音量")} onChange={v => set({ voiceVol: v })} /></Row>}
            {!rate && !volume && <Row label={tr("语速、配音音量")}><span className="small muted">{tr("暂不可用：现在由后台统一设置")}</span></Row>}
          </> : <>
            <Row label={tr("语速")}><Seg value={value.speed.toFixed(2)} onChange={v => set({ speed: Number(v) })} options={['0.90', '1.00', '1.05', '1.10', '1.20'].map(v => ({ v, label: v }))} /></Row>
            <Row label={tr("配音音量")}><Slider v={value.voiceVol} max={150} onChange={v => set({ voiceVol: v })} /></Row>
          </>}
          {choices.options?.voice_preview && choices.voices.some(v => v.id === value.voice) &&
            <VoicePreview key={`${value.voice}:${value.speed}:${value.voiceVol}`} prefs={value} />}
          <Row label={tr("背景音乐")}>
            <select className="in" value={value.music} onChange={e => set({ music: e.target.value })} style={{ height: 34, fontSize: 13, maxWidth: 230 }}>{choices.music.map(v => <option key={v.id} value={v.id}>{tr(v.name)}</option>)}</select>
          </Row>
          <Row label={tr("音乐音量上限")}><Slider v={value.musicVol} max={choices.musicMax} step={LIVE ? 1 : 5} onChange={v => set({ musicVol: v })} disabled={value.music === '不要背景音乐'} /></Row>
        </div>
      )}
    </div>
  );
}

function VoicePreview({ prefs }: { prefs: Prefs }) {
  const controller = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [src, setSrc] = useState<string>();
  const toast = useToast();
  useEffect(() => () => controller.current?.abort(), []);
  useEffect(() => () => { if (src) URL.revokeObjectURL(src); }, [src]);

  async function play() {
    const request = new AbortController();
    controller.current = request;
    setBusy(true);
    try {
      const audio = await previewVoice(prefs, request.signal);
      if (!request.signal.aborted) setSrc(URL.createObjectURL(audio));
    } catch (error) {
      if (!request.signal.aborted) toast((error as Error).message);
    } finally {
      if (!request.signal.aborted) setBusy(false);
    }
  }
  return <Row label={tr("配音试听")}>
    {src ? <audio controls autoPlay src={src} style={{ maxWidth: '100%' }} />
      : <button type="button" className="btn ghost sm" onClick={play} disabled={busy}>{busy ? tr("准备试听…") : tr("试听当前声音")}</button>}
  </Row>;
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return <div className="row wrap" style={{ justifyContent: 'space-between', gap: 8 }}><span className="small sb muted">{label}</span>{children}</div>;
}

export function Slider({ v, min = 0, max, onChange, disabled, step = 5, label = '音量' }: {
  v: number; min?: number; max: number; onChange: (v: number) => void; disabled?: boolean; step?: number; label?: string;
}) {
  return (
    <span className="row" style={{ gap: 8 }}>
      <input type="range" min={min} max={max} step={step} value={v} disabled={disabled} aria-label={label}
        onChange={e => onChange(Number(e.target.value))} style={{ width: 140, accentColor: '#6A55A0' }} />
      <span className="small num sb" style={{ width: 38, textAlign: 'right' }}>{v}%</span>
    </span>
  );
}

/** 用记住的选项；没拿到前先用默认 */
export function usePrefs(defaultSpeed?: number) {
  const [p, setP] = useState<Prefs>({ length: 60, voice: VOICES[0], speed: defaultSpeed ?? 1, voiceVol: 100, music: MUSIC[0], musicVol: 15 });
  useEffect(() => {
    let active = true;
    api.prefs().then(saved => {
      if (active) setP(defaultSpeed === undefined ? saved : { ...saved, speed: defaultSpeed });
    }).catch(() => {});
    return () => { active = false; };
  }, [defaultSpeed]);
  return [p, setP] as const;
}

export function ConfirmRerender({ job, onClose, onConfirm }: {
  job: Job; onClose: () => void; onConfirm: (settings?: GenerationSettings) => Promise<void>;
}) {
  const { data, loading, error, reload } = useAsync(() => LIVE ? originalGenerationSettings(job.id) : Promise.resolve(undefined), [job.id]);
  const [fallback] = usePrefs();
  const production = useProductionOptions();
  const [edits, setEdits] = useState<Prefs>();
  const [sourceVolume, setSourceVolume] = useState<number>();
  const [failure, setFailure] = useState('');
  const [busy, setBusy] = useState(false);
  const value = edits ?? {
    length: data?.target_duration ?? 0,
    voice: data?.voice || fallback.voice,
    music: data?.music || fallback.music,
    musicVol: data?.bgm_volume ?? fallback.musicVol,
    speed: data?.voice_rate ?? fallback.speed,
    voiceVol: data?.voice_volume_percent ?? fallback.voiceVol,
    voiceDelivery: data?.voice_delivery,
  };
  const mode = job.brief ? 'brief' : job.kind === 'deep' ? 'deep' : 'standard';
  const manual = data?.automatic_duration_available === true;
  const currentSourceVolume = sourceVolume ?? data?.source_volume;
  const confirm = async () => {
    setBusy(true);
    setFailure('');
    try {
      await onConfirm(LIVE ? await rerenderSettings(value, job, currentSourceVolume, manual) : undefined);
      onClose();
    } catch (err) {
      setFailure(err instanceof Error ? err.message : '提交失败');
    } finally {
      setBusy(false);
    }
  };
  return <Modal title={tr("生成参数")} onClose={() => { if (!busy) onClose(); }}>
    {loading ? <Loading rows={2} /> : error ? <ErrorBox error={error} retry={reload} /> : (
      <fieldset disabled={busy} style={{ padding: 0, border: 0, minWidth: 0 }}>
        <ProdOptions value={value} onChange={setEdits} lengths={mode === 'deep' ? [180] : mode === 'brief' ? [60] : [30, 45, 60, 90]}
          durationMode={mode} persist={false} automaticLength={manual} manualNarration={manual} />
        {currentSourceVolume != null && <Row label={tr("视频原声音量")}>
          <Slider v={currentSourceVolume} max={production?.source_volume?.max ?? 400} label={tr("视频原声音量")} onChange={setSourceVolume} />
        </Row>}
        {failure && <p role="alert">{failure}</p>}
        <button className="btn" onClick={confirm}>{busy ? tr("正在提交…") : tr("确认生成")}</button>
      </fieldset>
    )}
  </Modal>;
}

/** 左边的文章：封面、标题、正文、原图 */
export function ArticleCard({ a, actions, children, onRemovePicture }: {
  a: Article; actions?: ReactNode; children?: ReactNode; onRemovePicture?: (id: string) => void;
}) {
  const { reading } = useThaiReading([a.title, ...a.paras]);
  return (
    <section className="card col" style={{ gap: 0, overflow: 'hidden', flex: '1 1 0', minWidth: 0 }}>
      {!!a.images.length && <Thumb w="100%" h={220} src={a.images[0].src} style={{ borderRadius: 0 }} />}
      <div className="col" style={{ padding: '20px 24px', gap: 12 }}>
        <span className="row wrap small muted" style={{ gap: 8 }}>
          {a.cat && <span className="chip c-p">{tr(a.cat)}</span>}{[a.source, a.date, a.medias ? `${a.medias}家媒体` : ''].filter(Boolean).join(' · ')}
          {a.url && <a href={a.url} target="_blank" rel="noreferrer noopener" className="sb">{tr("原网页 ↗")}</a>}
        </span>
        <h2 style={{ margin: 0, fontSize: 22, lineHeight: '31px', fontWeight: 700 }}>{reading(a.title)}</h2>
        {actions}
        {a.paras.map((p, i) => <p key={i} className={i > 0 ? 'muted' : ''} style={{ margin: 0, fontSize: 15, lineHeight: '27px' }}>{reading(p)}</p>)}
        <div className="col" style={{ gap: 8 }}>
          <span className="small b">{tr("文章里的原图 ·") + " "}{a.images.length}{tr("张")}</span>
          {!!a.images.length && <div className="row wrap" aria-label={tr("原文配图")} style={{ gap: 8 }}>
            {a.images.map((im, i) => onRemovePicture
              ? <RemovablePicture key={im.id} src={im.src} index={i} label={`删除原文图片 ${i + 1}`} remove={() => onRemovePicture(im.id)} />
              : <Thumb key={im.id} w={96} h={64} i={i} src={im.src} />)}
          </div>}
          {children}
        </div>
      </div>
    </section>
  );
}

export function RemovablePicture({ src, index, label, remove }: {
  src?: string | null; index: number; label: string; remove: () => void;
}) {
  return <div style={{ position: 'relative', width: 96 }}>
    <Thumb src={src} w={96} h={64} i={index} />
    <button type="button" className="btn ghost sm" aria-label={label} title={label}
      style={{ position: 'absolute', top: 3, right: 3, minHeight: 26, height: 26, width: 26, padding: 0, background: 'white' }}
      onClick={remove}><Icon name="x" size={14} /></button>
  </div>;
}
