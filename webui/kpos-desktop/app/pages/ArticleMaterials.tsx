import { useRef, useState } from 'react';
import { Icon } from '../../shared/icons';
import { tr } from '../locale';
import './ArticleMaterials.css';

export function ArticleMaterials({ keywords }: { keywords: string[] }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [editedQuery, setEditedQuery] = useState<string>();
  const suggestions = [...new Set(keywords.map(word => word.trim()).filter(Boolean))].slice(0, 3);
  const query = editedQuery ?? suggestions[0] ?? '';
  const term = query.trim();
  const selected = suggestions.indexOf(term);
  const next = selected < 0 ? suggestions[0]
    : suggestions.length > 1 ? suggestions[(selected + 1) % suggestions.length] : undefined;

  return <>
    <button className="btn soft sm" type="button" onClick={() => dialog.current?.showModal()}>
      <Icon name="search" size={16} />{tr('文章素材')}
    </button>
    <dialog ref={dialog} className="article-media-dialog" aria-labelledby="article-media-title">
      <header className="article-media-header">
        <h2 id="article-media-title">{tr('文章素材')}</h2>
        <form method="dialog"><button className="btn ghost sm" type="submit">{tr('关闭')}</button></form>
      </header>
      <div className="article-media-content">
        <div className="article-media-form">
          <input className="in" type="search" maxLength={600} value={query} aria-label={tr('素材搜索关键词')}
            placeholder={tr('搜索关键词')} onChange={event => setEditedQuery(event.target.value)} />
          <button className="btn ghost" type="button" disabled={!next}
            onClick={() => { if (next) setEditedQuery(next); }}>{tr('换个词')}</button>
        </div>
        {term && <div className="row wrap article-media-actions">
          <a className="btn soft" href={`https://www.facebook.com/search/videos/?${new URLSearchParams({ q: term })}`}
            target="_blank" rel="noopener noreferrer">{tr('搜索 Facebook')}</a>
          <a className="btn soft" href={`https://www.youtube.com/results?${new URLSearchParams({ search_query: term })}`}
            target="_blank" rel="noopener noreferrer">{tr('搜索 YouTube')}</a>
        </div>}
        {!!suggestions.length && <div className="row wrap article-media-actions" role="group" aria-label={tr('搜索关键词')}>
          {suggestions.map(keyword => <button key={keyword} className={`btn sm ${keyword === term ? 'soft' : 'ghost'}`}
            type="button" aria-pressed={keyword === term} onClick={() => setEditedQuery(keyword)}>{keyword}</button>)}
        </div>}
      </div>
    </dialog>
  </>;
}
