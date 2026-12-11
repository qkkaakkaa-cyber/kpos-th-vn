import { useState } from 'react';
import { tr, type Language } from './locale';
import { useSession } from './session';

export function LanguageSwitch() {
  const { language, changeLanguage } = useSession();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(false);
  async function change(next: Language) {
    setSaving(true);
    setError(false);
    try { await changeLanguage(next); }
    catch { setError(true); }
    finally { setSaving(false); }
  }
  return <div className="col" style={{ gap: 8 }}>
    <div className="seg" aria-label={tr('界面语言')} style={{ alignSelf: 'flex-start' }}>
      {([['zh', '中文'], ['th', 'ภาษาไทย']] as const).map(([value, label]) => <button key={value}
        type="button" lang={value} className={language === value ? 'on' : ''} aria-pressed={language === value}
        disabled={saving} onClick={() => void change(value)}>{label}</button>)}
    </div>
    {error && <small role="alert">{tr('设置未保存，请重试。')}</small>}
  </div>;
}
