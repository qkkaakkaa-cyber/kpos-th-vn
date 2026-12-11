// An additive entry for the deployed shell: keep its existing release bundle intact.
// The normal source build also includes the tool in EditorTools' selector.
import { http } from './live';

if (document.documentElement.dataset.tiktokMonitor === 'page') {
  void import('./pages/TikTokMonitorPage').then(page => page.mountMonitor());
} else {
  let checking = false;
  async function check() {
    if (checking) return;
    const previous = document.getElementById('kpos-tiktok-monitor-link');
    if (!location.hash.startsWith('#/tools')) { previous?.remove(); return; }
    if (previous || !http.getToken()) return;
    checking = true;
    try {
      const result = await http.get<{ user: { workspace?: string; workspaces?: unknown[] } }>('/me');
      // The backend is authoritative for scope; only show a link after a permitted read.
      if (result.user) {
        await http.get('/tools/tiktok-monitor');
        if (!location.hash.startsWith('#/tools') || document.getElementById('kpos-tiktok-monitor-link')) return;
        const link = document.createElement('a');
        link.id = 'kpos-tiktok-monitor-link'; link.className = 'btn soft';
        link.href = '/api/mobile/v1/tools/tiktok-monitor/page?v=oneclick-20261121'; link.textContent = 'TikTok 自动采集';
        link.style.cssText = 'position:fixed;right:20px;bottom:24px;z-index:40;box-shadow:0 2px 12px #0002';
        document.body.append(link);
      }
    } catch { /* No link for signed-out users or workspaces without the feature. */ }
    finally { checking = false; }
  }
  window.addEventListener('hashchange', () => void check());
  window.addEventListener('storage', () => void check());
  void check();
}
