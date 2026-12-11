import { tr } from "../locale";
// 生成中：进度、三个阶段、口播文案。深度解析写好稿子后停下来等确认
import { useEffect, useState } from 'react';
import { Icon } from '../../shared/icons';
import { go, Link } from '../../shared/router';
import { ErrorBox, KIND, Loading, Modal, useAsync, useInterval, useToast } from '../../shared/ui';
import { ConfirmRerender } from '../components';
import { api, LIVE } from '../api';
import type { AuthorDraft } from '../types';
import { useSession } from '../session';

const PHASES = ['查资料、写文案', '配音、找画面', '剪辑、导出'];

export function Progress({ id }: { id: string }) {
  const toast = useToast();
  const { refreshQueue } = useSession();
  const { data: j, error, loading, reload, setData } = useAsync(() => api.job(id), [id]);
  const [retry, setRetry] = useState(false);
  const [ask, setAsk] = useState(false);
  const live = !!j && ['queued', 'running'].includes(j.status);
  useInterval(() => api.job(id).then(setData).catch(() => {}), live ? 3000 : null);

  async function cancel() {
    setAsk(false);
    try { setData(await api.cancel(id)); refreshQueue(); toast('已终止'); } catch (e: any) { toast(e.message); }
  }
  async function confirm() {
    try { setData(await api.confirm(id)); refreshQueue(); toast('开始配音和剪辑'); } catch (e: any) { toast(e.message); }
  }

  return (
    <>
      {retry && j && <ConfirmRerender job={j} onClose={() => setRetry(false)}
        onConfirm={async (settings) => {
          const next = await api.retry(j.id, settings);
          refreshQueue();
          go('/progress/' + next.id);
        }} />}
      <header className="top"><Link to="/jobs" className="back"><Icon name="left" />{tr("生成记录")}</Link></header>
      {loading ? <Loading /> : error ? <div className="body"><ErrorBox error={error} retry={reload} /></div> : (
        <div className="center"><div className="inner" style={{ maxWidth: 760, gap: 20 }}>
          <div className="col" style={{ gap: 8 }}>
            <span className={'chip ' + (j!.kind === 'deep' ? 'c-p' : 'c-g')} style={{ alignSelf: 'flex-start' }}>{tr(KIND[j!.kind])}</span>
            <h2 style={{ margin: 0, fontSize: 24, lineHeight: '33px', fontWeight: 700 }}>{j!.title}</h2>
          </div>

          <section className="card col" style={{ padding: 24, gap: 20 }}>
            {j!.status === 'queued' && <div className="row" style={{ alignItems: 'baseline', gap: 12 }}><span style={{ fontSize: 32, fontWeight: 700 }}>{tr("排第") + " "}{j!.queuePos}{tr("位")}</span><span className="muted">{tr(j!.eta)}</span></div>}
            {(j!.status === 'running' || j!.status === 'review') && <div className="row" style={{ alignItems: 'baseline', gap: 12 }}><span className="num" style={{ fontSize: 40, lineHeight: '48px', fontWeight: 700 }}>{j!.progress}%</span><span className="muted">{j!.status === 'review' ? tr(j!.authorDraft?.confirmed ? "已确认，待生成视频" : "稿子写好了，等你确认") : tr(j!.eta)}</span></div>}
            {j!.status === 'done' && <div className="row" style={{ gap: 10 }}><span className="chip c-m" style={{ fontSize: 13, padding: '3px 10px' }}><Icon name="check" size={12} sw={3} />{tr("做好了")}</span><Link to={'/jobs/' + j!.id} className="btn">{tr("去下载和发布")}</Link></div>}
            {(j!.status === 'failed' || j!.status === 'cancelled') && <div className="row" style={{ gap: 10 }}><span className={'chip ' + (j!.status === 'failed' ? 'c-r' : 'c-g')}>{j!.status === 'failed' ? tr("失败") : tr("已终止")}</span><span className="muted">{tr(j!.failReason)}</span>
              <button className="btn" style={{ marginLeft: 'auto' }} onClick={() => setRetry(true)}>{tr("重新生成")}</button></div>}

            <div className="row" style={{ gap: 12, alignItems: 'flex-start' }}>
              {PHASES.map((t, i) => {
                const st = j!.status === 'done' || i < j!.phase ? 'done' : i === j!.phase && j!.status === 'running' ? 'now' : j!.status === 'review' && i === 0 ? 'done' : 'todo';
                return (
                  <div key={t} className="col grow" style={{ gap: 8 }}>
                    <div style={{ height: 6, borderRadius: 9999, background: st === 'done' ? 'var(--m)' : st === 'now' ? 'var(--p)' : 'var(--line)' }} />
                    <span style={{ fontSize: 14, fontWeight: st === 'now' ? 700 : 600, color: st === 'todo' ? 'var(--muted)' : 'var(--ink)' }}>{tr(t)}</span>
                    <span className="small muted">{st === 'done' ? tr("完成") : st === 'now' ? tr(j!.stage) : ''}</span>
                  </div>
                );
              })}
            </div>
            {j!.status === 'review' && j!.authorDraft && (
              <AuthorReview key={j!.id} draft={j!.authorDraft} onConfirm={(title, script) => api.confirmAuthor(id, title, script).then(setData)}
                onGenerate={() => api.generateAuthor(id).then(next => { setData(next); refreshQueue(); })} />
            )}
            {j!.status === 'review' && !j!.authorDraft && !LIVE && (
              <div className="tip row wrap" style={{ gap: 10 }}>
                <span className="grow">{tr("资料查完、稿子写好了。改完点「确认出片」才开始配音和剪辑。")}</span>
                <Link to={'/review/' + j!.id} className="btn ghost">{tr("打开深度稿修改")}</Link>
                <button className="btn" onClick={confirm}>{tr("不改了，直接出片")}</button>
              </div>
            )}
            {live && <span className="small muted">{tr("可以关掉这个页面，做好了在「生成记录」里看。")}</span>}
          </section>

          {j!.script && j!.phase > 0 && (
            <section className="card" style={{ overflow: 'hidden' }}>
              <div className="row" style={{ padding: '16px 20px', borderBottom: '1px solid var(--line2)' }}>
                <Icon name="doc" color="#6A55A0" /><span className="h2">{tr("口播文案")}</span><span className="small muted">{tr("已经写好")}</span>
                {j!.kind === 'deep' && !LIVE && <Link to={'/review/' + j!.id} className="btn ghost sm" style={{ marginLeft: 'auto' }}>{tr("打开深度稿")}</Link>}
              </div>
              <div className="col" style={{ padding: '16px 20px', gap: 10, fontSize: 15, lineHeight: '26px' }}>
                {j!.script.map((p, i) => <p key={i} className={i ? 'muted' : ''} style={{ margin: 0 }}>{p}</p>)}
              </div>
            </section>
          )}
          {(live || (j!.status === 'review' && !LIVE)) && <button className="btn warn" style={{ alignSelf: 'center' }} onClick={() => setAsk(true)}>{tr("不做了")}</button>}
        </div></div>
      )}
      {ask && <Modal title={tr("不做这条了？")} onClose={() => setAsk(false)} actions={<><button className="btn ghost" onClick={() => setAsk(false)}>{tr("继续做")}</button><button className="btn" style={{ background: 'var(--r)' }} onClick={cancel}>{tr("不做了")}</button></>}>
        <span className="muted">{tr("已经查到的资料不会保留，今天的额度不退回。")}</span>
      </Modal>}
    </>
  );
}


function AuthorReview({ draft, onConfirm, onGenerate }: {
  draft: AuthorDraft;
  onConfirm: (title: string, script: string) => Promise<void>;
  onGenerate: () => Promise<void>;
}) {
  const [title, setTitle] = useState(draft.title);
  const [script, setScript] = useState(draft.script);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  useEffect(() => { setTitle(draft.title); setScript(draft.script); }, [draft.title, draft.script, draft.confirmed]);
  const confirmed = draft.confirmed && title === draft.title && script === draft.script;
  async function advance() {
    setBusy(true);
    try {
      if (confirmed) await onGenerate();
      else await onConfirm(title.trim(), script.trim());
    } catch (error) {
      toast(error instanceof Error ? error.message : tr('操作失败'));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="col" style={{ gap: 12 }}>
      {draft.notes.length > 0 && <div className="tip"><strong>{tr('审核提示')}</strong>
        <ul>{draft.notes.map(note => <li key={note}>{note}</li>)}</ul></div>}
      <label className="col" style={{ gap: 4 }}>{tr('标题')}
        <input className="input" value={title} maxLength={100} disabled={busy} onChange={e => setTitle(e.target.value)} />
      </label>
      <label className="col" style={{ gap: 4 }}>{tr('口播文案')}
        <textarea className="input" rows={8} maxLength={1100} value={script} disabled={busy} onChange={e => setScript(e.target.value)} />
      </label>
      <button className="btn" onClick={advance} disabled={busy || !title.trim() || script.trim().length < 10}>
        {tr(confirmed ? '生成视频' : '确认稿件')}
      </button>
    </section>
  );
}
