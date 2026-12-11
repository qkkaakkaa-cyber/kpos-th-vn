import { tr } from "./locale";
import { Link } from '../shared/router';

export function ProductionSources({ active, selectFiles, disabled }: {
  active: 'upload' | 'news'; selectFiles?: () => void; disabled?: boolean;
}) {
  return <nav className="row wrap" aria-label={tr("制作来源")}>
    {selectFiles
      ? <button type="button" className="btn" onClick={selectFiles} disabled={disabled}>{tr("上传视频 / 图片")}</button>
      : <Link to="/upload" className={`btn ${active === 'upload' ? '' : 'ghost'}`} aria-current={active === 'upload' ? 'page' : undefined}>{tr("上传视频 / 图片")}</Link>}
    <Link to="/news" className={`btn ${active === 'news' ? '' : 'ghost'}`} aria-current={active === 'news' ? 'page' : undefined}>{tr("选新闻")}</Link>
  </nav>;
}
