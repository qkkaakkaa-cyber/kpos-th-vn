import { useEffect, useState } from "react";
import type { GenerateSettings, Job, Options } from "../api/types";
import { generationSettings, type RegenerationSettings } from "../api/endpoints";
import { useApi, useLocal } from "../hooks/useApi";
import { ErrorBox, Loading, Modal, Seg } from "./ui";

export interface Settings extends GenerateSettings {
  voice_rate: number;
  voice_volume: number;
}

export function durationChoices(options: Options | null, kind = "quick") {
  if (kind === "deep") return options?.deep_durations ?? [180];
  if (kind === "brief") return options?.brief_durations ?? [60];
  return options?.upload_durations ?? [30, 45, 60, 90];
}

export function selectedDuration(options: Options | null, value: number, kind = "quick") {
  const choices = durationChoices(options, kind);
  const preferred = kind === "deep" ? options?.default_deep_duration ?? 180 : options?.default_duration ?? 60;
  return choices.includes(value) ? value : choices.includes(preferred) ? preferred : choices[0];
}

/** 制作选项：配音、语速、音量、背景音乐、时长。改过的记在本机，下次默认。 */
export function useGenerateSettings(options: Options | null, scope: "news" | "upload" | "script") {
  const [settings, setSettings] = useLocal<Settings>(`settings-${scope}`, {
    voice: "", music: "", bgm_volume: options?.bgm_volume.default ?? -1, duration: options?.default_duration ?? 60,
    voice_rate: 1.0, voice_volume: 100,
  });
  // 服务器给的默认值补进来；保存过的配音已经下架时换成默认配音
  useEffect(() => {
    if (!options) return;
    const voiceOk = options.voices.some((voice) => voice.id === settings.voice);
    const musicOk = options.music.some((music) => music.id === settings.music);
    const volumeOk = Number.isFinite(settings.bgm_volume)
      && settings.bgm_volume >= 0 && settings.bgm_volume <= options.bgm_volume.max;
    if (!voiceOk || !musicOk || !volumeOk) {
      setSettings({
        ...settings,
        voice: voiceOk ? settings.voice : options.default_voice,
        music: musicOk ? settings.music : options.default_music,
        bgm_volume: volumeOk ? settings.bgm_volume : options.bgm_volume.default,
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [options]);
  return [settings, setSettings] as const;
}

export function GenerateOptions({ options, settings, onChange, durations, showScriptStyle = true }: {
  options: Options | null;
  settings: Settings;
  onChange: (settings: Settings) => void;
  durations: number[];
  showScriptStyle?: boolean;
}) {
  const set = <K extends keyof Settings>(key: K, value: Settings[K]) => onChange({ ...settings, [key]: value });
  const voices = options?.voices || [];
  const readyProviders = new Set((options?.providers || []).filter((provider) => provider.ready).map((provider) => provider.id));
  const delivery = settings.voice_delivery || (settings.script_style === "story" ? "energetic" : "steady");
  const voice = voices.find((item) => item.id === settings.voice);
  const bgmVolume = settings.bgm_volume < 0 ? (options?.bgm_volume.default ?? 15) : settings.bgm_volume;
  return (
    <div className="opts">
      <div className="opt"><span className="bold">制作选项</span><span className="small muted right-auto">改了会记住，下次默认</span></div>
      <div className="opt">
        <span className="k">成片时长上限</span>
        {durations.length > 1
          ? <Seg value={settings.duration} options={durations.map((value) => ({ value, label: `${value}秒` }))} onChange={(value) => set("duration", value)} />
          : <span className="chip c-g">{durations[0]}秒以内</span>}

      </div>
      {showScriptStyle && !!options?.script_styles?.length && (
        <label className="opt"><span className="k">文案风格</span>
          <select className="select grow" value={settings.script_style || options.default_script_style || "standard"}
            onChange={(event) => set("script_style", event.target.value)}>
            {options.script_styles.map((style) => <option key={style.id} value={style.id}>{style.label}</option>)}
          </select>
        </label>
      )}
      {!!options?.voice_deliveries?.length && (
        <div className="opt"><span className="k">口播风格</span>
          <Seg value={delivery} options={options.voice_deliveries.map((option) => ({ value: option.id, label: option.label }))}
            onChange={(value) => set("voice_delivery", value)} />
        </div>
      )}
      <div className="opt">
        <span className="k">配音</span>
        <select className="select grow" style={{ height: 34 }} value={settings.voice} onChange={(event) => set("voice", event.target.value)} aria-label="配音">
          {voices.map((item) => (
            <option key={item.id} value={item.id} disabled={!readyProviders.has(item.provider)}>
              {item.code} {item.name}{item.description ? ` · ${item.description}` : ""}{readyProviders.has(item.provider) ? "" : "（未配置）"}
            </option>
          ))}
        </select>
      </div>
      {voice && <div className="opt small muted" style={{ minHeight: 0, paddingTop: 0 }}><span className="k" />{voice.provider === "elevenlabs" ? "ElevenLabs" : "MiniMax"} · {voice.gender || "—"}</div>}
      <div className="opt">
        <span className="k">语速</span>
        <Seg value={settings.voice_rate} options={[0.9, 1.0, 1.1, 1.2].map((value) => ({ value, label: value.toFixed(1) }))} onChange={(value) => set("voice_rate", value)} />
      </div>
      <div className="opt">
        <span className="k">配音音量</span>
        <input type="range" min={50} max={200} step={10} value={settings.voice_volume} onChange={(event) => set("voice_volume", Number(event.target.value))} aria-label="配音音量" />
        <span className="small num muted" style={{ width: 40, textAlign: "right" }}>{settings.voice_volume}%</span>
      </div>
      <div className="opt">
        <span className="k">背景音乐</span>
        <select className="select grow" style={{ height: 34 }} value={settings.music} onChange={(event) => set("music", event.target.value)} aria-label="背景音乐">
          {(options?.music || []).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </div>
      <div className="opt">
        <span className="k">音乐音量上限</span>
        <input type="range" min={0} max={options?.bgm_volume.max ?? 100} step={1} value={bgmVolume} onChange={(event) => set("bgm_volume", Number(event.target.value))} aria-label="背景音乐音量" />
        <span className="small num muted" style={{ width: 40, textAlign: "right" }}>{bgmVolume}%</span>
      </div>
    </div>
  );
}

export function ConfirmRegeneration({ job, options, onClose, onConfirm }: {
  job: Job;
  options: Options | null;
  onClose: () => void;
  onConfirm: (settings: RegenerationSettings) => Promise<void>;
}) {
  const { data, loading, error, reload } = useApi(() => generationSettings(job.id), [job.id]);
  const [changes, setChanges] = useState<Partial<Settings>>({});
  const [sourceVolume, setSourceVolume] = useState<number>();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const kind = job.brief ? "brief" : job.deep ? "deep" : "quick";
  const settings: Settings = {
    voice: data?.voice || options?.default_voice || "",
    music: data?.music || options?.default_music || "",
    bgm_volume: data?.bgm_volume ?? options?.bgm_volume.default ?? 15,
    voice_delivery: data?.voice_delivery,
    duration: selectedDuration(options, data?.target_duration ?? 0, kind),
    voice_rate: data?.voice_rate ?? 1,
    voice_volume: data?.voice_volume_percent ?? 100,
    ...changes,
  };
  const submit = async () => {
    setBusy(true);
    setFailure("");
    try {
      await onConfirm({
        voice: settings.voice, music: settings.music, bgm_volume: settings.bgm_volume,
        voice_delivery: settings.voice_delivery, target_duration: settings.duration,
        voice_rate: settings.voice_rate, voice_volume_percent: settings.voice_volume,
        source_volume: sourceVolume ?? data?.source_volume,
      });
      onClose();
    } catch (err) {
      setFailure(err instanceof Error ? err.message : "提交失败");
    } finally {
      setBusy(false);
    }
  };
  return <Modal title="生成参数" onClose={() => { if (!busy) onClose(); }}>
    {loading || !options ? <Loading /> : error ? <ErrorBox message={error} onRetry={reload} /> : (
      <fieldset disabled={busy} style={{ border: 0, padding: 0, minWidth: 0 }}>
        <GenerateOptions options={options} settings={settings} onChange={setChanges}
          durations={durationChoices(options, kind)} showScriptStyle={false} />
        {data?.source_volume != null && <label className="opt">
          <span className="k">视频原声音量</span>
          <input type="range" min={0} max={options.source_volume.max} step={1}
            value={sourceVolume ?? data.source_volume} onChange={(event) => setSourceVolume(Number(event.target.value))} />
          <span>{sourceVolume ?? data.source_volume}%</span>
        </label>}
        {failure && <p role="alert">{failure}</p>}
        <button className="btn lg block" onClick={submit}>{busy ? "正在提交…" : "确认生成"}</button>
      </fieldset>
    )}
  </Modal>;
}
