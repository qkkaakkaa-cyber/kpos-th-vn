import { tr } from "../locale";
// 左侧菜单 + 进行中的任务卡片；顶栏右边的工作区切换
import { useRef, useState, type ReactNode } from 'react';
import { Icon, KMark } from '../../shared/icons';
import { go, Link, useRoute } from '../../shared/router';
import { KIND, useToast } from '../../shared/ui';
import { api, can, http } from '../api';
import { TRIAL } from '../live';
import { useSession } from '../session';

const NAV = [
  { k: 'news', icon: 'news', label: '新闻', to: '/news' },
  { k: 'wechat', icon: 'wechat', label: '公众号剪辑', to: '/wechat' },
  { k: 'upload', icon: 'upload', label: '手工剪辑', to: '/upload' },
  { k: 'jobs', icon: 'list', label: '生成记录', to: '/jobs' },
  { k: 'me', icon: 'user', label: '我的', to: '/me' },
];

export function Shell({ nav, children }: { nav: string; children: ReactNode }) {
  const { me, queue, brain, tools, works, webWorkflow } = useSession();
  const { query } = useRoute();
  const activeTool = query.get('tool') || 'download';
  const toolLinks = [
    { k: 'download', icon: 'dl', label: '下载素材' },
    ...(brain ? [{ k: 'find', icon: 'search', label: '找素材' }] : []),
    { k: 'oneclick', icon: 'film', label: '一键剪辑' },
    { k: 'script', icon: 'mic', label: '提取口播' },
    { k: 'restyle', icon: 'pen', label: '改写风格' },
  ];
  const links = [
    NAV[0],
    ...(brain ? [{ k: 'brain', icon: 'news', label: '新闻大脑', to: '/brain' }] : []),
    ...(tools ? [{ k: 'tools', icon: 'pen', label: '工具', to: '/tools' }] : []),
    ...(can('tuwen') ? [{ k: 'tuwen', icon: 'image', label: '图文', to: '/tuwen' }] : []),
    ...(works ? [{ k: 'works', icon: 'film', label: '作品', to: '/works' }] : []),
    NAV[1],
    ...(webWorkflow ? [{ k: 'web-workflow', icon: 'film', label: 'Web 工作流', to: '/web-workflow' }] : []),
    ...NAV.slice(2),
  ];
  const mobileMenu = useRef<HTMLDetailsElement>(null);
  const mainLinks = ['news', 'tuwen', 'works', 'jobs', 'me'];
  const mobilePrimary = links.filter(link => mainLinks.includes(link.k));
  const mobileMore = links.filter(link => !mainLinks.includes(link.k));
  const activeN = queue ? queue.running.length + queue.queued.length : 0;
  const q = (v: { used: number; limit: number | null }) => v.limit === null ? `${v.used}/${tr("不限")}` : `${v.used}/${v.limit}`;
  return (
    <div className="app employee-shell">
      <aside className="side" aria-label={tr("主菜单")}>
        <div className="brand"><KMark /><span>KPOS<small>{tr("中文社传媒 · 剪辑工作台")}</small></span></div>
        {links.map(n => (
          n.k !== 'tools' && <Link key={n.k} to={n.to} className={'nav' + (nav === n.k ? ' on' : '')}>
            <Icon name={n.icon} />{tr(n.label)}{n.k === 'jobs' && activeN > 0 && <span className="badge">{activeN}</span>}
          </Link>
        ))}
        {tools && <><div className="editorial-nav-group">{tr("工具")}</div>{toolLinks.map(item =>
          <Link key={item.k} to={`/tools?tool=${item.k}`} className={`nav${nav === 'tools' && activeTool === item.k ? ' on' : ''}`}><Icon name={item.icon} />{tr(item.label)}</Link>
        )}</>}
        {queue && (
          <Link to="/jobs?f=active" className="col" style={{ marginTop: 'auto', padding: 12, borderRadius: 12, background: 'var(--bg)', gap: 8, textDecoration: 'none', color: 'inherit' }}>
            <span className="small row" style={{ fontWeight: 700, gap: 6 }}>
              <span className="dot" style={{ background: activeN ? 'var(--m)' : 'var(--muted)' }} />
              {activeN ? `${tr("进行中")} ${activeN} ${tr("条")}` : tr("没有在做的")}
              <span className="muted" style={{ marginLeft: 'auto', fontWeight: 600 }}>{tr("上限") + " "}{queue.limit}{tr("条")}</span>
            </span>
            {[...queue.running, ...queue.queued].map(j => (
              <span key={j.id} className="col" style={{ gap: 3 }}>
                <span className="row" style={{ gap: 6 }}>
                  <span className="small grow ell sb">{j.title}</span>
                  {j.status === 'running'
                    ? <span className="small num b" style={{ color: 'var(--m-deep)' }}>{j.progress}%</span>
                    : <span className="small num muted b">#{j.pos}</span>}
                </span>
                <span style={{ fontSize: 11, lineHeight: '14px' }} className="muted">{KIND[j.kind] === '深度解析' ? tr("深度") : tr(KIND[j.kind])} · {tr(j.stage)}</span>
                {j.status === 'running' && <span className="bar" style={{ height: 4 }}><i style={{ width: j.progress + '%', background: 'var(--m)' }} /></span>}
              </span>
            ))}
            <span className="small muted">{tr("今天额度：快讯") + " "}{q(queue.quota.quick)}{tr("· 深度") + " "}{q(queue.quota.deep)}</span>
          </Link>
        )}
        <a href="/app-updates" className="nav"><Icon name="list" />{tr('App 更新记录')}</a>
        <div className="who" style={{ padding: '12px 8px 0', marginTop: queue ? 0 : 'auto' }}>
          <span className="av">{me?.name.slice(0, 1)}</span>
          <span className="col" style={{ gap: 0, lineHeight: '18px' }}>{me?.name}<span className="small muted">{tr(me?.roleName)} · {me?.codeMask}</span></span>
        </div>
      </aside>
      <div className="main">{TRIAL && <p className="small" style={{ padding: "8px 20px", margin: 0, background: "var(--bg)" }}>{tr("泰国试用：事件和工具走试用服务，提交剪辑仍进入正式队列。")}</p>}{children}</div>
      <nav className="mobile-nav" aria-label={tr("底部主菜单")} style={{ gridTemplateColumns: `repeat(${mobilePrimary.length + 1}, minmax(0, 1fr))` }}>
        {mobilePrimary.map(n => <Link key={n.k} to={n.to} className={nav === n.k ? 'on' : ''}>
          <Icon name={n.icon} size={19} /><span>{tr(n.label)}</span>{n.k === 'jobs' && activeN > 0 && <small>{activeN}</small>}
        </Link>)}
        <details ref={mobileMenu} className="mobile-nav-more">
          <summary className={mobileMore.some(item => item.k === nav) ? 'on' : ''}><Icon name="list" size={19} />{tr('更多')}</summary>
          <div className="card mobile-nav-menu" onClick={event => {
            if ((event.target as Element).closest('a') && mobileMenu.current) mobileMenu.current.open = false;
          }}>
            {mobileMore.map(n => <Link key={n.k} to={n.to} className={nav === n.k ? 'on' : ''}><Icon name={n.icon} size={17} />{tr(n.label)}</Link>)}
            <a href="/app-updates"><Icon name="list" size={17} />{tr('App 更新记录')}</a>
          </div>
        </details>
      </nav>
    </div>
  );
}

/** 顶栏右边：工作区切换（只有一个工作区时只显示名字） */
export function WorkspaceSwitch() {
  const { me, setMe, refreshQueue } = useSession();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  if (!me) return null;
  const many = me.workspaces.length > 1;
  return (
    <span style={{ position: 'relative' }}>
      <button className="field" style={{ fontWeight: 600, cursor: many ? 'pointer' : 'default' }} aria-label={tr("切换工作区")} aria-expanded={open}
        onClick={() => many && setOpen(!open)}>
        <span className="dot" style={{ background: 'var(--p)' }} />{tr(me.workspace.name)}{many && <Icon name="down" size={14} color="#9AA2A8" />}
      </button>
      {open && (
        <span className="card col" style={{ position: 'absolute', right: 0, top: 44, zIndex: 20, padding: 6, gap: 2, minWidth: 180, boxShadow: '0 10px 30px rgba(38,40,51,.12)' }}>
          {me.workspaces.map(w => (
            <button key={w.id} className={'nav' + (w.id === me.workspace.id ? ' on' : '')} onClick={async () => {
              setOpen(false);
              if (w.id === me.workspace.id) return;
              try { setMe(await api.switchWorkspace(w.id)); refreshQueue(); toast('已切到' + w.name); go('/news'); } catch (e: any) { toast(e.message); }
            }}><span className="chip c-p">{w.short}</span>{tr(w.name)}</button>
          ))}
        </span>
      )}
    </span>
  );
}

export function logout(setMe: (m: null) => void) {
  api.logout().catch(() => {}).finally(() => { http.setToken(null); setMe(null); go('/login'); });
}
