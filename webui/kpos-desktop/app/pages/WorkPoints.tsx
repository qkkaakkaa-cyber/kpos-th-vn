import { useState, type ReactNode } from 'react';
import { useRoute } from '../../shared/router';
import { ErrorBox, Loading, Modal, useAsync } from '../../shared/ui';
import { http } from '../live';
import { useSession } from '../session';

type Points = {
  tier: string; tier_label: string; fresh_label: string;
  amount: number; base: number; bonus: number;
};
type Activity = Points & { id: string; title: string; day: string; score: number | null; outlet: string; news_at: string | null };
type PointsSummary = {
  earned_total: number;
  balance?: number; spent_total?: number;
  generation_events?: {id: string; title: string; reason: string; delta: number; at: number}[];
  today: { count: number; amount: number; left: number };
  month: { key: string; count: number; amount: number; bonus: number };
  works: Activity[];
  review: Activity[];
};
type PointsRules = { sections: { title: string; items: string[] }[] };
type Pending = Pick<Activity, 'id' | 'title' | 'day' | 'outlet' | 'news_at' | 'base'> & { name: string; event: string };
type Overview = { staff: { name: string; earned_total: number; balance?: number }[]; review: Pending[] };
type Decision = 'normal' | 'morning' | 'old';

const uploadHref = '#/works';
const pointsHref = uploadHref + '?points=mine';
const rulesHref = uploadHref + '?points=rules';
const reviewHref = uploadHref + '?points=review';
const pointsPath = '/works/pay';

export function WorkPointsRoute({ children }: { children: ReactNode }) {
  const { me } = useSession();
  const { query } = useRoute();
  const page = query.get('points');
  if (me?.workspace.id === 'th') {
    if (page === 'rules') return <WorkRulesPage />;
    if (page === 'mine') return <WorkPointsPage />;
    if (page === 'review' && me.role === 'admin') return <WorkPointsReviewPage />;
  }
  return <>{children}</>;
}

export function WorkUploadPoints({ revision }: { revision: number }) {
  const { me } = useSession();
  if (me?.workspace.id !== 'th') return null;
  return <WorkUploadPointsSummary revision={revision} admin={me.role === 'admin'} />;
}

function WorkUploadPointsSummary({ revision, admin }: { revision: number; admin: boolean }) {
  const summary = useAsync(() => http.get<PointsSummary>(pointsPath, { timeoutMs: 20_000 }), [revision]);
  const today = summary.data?.today;
  return <section className="col" aria-label="我的积分">
    <div className="row wrap">
      <a className="btn soft" href={pointsHref}>我的积分</a>
      <a className="btn ghost" href={rulesHref}>积分规则</a>
      {admin && <a className="btn ghost" href={reviewHref}>积分审核</a>}
    </div>
    {summary.error ? <ErrorBox error={summary.error} retry={summary.reload} /> : today
      ? <span><strong>当前 {summary.data!.balance ?? summary.data!.earned_total} 积分</strong> · 今日 {today.amount} 积分 · 还可提交 {today.left} 条</span>
      : <small role="status">正在加载积分…</small>}
  </section>;
}

function PointsPage({ title, children, rules = false }: { title: string; children: ReactNode; rules?: boolean }) {
  return <>
    <header className="top"><h1>{title}</h1><a className="btn ghost" href={uploadHref}>返回上传作品</a></header>
    <div className="center"><div className="inner">
      {rules && <a className="btn soft" href={rulesHref}>积分规则</a>}
      {children}
    </div></div>
  </>;
}

function WorkRulesPage() {
  const rules = useAsync(() => http.get<PointsRules>(pointsPath + '/rules'));
  return <PointsPage title="作品积分规则">
    {rules.error ? <ErrorBox error={rules.error} retry={rules.reload} /> : !rules.data ? <Loading rows={3} /> :
      rules.data.sections.map(section => <section className="card pad col" key={section.title}>
        <h2>{section.title}</h2>
        <ul>{section.items.map(line => <li key={line}>{line}</li>)}</ul>
      </section>)}
  </PointsPage>;
}

export function WorkPointsLabel({ points }: { points: Points }) {
  if (points.tier === 'review') return <span>待人工审核 · 基础 {points.base} 积分</span>;
  if (points.tier === 'old') return <span>人工确认旧闻 · 0 积分</span>;
  if (points.tier === 'not_adopted') return <span>未采纳 · 0 积分</span>;
  return <span>{points.bonus ? `${points.base} + ${points.bonus} 积分 · ${points.fresh_label}` : `${points.amount} 积分`}</span>;
}

function WorkPointsPage() {
  const account = useAsync(() => http.get<PointsSummary>(pointsPath, { timeoutMs: 20_000 }));
  const summary = account.data;
  return <PointsPage title="我的积分" rules>
    {account.error ? <ErrorBox error={account.error} retry={account.reload} /> : !summary ? <Loading rows={3} /> : <>
      <section className="card pad col">
        <h2>当前 {summary.balance ?? summary.earned_total} 积分</h2>
        <span>作品累计所得 {summary.earned_total} · 剪辑净消耗 {summary.spent_total ?? 0} 积分</span>
        <span>今天提交 {summary.today.count} 条 · 获得 {summary.today.amount} 积分 · 还可提交 {summary.today.left} 条</span>
        <span>{summary.month.key} · {summary.month.count} 条 · {summary.month.amount} 积分（含时效加分 {summary.month.bonus}）</span>
      </section>
      {summary.review.length > 0 && <PointsActivity title="待人工审核" works={summary.review} />}
      <PointsActivity title="最近积分明细" works={summary.works.filter(work => work.tier !== 'review')} />
      <section className="card pad col">
        <h2>剪辑扣分与退回 · 最近100条</h2>
        {(summary.generation_events ?? []).map(event => <div key={event.id} className="col">
          <strong>{event.title}</strong>
          <span>{event.reason} · {event.delta > 0 ? '+' : ''}{event.delta} 积分</span>
          <small className="muted">{new Date(event.at * 1000).toLocaleString('zh-CN', {timeZone: 'Asia/Bangkok'})}（泰国时间）</small>
        </div>)}
      </section>
    </>}
  </PointsPage>;
}

function PointsActivity({ title, works }: { title: string; works: Activity[] }) {
  return <section className="card pad col">
    <h2>{title}</h2>
    {works.length === 0 && <p className="muted">暂无积分明细</p>}
    {works.map(work => <div className="col" key={work.id}>
      <strong>{work.title}</strong>
      <small className="muted">{[work.day, work.score == null ? '' : `评分 ${work.score} / 100`, work.outlet].filter(Boolean).join(' · ')}</small>
      <WorkPointsLabel points={work} />
    </div>)}
  </section>;
}

function WorkPointsReviewPage() {
  const overview = useAsync(() => http.get<Overview>(pointsPath + '/admin'));
  const [busy, setBusy] = useState(false);
  const [confirmOld, setConfirmOld] = useState<Pending>();
  const [error, setError] = useState<Error>();
  async function decide(work: Pending, kind: Decision) {
    setBusy(true);
    setError(undefined);
    try {
      await http.put(pointsPath + '/works/' + encodeURIComponent(work.id) + '/fresh', { kind });
      setConfirmOld(undefined);
      overview.reload();
    } catch (failure) {
      setError(failure instanceof Error ? failure : new Error('审核失败，请重试。'));
    } finally {
      setBusy(false);
    }
  }
  return <PointsPage title="积分审核" rules>
    {error && !confirmOld && <ErrorBox error={error} />}
    {overview.error ? <ErrorBox error={overview.error} retry={overview.reload} /> : !overview.data ? <Loading rows={3} /> : <>
      <section className="card pad col">
        <h2>待人工审核</h2>
        {overview.data.review.length === 0 && <p className="muted">暂无待审核作品</p>}
        {overview.data.review.map(work => <div className="col" key={work.id}>
          <strong>{work.title}</strong>
          <span>{work.name} · {work.day} · 基础 {work.base} 积分</span>
          <small className="muted">{[work.event, work.outlet, work.news_at?.replace('T', ' ')].filter(Boolean).join(' · ')}</small>
          <div className="row wrap">
            <button className="btn soft" disabled={busy || overview.loading} onClick={() => void decide(work, 'normal')}>成立 · 基础积分</button>
            <button className="btn ghost" disabled={busy || overview.loading} onClick={() => void decide(work, 'morning')}>成立 · 早上加分</button>
            <button className="btn ghost" disabled={busy || overview.loading} onClick={() => { setConfirmOld(work); setError(undefined); }}>确认旧闻</button>
          </div>
        </div>)}
      </section>
      <section className="card pad col">
        <h2>员工当前积分</h2>
        {overview.data.staff.map((staff, index) => <span key={index}>{staff.name} · {staff.balance ?? staff.earned_total} 积分</span>)}
      </section>
    </>}
    {confirmOld && <Modal title="确认旧闻" onClose={() => { if (!busy) setConfirmOld(undefined); }} actions={<>
      <button className="btn ghost" disabled={busy} onClick={() => setConfirmOld(undefined)}>取消</button>
      <button className="btn" disabled={busy} onClick={() => void decide(confirmOld, 'old')}>确认</button>
    </>}>
      <p>确认「{confirmOld.title}」为旧闻后，这条作品记 0 积分。</p>
      {error && <ErrorBox error={error} />}
    </Modal>}
  </PointsPage>;
}
