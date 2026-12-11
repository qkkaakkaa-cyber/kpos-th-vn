import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { useSession } from './session';
import { http } from './live';
import { LIVE } from './api';

const thai = /[ก-๙]/;
const foreignText = /[\u3400-\u9fff]|[A-Za-z]{3}/;
const cache = new Map<string, string>();
const failures = new Map<string, number>();
const inFlight = new Map<string, Promise<unknown>>();
const listeners = new Set<() => void>();
const publish = () => listeners.forEach(fn => fn());

function requestReadings(texts: string[]) {
  const pending = texts.filter(text => !cache.has(text) && !inFlight.has(text) && (!failures.has(text) || Date.now() - failures.get(text)! > 60_000));
  while (pending.length) {
    const batch = pending.splice(0, 1);
    let size = batch[0].length;
    while (batch.length < 26 && pending.length && size + pending[0].length <= 6200) {
      size += pending[0].length;
      batch.push(pending.shift()!);
    }
    // Start subsequent batches only after the previous request settles.
    const previous = [...new Set(inFlight.values())];
    const token = http.getToken();
    const work = Promise.allSettled(previous).then(() => {
      if (!token || token !== http.getToken()) throw new Error('Account changed');
      return http.post<{ items: (string | null)[] }>('/thai-reading', { texts: batch });
    })
      .then(r => {
        batch.forEach((text, i) => {
          if (r.items[i]) {
            if (cache.size >= 3000) cache.delete(cache.keys().next().value!);
            cache.set(text, r.items[i]!);
          } else failures.set(text, Date.now());
        });
      })
      .catch(() => batch.forEach(text => failures.set(text, Date.now())))
      .finally(() => { batch.forEach(text => inFlight.delete(text)); publish(); });
    batch.forEach(text => inFlight.set(text, work));
  }
}

function parts(text: string) {
  return text.match(/[\s\S]{1,1800}(?:[。！？\n]|$)|[\s\S]{1,1800}/g) ?? [];
}

export function useThaiReading(raw: (string | undefined | null)[]) {
  const { language } = useSession();
  const [, redraw] = useState(0);
  const token = LIVE && language === 'th' ? http.getToken() : '';
  const key = JSON.stringify(token ? [...new Set(raw.filter((s): s is string => !!s && !thai.test(s) && foreignText.test(s))) ] : []);
  const source = useMemo(() => new Set<string>(JSON.parse(key)), [key]);
  useEffect(() => {
    if (!token || !source.size) return;
    const listener = () => redraw(i => i + 1);
    listeners.add(listener);
    requestReadings([...new Set([...source].flatMap(parts))]);
    listener();
    return () => { listeners.delete(listener); };
  }, [token, source]);
  function read(text?: string | null): string {
    if (!text || !source.has(text)) return text || '';
    const values = parts(text).map(part => cache.get(part));
    return values.length && values.every(Boolean) ? values.join(' ') : text;
  }
  function reading(text?: string | null): ReactNode {
    const value = read(text);
    if (text && source.has(text) && value === text) {
      const failed = parts(text).some(part => failures.has(part) && !cache.has(part) && !inFlight.has(part));
      return <span title={failed ? 'แสดงต้นฉบับ: ยังแปลไม่ได้' : 'กำลังแปลเป็นภาษาไทย…'}>{text}</span>;
    }
    return value;
  }
  return { read, reading };
}
