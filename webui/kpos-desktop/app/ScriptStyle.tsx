import { tr } from "./locale";
import { useId, useState } from 'react';
import { ErrorBox, useAsync, useToast } from '../shared/ui';
import { api, LIVE } from './api';
import { useProductionOptions } from './components';
import type { ScriptStyleOption } from './live';
import type { ScriptStyle } from './types';
import { useSession } from './session';

const DEMO: ScriptStyleOption[] = [
  { id: 'standard', label: '标准新闻', description: '按中文社现有的新闻规范写。' },
  { id: 'brief', label: '简洁快讯', description: '结论先讲，用短句交代最重要的事实。' },
  { id: 'explainer', label: '通俗解说', description: '用白话解释背景，以及这件事和谁有关。' },
  { id: 'timeline', label: '时间线梳理', description: '先说最新进展，再按已核实的时间梳理经过。' },
  { id: 'qa', label: '问答拆解', description: '用观众最想知道的问题串起报道。' },
  { id: 'highlights', label: '要点速览', description: '挑出最重要的几件事，逐条讲清。' },
  { id: 'factcheck', label: '事实核查', description: '分清说法、证据和仍待确认的部分。' },
  { id: 'focus', label: '焦点追踪', description: '围绕事件最关键的一个问题展开。' },
  { id: 'scene', label: '现场纪实', description: '从有出处的现场细节切入，交代事件经过。' },
  { id: 'responses', label: '多方回应', description: '对照不同相关方的公开说法和行动。' },
];

export function styleLabel(value: ScriptStyle) {
  return DEMO.find(style => style.id === value)?.label;
}

export function ScriptStylePicker({ value, onChange, label = '文案风格', disabled = false }: {
  value: ScriptStyle; onChange: (value: ScriptStyle) => void; label?: string; disabled?: boolean;
}) {
  const group = useId();
  const options = useProductionOptions();
  const styles = LIVE ? options?.script_styles : DEMO;
  if (!styles?.length) return null;
  return <div className="col" style={{ gap: 6 }}>
    <span className="sb" id={`${group}-label`}>{tr(label)}</span>
    <div className="row wrap" style={{ gap: 6 }} role="radiogroup" aria-labelledby={`${group}-label`} aria-describedby={`${group}-description`}>
      {styles.map(style => <label className="field" key={style.id} style={{ cursor: 'pointer', ...(style.id === value && { borderColor: 'var(--p)', background: 'var(--p-soft)' }) }}>
        <input type="radio" name={group} value={style.id} checked={style.id === value} disabled={disabled}
          onChange={() => onChange(style.id)} style={{ flex: 'none', margin: 0, outline: 'revert', accentColor: 'var(--p)' }} />
        {style.id === 'standard' ? tr("中文社标准") : tr(style.label)}
      </label>)}
    </div>
    <span className="small muted" id={`${group}-description`}>{tr(styles.find(s => s.id === value)?.description)}{tr("保留事实和所选视频时长。")}</span>
  </div>;
}

export function useCreationStyle() {
  const workspace = useSession().me?.workspace.id;
  const saved = useAsync(() => api.creativeStyle(), [workspace]);
  const [override, setOverride] = useState<{ workspace?: string; style: ScriptStyle }>();
  return {
    value: (override?.workspace === workspace ? override?.style : undefined) ?? saved.data?.style ?? 'standard',
    choose: (style: ScriptStyle) => setOverride({ workspace, style }),
    loading: saved.loading,
  };
}

export function CreativeStyleSetting() {
  const saved = useAsync(() => api.creativeStyle(), []);
  const toast = useToast();
  const [draft, setDraft] = useState<ScriptStyle>();
  const [saving, setSaving] = useState(false);
  async function save() {
    if (!draft || saving) return;
    setSaving(true);
    try {
      saved.setData(await api.saveCreativeStyle(draft));
      setDraft(undefined);
      toast('默认创作类型已保存');
    } catch (e) { toast(e instanceof Error ? e.message : '设置未保存，请重试。'); }
    finally { setSaving(false); }
  }
  return <section className="card pad col" style={{ gap: 10 }}>
    {saved.error ? <ErrorBox error={saved.error} retry={saved.reload} /> : saved.loading ? <span className="small muted">{tr("正在读取默认创作类型…")}</span> : <>
      <ScriptStylePicker label={tr("默认创作类型")} value={draft ?? saved.data?.style ?? 'standard'} onChange={setDraft} disabled={saving} />
      <span className="small muted">{tr("保存到你的工号。制作快讯、深度或上传素材改写时会自动选中，单条可以另选。")}</span>
      {draft && draft !== saved.data?.style && <button type="button" className="btn soft" style={{ alignSelf: 'flex-start' }} disabled={saving} onClick={() => void save()}>{saving ? tr("正在保存…") : tr("保存默认类型")}</button>}
    </>}
  </section>;
}
