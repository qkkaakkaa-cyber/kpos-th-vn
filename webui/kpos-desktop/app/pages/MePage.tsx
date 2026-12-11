import { useState } from 'react';
import { tr } from "../locale";
// 我的：工号、角色、工作区、今天的额度、退出
import { Icon } from '../../shared/icons';
import { useAsync } from '../../shared/ui';
import { api, LIVE } from '../api';
import { http } from '../live';
import { ApiError } from '../../shared/http';
import { publicVoiceName, useProductionOptions } from '../components';
import { logout, WorkspaceSwitch } from '../layout/Shell';
import { useSession } from '../session';
import { CreativeStyleSetting } from '../ScriptStyle';

import { LanguageSwitch } from '../LanguageSwitch';

type DouyinBindingStatus = { configured: boolean; account_name: string | null; can_publish: boolean };

function PersonalDouyinBinding() {
  const path = '/douyin/binding';
  const status = useAsync(() => http.get<DouyinBindingStatus>(path).catch(error => {
    if (error instanceof ApiError && error.status === 403) return null;
    throw error;
  }), []);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  if (!status.data && !status.error) return null;
  const account = status.data;

  async function change(remove: boolean) {
    if (busy) return;
    if (remove && !window.confirm('解除当前 KPOS 账号的抖音绑定？')) return;
    setBusy(true);
    setNotice('');
    try {
      if (remove) {
        await http.del(path);
        status.reload();
      } else {
        const { url } = await http.post<{ url: string }>(path);
        window.location.assign(url);
      }
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '暂时无法更新抖音绑定。');
    } finally { setBusy(false); }
  }

  return <section className="card pad col">
    <h2 className="h2">我的抖音账号</h2>
    {status.error && <small role="status">暂时无法读取绑定状态。 <button onClick={status.reload}>重试</button></small>}
    {account && <small role="status">{!account.configured ? '当前工作区尚未启用扫码授权。' : account.account_name
      ? '已绑定「' + account.account_name + '」 · ' + (account.can_publish ? '可投稿' : '尚无后台发布授权')
      : '请使用你要发布的抖音账号扫码。'}</small>}
    {account?.configured && <div className="row wrap">
      <button className="btn" type="button" disabled={busy} onClick={() => void change(false)}>
        {account.account_name ? '更换抖音账号' : '扫码绑定抖音'}
      </button>
      {account.account_name && <button className="btn ghost" type="button" disabled={busy}
        onClick={() => void change(true)}>解除绑定</button>}
    </div>}
    {notice && <small role="alert">{notice}</small>}
  </section>;
}

export function MePage() {
  const { me, setMe, queue } = useSession();
  const prefs = useAsync(() => api.prefs(), []);
  const options = useProductionOptions();
  if (!me) return null;
  const q = (k: 'quick' | 'deep') => !queue ? '—' : queue.quota[k].limit === null ? `${queue.quota[k].used} 条 · 不限` : `${queue.quota[k].used} / ${queue.quota[k].limit} 条`;
  return (
    <>
      <header className="top"><h1>{tr("我的")}</h1><div className="right"><WorkspaceSwitch /></div></header>
      <div className="center"><div className="inner" style={{ maxWidth: 720 }}>
        <section className="card pad row" style={{ gap: 16 }}>
          <span className="av" style={{ width: 52, height: 52, fontSize: 20 }}>{me.name.slice(0, 1)}</span>
          <span className="col grow" style={{ gap: 2 }}><b style={{ fontSize: 18 }}>{me.name}</b><span className="muted">{tr(me.roleName)}{tr("· 工号") + " "}{me.codeMask} · {tr(me.workspace.name)}</span></span>
          <button className="btn ghost" onClick={() => logout(setMe)}><Icon name="logout" size={16} />{tr("退出登录")}</button>
        </section>
        {LIVE && (me.workspace.id === 'th' || me.workspace.id === 'vn') &&
          <PersonalDouyinBinding key={me.workspace.id + ':' + me.codeMask} />}
        <section className="card pad col" style={{ gap: 10 }}><span className="h2">{tr("界面语言")}</span><LanguageSwitch /><small className="muted">{tr("语言跟随工号，成片仍使用中文口播和字幕。")}</small></section>
        <CreativeStyleSetting key={me.workspace.id} />
        <section className="card pad col" style={{ gap: 10 }}>
          <span className="h2">{tr("今天的额度")}</span>
          <div className="kv"><span>{tr("快讯")}</span><span className="num">{q('quick')}</span><span>{tr("深度解析")}</span><span className="num">{q('deep')}</span><span>{tr("同时在做")}</span><span className="num">{tr("最多") + " "}{queue?.limit ?? 5}{tr("条（剪辑中 + 排队）")}</span></div>
          <span className="small muted">{tr("额度不够找主编；额度每天 0 点重置。")}</span>
        </section>
        <section className="card pad col" style={{ gap: 10 }}>
          <span className="h2">{tr("能用的工作区")}</span>
          <div className="row wrap">{me.workspaces.map(w => <span key={w.id} className={'chip ' + (w.id === me.workspace.id ? 'c-p' : 'c-g')}>{w.short} · {tr(w.name)}</span>)}</div>
          <span className="small muted">{tr("要负责别的国家，找管理员在后台给你的工号加工作区。")}</span>
        </section>
        {prefs.data && <section className="card pad col" style={{ gap: 10 }}>
          <span className="h2">{tr("记住的制作选项")}</span>
          <div className="kv"><span>{tr("配音")}</span><span>{LIVE ? publicVoiceName(options?.voices.find(v => v.id === prefs.data!.voice)?.name) : prefs.data.voice}{tr("· 语速") + " "}{prefs.data.speed.toFixed(2)}{tr("· 音量") + " "}{prefs.data.voiceVol}%</span><span>{tr("背景音乐")}</span><span>{LIVE ? options?.music.find(m => m.id === prefs.data!.music)?.name || tr("默认配乐") : prefs.data.music}{tr("· 音量") + " "}{prefs.data.musicVol}%</span><span>{tr("快讯长度")}</span><span>{prefs.data.length}{tr("秒")}</span></div>
          <span className="small muted">{tr("在工作台的「制作选项」里改，改了下次默认。")}</span>
        </section>}
        <div className="note">{tr("工号就是登录凭证。不用的时候点「退出登录」，尤其是公用电脑。")}</div>
      </div></div>
    </>
  );
}
