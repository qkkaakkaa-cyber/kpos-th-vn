// 员工端接口。演示模式（npm run dev:mock）走 mock.ts；正式模式走 live.ts，接服务器现有的 /api/mobile/v1
import { createClient } from '../shared/http';
import { go } from '../shared/router';
import { mockApp } from './mock';
import { http as liveHttp, liveApi, MISSING, hasFeature } from './live';
import type { Article, CreateJobInput, DeepDraft, DraftAdaptation, Job, Me, NewsPage, NewsTab, Prefs, QueueInfo, ScriptStyle, SmartResult, Story, TuwenCopyFormat, WechatItem } from './types';

export { MISSING };
/** 正式模式（连服务器）时为 true。服务器还没有的功能在页面上显示「暂不可用」 */
export const LIVE = !__MOCK__;
/** 这个工作区开没开某个功能（quick / deep / tuwen / upload）。演示模式全开 */
export const can = (f: string) => !LIVE || hasFeature(f);

const mockHttp = createClient({
  base: '/api',
  tokenKey: 'kpos.token',
  mock: mockApp,
  onUnauthorized: () => { mockHttp.setToken(null); if (!location.hash.startsWith('#/login')) go('/login'); },
});

export const http = __MOCK__ ? mockHttp : liveHttp;

const mockApi = {
  login: (code: string, remember: boolean) => mockHttp.post<{ token: string; me: Me }>('/auth/login', { code, remember }),
  logout: () => mockHttp.post('/auth/logout'),
  me: () => mockHttp.get<Me>('/me'),
  switchWorkspace: (id: string) => mockHttp.post<Me>('/me/workspace', { id }),

  queue: () => mockHttp.get<QueueInfo>('/queue'),
  prefs: () => mockHttp.get<Prefs>('/prefs'),
  savePrefs: (p: Partial<Prefs>) => mockHttp.put<Prefs>('/prefs', p),
  creativeStyle: () => mockHttp.get<{ style: ScriptStyle }>('/creative-style'),
  saveCreativeStyle: (style: ScriptStyle) => mockHttp.put<{ style: ScriptStyle }>('/creative-style', { style }),

  news: (tab: NewsTab, page: number, source: string, hours?: 3 | 24) => mockHttp.get<NewsPage>(`/news?tab=${tab}&page=${page}&source=${source}&hours=${hours ?? 24}`),
  resolve: (url: string) => mockHttp.post<{ id: string }>('/news/resolve', { url }),
  article: (id: string) => mockHttp.get<Article>(`/articles/${encodeURIComponent(id)}`),
  story: (id: string, _retry?: boolean) => mockHttp.get<Story>(`/articles/${encodeURIComponent(id)}/story`),
  shareCopy: async (id: string, format: TuwenCopyFormat, _retry?: boolean) => {
    const a = await mockHttp.get<Article>(`/articles/${encodeURIComponent(id)}`);
    const story = format === 'full' ? await mockHttp.get<Story>(`/articles/${encodeURIComponent(id)}/story`) : undefined;
    return {
      title: a.title,
      body: story ? [a.paras.join('\n\n'), '来龙去脉', story.timeline.map(t => `${t.d}　${t.t}`).join('\n')].join('\n\n') : a.paras[0] || '',
      signoff: '',
      tags: format === 'platform' ? [a.cat] : [],
    };
  },
  adaptDraft: async (_id: string, draft: DraftAdaptation) => ({
    title: draft.title,
    body: draft.body,
    signoff: '',
    tags: [],
  }),
  findImages: async (id: string, _retry?: boolean) => {
    const s = await mockHttp.get<Story>(`/articles/${encodeURIComponent(id)}/story`);
    return { images: s.images, note: `找到 ${s.images.length} 张（演示数据）` };
  },

  createJob: ({ referenceFile: _file, ...b }: CreateJobInput) => mockHttp.post<Job>('/jobs', b),
  jobs: (filter: 'all' | 'active' | 'failed') => mockHttp.get<Job[]>(`/jobs?filter=${filter}`),
  job: (id: string) => mockHttp.get<Job>(`/jobs/${id}`),
  jobFull: (id: string) => mockHttp.get<Job>(`/jobs/${id}`),
  cancel: (id: string) => mockHttp.post<Job>(`/jobs/${id}/cancel`),
  retry: (id: string, _generationSettings?: import("./live").GenerationSettings) => mockHttp.post<Job>(`/jobs/${id}/retry`),
  regenerate: (id: string, changes: any) => mockHttp.post<Job>(`/jobs/${id}/regenerate`, { ...changes, scenes: (changes.scenes || []).filter((s: any) => s.changed) }),

  draft: (id: string) => mockHttp.get<DeepDraft>(`/jobs/${id}/draft`),
  saveDraft: (id: string, b: { paras?: Record<string, string>; canEdit?: boolean; comment?: { para: string; text: string } }) => mockHttp.put<DeepDraft>(`/jobs/${id}/draft`, b),
  rewritePara: (id: string, key: string) => mockHttp.post<DeepDraft>(`/jobs/${id}/rewrite`, { key }),
  confirm: (id: string) => mockHttp.post<Job>(`/jobs/${id}/confirm`),
  confirmAuthor: (id: string, title: string, script: string) =>
    mockHttp.post<Job>(`/jobs/${id}/author/confirm`, { title, script }),
  generateAuthor: (id: string) => mockHttp.post<Job>(`/jobs/${id}/author/generate`),


  wechatExtract: (urls: string[]) => mockHttp.post<WechatItem[]>('/wechat/extract', { urls }),
  wechatRecent: () => mockHttp.get<WechatItem[]>('/wechat/recent'),

  smartSearch: (b: { prompt: string; videos: string; clues: string; date: string }) => mockHttp.post<SmartResult>('/smart/search', b),
  smartJob: (b: { script: string; mode: string; prefs: Prefs }) => mockHttp.post<Job>('/smart/jobs', b),

  uploadJob: (b: { files: { name: string; size: number; type: string }[]; blobs?: File[]; mode: 'rewrite' | 'verbatim'; layout?: import('./types').UploadLayout; scriptStyle?: import('./types').ScriptStyle; titleTag?: boolean; text: string; title: string; date: string; signoff: boolean; origVol: number; sourceIntroSeconds?: number; prefs: Prefs }) => {
    const { blobs: _blobs, ...rest } = b;
    return mockHttp.post<Job>('/upload/jobs', rest);
  },
};

export const api: typeof mockApi = __MOCK__ ? mockApi : (liveApi as unknown as typeof mockApi);
