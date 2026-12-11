import { createClient } from '../shared/http';
import './material-search.css';

interface Material {
  id: string;
  kind: 'image' | 'video';
  title: string;
  url: string;
  source: string;
  thumbnail?: string;
}

interface SearchResponse {
  configured: boolean;
  items: Material[];
  remaining_today?: number;
  unavailable?: string[];
}

const base = '/api/mobile/v1';
const rootLink = document.querySelector<HTMLElement>('#sign-in')!;
const form = document.querySelector<HTMLFormElement>('#material-form')!;
const query = document.querySelector<HTMLInputElement>('#material-query')!;
const button = form.querySelector<HTMLButtonElement>('button')!;
const results = document.querySelector<HTMLUListElement>('#material-results')!;
const status = document.querySelector<HTMLParagraphElement>('#material-status')!;
const api = createClient({
  base,
  tokenKey: 'kpos.token',
  onUnauthorized: () => {
    api.setToken(null);
    form.hidden = true;
    rootLink.hidden = false;
    results.replaceChildren();
  },
});

function link(text: string, url: string) {
  const element = document.createElement('a');
  element.textContent = text;
  element.href = url;
  return element;
}

async function saveImage(item: Material, control: HTMLButtonElement) {
  control.disabled = true;
  try {
    const { path } = await api.post<{ path: string }>('/brain/materials/picture', { id: item.id });
    const response = await fetch(base + path, { headers: { Authorization: 'Bearer ' + api.getToken() } });
    if (!response.ok) throw new Error('暂时无法保存原图。');
    const url = URL.createObjectURL(await response.blob());
    const file = link('', url);
    file.download = (item.title.replace(/[\\/:*?"<>|]/g, '_').slice(0, 70) || 'picture') + '.jpg';
    file.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  } catch (error) {
    status.textContent = (error as Error).message;
  } finally {
    control.disabled = false;
  }
}

function renderItem(item: Material) {
  const row = document.createElement('li');
  if (item.thumbnail) {
    const img = document.createElement('img');
    img.src = item.thumbnail;
    img.alt = '';
    img.loading = 'lazy';
    row.append(img);
  }
  const content = document.createElement('div');
  const source = link(item.title, item.url);
  source.target = '_blank';
  source.rel = 'noopener noreferrer';
  const attribution = document.createElement('small');
  attribution.textContent = (item.kind === 'image' ? '图片' : '视频') + ' · ' + item.source;
  content.append(source, attribution);
  row.append(content);
  if (item.kind === 'video') {
    row.append(link('下载视频', '/#/tools?tool=download&url=' + encodeURIComponent(item.url)));
  } else {
    const save = document.createElement('button');
    save.type = 'button';
    save.textContent = '保存原图';
    save.addEventListener('click', () => void saveImage(item, save));
    row.append(save);
  }
  return row;
}

form.hidden = !api.getToken();
rootLink.hidden = !form.hidden;

form.addEventListener('submit', async event => {
  event.preventDefault();
  const text = query.value.trim();
  if (text.length < 2 || button.disabled) return;
  button.disabled = true;
  status.textContent = '正在搜索图片和视频…';
  results.replaceChildren();
  try {
    const data = await api.post<SearchResponse>('/brain/materials', { text });
    if (!data.configured) {
      status.textContent = '图片和视频搜索尚未配置。';
      return;
    }
    results.append(...data.items.map(renderItem));
    const count = data.items.length ? '找到 ' + data.items.length + ' 条候选素材。' : '暂未找到素材。';
    const available = data.unavailable?.length ? '部分搜索暂时不可用。' : '';
    const quota = data.remaining_today === undefined ? '' : ' 今日还可搜索 ' + data.remaining_today + ' 次。';
    status.textContent = count + available + quota;
  } catch (error) {
    status.textContent = (error as Error).message;
  } finally {
    button.disabled = false;
  }
});
