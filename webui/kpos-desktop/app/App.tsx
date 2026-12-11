import { tr } from "./locale";
import { useEffect, type ReactNode } from 'react';
import { go, match, useRoute } from '../shared/router';
import { ToastHost } from '../shared/ui';
import { Shell } from './layout/Shell';
import { SessionProvider, useSession } from './session';
import { Login } from './pages/Login';
import { Intro } from './pages/Intro';
import { News } from './pages/News';
import { Workbench } from './pages/Workbench';
import { Progress } from './pages/Progress';
import { DeepReview } from './pages/DeepReview';
import { Jobs } from './pages/Jobs';
import { Wechat } from './pages/Wechat';
import { WebWorkflow } from './pages/WebWorkflow';
import { Upload } from './pages/Upload';
import { EditorTools } from './pages/EditorTools';
import { Brain } from './pages/Brain';
import { Works } from './pages/Works';
import { Tuwen } from './pages/Tuwen';
import { can } from './api';
import { MePage } from './pages/MePage';

export function App() {
  return <ToastHost><SessionProvider><Routes /></SessionProvider></ToastHost>;
}

function Routes() {
  const { path, query } = useRoute();
  const { me, ready, capabilitiesReady, retryCapabilities, brain, tools, works, webWorkflow } = useSession();

  useEffect(() => {
    const currentPath = window.location.hash.slice(1).split('?')[0] || '/';
    if (!ready || path !== currentPath) return;
    if (!me && path !== '/' && path !== '/login') go('/login');
    if (me && (path === '/login' || path === '/')) go('/news');
    if (me && path === '/smart') window.location.replace('#/news');
  }, [ready, me, path]);

  if (!ready) return null;
  if (!me && path === '/') return <Intro section={query.get('section')} />;
  if (!me || path === '/login') return <Login />;

  let p: Record<string, string> | null;
  let page: ReactNode;
  let nav = 'news';
  if ((p = match('/work/:id', path))) {
    if (query.get('fromTuwen') === '1') nav = 'tuwen';
    const from = new URLSearchParams({tab: query.get('fromTab') || 'recommend', page: query.get('fromPage') || '1', hours: query.get('fromHours') || '24'});
    const fromBrain = query.get('fromBrain');
    const tool = query.get('tool');
    const fromResearch = query.get('fromResearch') === '1';
    const selectedKind = query.get('kind');
    page = <Workbench id={p.id} mode={query.get('mode') === 'text' ? 'text' : 'video'} kind={selectedKind === 'deep' || selectedKind === 'brief' ? selectedKind : 'quick'} fromResearch={fromResearch}
      tool={tool === 'story' || tool === 'images' ? tool : 'copy'}
      returnTo={query.get('fromTuwen') === '1' ? '/tuwen?' + new URLSearchParams({ category: query.get('category') || 'huaren', hours: query.get('hours') || '24' }) : fromResearch ? '/tools?tool=find' : fromBrain && /^\d+$/.test(fromBrain) ? `/brain/${fromBrain}` : '/news?' + from} />;
  }
  else if ((p = match('/progress/:id', path))) { page = <Progress id={p.id} />; nav = 'jobs'; }
  else if ((p = match('/review/:id', path))) { page = <DeepReview id={p.id} />; nav = 'jobs'; }
  else if (path === '/jobs' || (p = match('/jobs/:id', path))) { page = <Jobs selected={p?.id} filter={(query.get('f') as any) || 'all'} />; nav = 'jobs'; }
  else if (path === '/tools' || path === '/brain' || match('/brain/:id', path)) {
    nav = path === '/tools' ? 'tools' : 'brain';
    const allowed = nav === 'tools' ? tools : brain;
    page = allowed ? (nav === 'tools' ? <EditorTools /> : <Brain id={match('/brain/:id', path)?.id} />)
      : <><header className="top"><h1>{nav === 'tools' ? tr("工具") : tr("新闻大脑")}</h1></header><div className="editorial-status" role={capabilitiesReady ? 'alert' : 'status'}>
        {capabilitiesReady ? <>{tr("暂时无法打开这个功能。") + " "}{me.workspace.id === 'th' && <button className="btn soft" onClick={retryCapabilities}>{tr("重试")}</button>}</> : tr("正在连接泰国工作区…")}
      </div></>;
  }
  else if (path === '/tuwen' || path === '/works') {
    nav = path === '/tuwen' ? 'tuwen' : 'works';
    const enabled = nav === 'tuwen' ? can('tuwen') : works;
    page = enabled ? (nav === 'tuwen' ? <Tuwen /> : <Works />)
      : <div className="pad" role="status">{tr(capabilitiesReady ? '当前工作区未开通该功能。' : '正在读取工作区设置…')}</div>;
  }
  else if (path === '/web-workflow') {
    nav = 'web-workflow';
    const eventId = query.get('event') || '';
    page = webWorkflow ? <WebWorkflow key={eventId} eventId={eventId} runId={query.get('run') || ''} />
      : <><header className="top"><h1>{tr('Web 工作流')}</h1></header>
        <div className="editorial-status" role="status">{tr(capabilitiesReady ? '当前工作区未开通该功能。' : '正在读取工作区设置…')}</div></>;
  }
  else if (path === '/wechat') { page = <Wechat />; nav = 'wechat'; }
  else if (path === '/upload') { page = <Upload />; nav = 'upload'; }
  else if (path === '/me') { page = <MePage />; nav = 'me'; }
  else {
    const selectedTab = query.get('tab');
    const tab = selectedTab === 'latest' || selectedTab === 'huaren' || selectedTab === 'society'
      || selectedTab === 'entertainment' || selectedTab === 'deep'
      || (selectedTab === 'industry-investment' && me?.workspace.id === 'th') ? selectedTab : 'recommend';
    page = <News tab={tab} page={Math.max(1, Number(query.get('page')) || 1)} hours={query.get('hours') === '3' ? 3 : 24} />;
  }

  return <Shell nav={nav}>{page}</Shell>;
}
