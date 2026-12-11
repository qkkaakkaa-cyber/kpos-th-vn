import thai from './thai.txt?raw';

export type Language = 'zh' | 'th';
const words = new Map(thai.trimEnd().split('\n').filter(line => line.includes('|')).map(line => {
  const i = line.indexOf('|');
  return [line.slice(0, i), line.slice(i + 1)];
}));
let current: Language = 'zh';
export const browserLanguage = (): Language => /^th(?:-|$)/i.test(navigator.language) ? 'th' : 'zh';
export function accountLanguage(user: { language?: Language | null; name: string; workspace: { id: string } }, fallback: Language): Language {
  if (user.language) return user.language;
  if (user.workspace.id !== 'th' || /[\u3400-\u9fff]/.test(user.name)) return 'zh';
  return /[ก-๙]/.test(user.name) ? 'th' : fallback;
}
export function setLocale(next: Language) { current = next; }
export function tr<T extends string | undefined | null>(value: T): T | string {
  if (current !== 'th' || !value) return value;
  const exact = words.get(value);
  if (exact) return exact;
  const trimmed = value.trim();
  const translation = words.get(trimmed);
  if (translation) return value.replace(trimmed, translation);
  const relative = /^(\d+)(分钟前|小时前|天前)$/.exec(value);
  if (relative) return relative[1] + ({ '分钟前': ' นาทีที่แล้ว', '小时前': ' ชม. ที่แล้ว', '天前': ' วันที่แล้ว' }[relative[2]]);
  return value;
}

export const isThaiInterface = () => current === 'th';
