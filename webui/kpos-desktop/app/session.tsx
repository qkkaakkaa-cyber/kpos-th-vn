// 登录状态和队列（左下角「进行中」小卡片、提交按钮的额度都用它）
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react';
import { useInterval } from '../shared/ui';
import { api, http } from './api';
import { AUTH_EXPIRED, options } from './live';
import type { Me, QueueInfo } from './types';
import { accountLanguage, browserLanguage, setLocale, type Language } from './locale';
import { LIVE } from './api';

type Ctx = { me: Me | null; setMe: (m: Me | null) => void; language: Language; changeLanguage: (language: Language) => Promise<void>; queue: QueueInfo | null; refreshQueue: () => void; ready: boolean; capabilitiesReady: boolean; retryCapabilities: () => void; brain: boolean; tools: boolean; works: boolean; webWorkflow: boolean };
const C = createContext<Ctx>(null as any);
export const useSession = () => useContext(C);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [guestLanguage, setGuestLanguage] = useState(browserLanguage);
  const [override, setOverride] = useState<{ user: Me; language: Language }>();
  const language = me ? (override?.user === me ? override.language : accountLanguage(me, guestLanguage)) : guestLanguage;
  setLocale(language);
  useEffect(() => { document.documentElement.lang = language === 'th' ? 'th' : 'zh-CN'; }, [language]);
  const changeLanguage = async (next: Language) => {
    if (!me) { setGuestLanguage(next); return; }
    if (LIVE) await http.put('/account-language', { language: next });
    setOverride({ user: me, language: next });
  };
  const [ready, setReady] = useState(false);
  const [queue, setQueue] = useState<QueueInfo | null>(null);
  const [capabilities, setCapabilities] = useState<{ user: Me; brain: boolean; tools: boolean; works: boolean; webWorkflow: boolean } | null>(null);

  const [capAttempt, setCapAttempt] = useState(0);
  const [capFailed, setCapFailed] = useState<Me | null>(null);
  const retryCapabilities = useCallback(() => setCapAttempt(n => n + 1), []);
  useEffect(() => {
    if (!me || !LIVE) return;
    let current = true;
    setCapFailed(null);
    options().then(settings => {
      if (current) setCapabilities({ user: me, brain: me.workspace.id === 'th' && !!settings.news_brain, tools: !!(settings.editor_tools || settings.download_tools), works: !!settings.works_board, webWorkflow: !!settings.web_workflow });
    }).catch(() => { if (current) setCapFailed(me); });
    return () => { current = false; };
  }, [me, capAttempt]);

  useEffect(() => {
    function expireSession() {
      setMe(null);
      setQueue(null);
    }

    window.addEventListener(AUTH_EXPIRED, expireSession);
    if (http.getToken()) {
      api.me().then(setMe).catch(() => http.setToken(null)).finally(() => setReady(true));
    } else {
      setReady(true);
    }
    return () => window.removeEventListener(AUTH_EXPIRED, expireSession);
  }, []);

  const refreshQueue = useCallback(() => { if (me) api.queue().then(setQueue).catch(() => {}); }, [me]);
  useEffect(() => { refreshQueue(); }, [refreshQueue]);
  // 有在做的就 3 秒刷一次，没有就 20 秒
  const busy = !!queue && queue.running.length + queue.queued.length > 0;
  useInterval(refreshQueue, me ? (busy ? 3000 : 20000) : null);

  const brain = me?.workspace.id === 'th' && (!LIVE || (capabilities?.user === me && capabilities.brain));
  const tools = capabilities?.user === me && capabilities.tools;
  const works = !LIVE || (capabilities?.user === me && capabilities.works);
  const webWorkflow = me?.workspace.id === 'th' && (!LIVE || (capabilities?.user === me && capabilities.webWorkflow));
  return <C.Provider value={{ me, setMe, language, changeLanguage, queue, refreshQueue, ready, capabilitiesReady: !me || !LIVE || capabilities?.user === me || capFailed === me, retryCapabilities, brain, tools, works, webWorkflow }}>{children}</C.Provider>;
}
