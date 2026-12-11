import { createRoot } from 'react-dom/client';
import { TikTokMonitor } from './TikTokMonitor';
import { SessionProvider } from '../session';
import { ToastHost } from '../../shared/ui';

export function mountMonitor() {
  createRoot(document.getElementById('root')!).render(<ToastHost><SessionProvider><main style={{ maxWidth: 1000, margin: '0 auto', padding: 20 }}>
    <header className="top"><h1>自动采集 · 一键剪辑</h1><a className="btn soft" href="/#/tools?tool=download">返回 KPOS 工具</a></header>
    <TikTokMonitor standalone />
  </main></SessionProvider></ToastHost>);
}
