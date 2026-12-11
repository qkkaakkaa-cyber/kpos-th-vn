// 员工端用到的数据结构。后端按这个格式返回（JSON 字段同名）
// 注意：员工端接口不返回模型名、Token、费用、剪辑机信息，这些只在总后台

import type { Language } from './locale';

export type Role = 'intern' | 'editor' | 'chief' | 'admin';
export type WsId = string; // th / my / vn

export interface Workspace { id: WsId; name: string; short: string; site: string; signoff: string }

export interface Me {
  language?: Language | null;
  name: string;
  role: Role;
  roleName: string;          // 实习编辑 / 编辑 / 主编 / 管理员
  codeMask: string;          // MK02••，完整工号前端拿不到
  workspace: Workspace;
  workspaces: Workspace[];   // 能切换的工作区
}

export interface QueueItem { id: string; title: string; kind: JobKind; status: 'running' | 'queued'; progress: number; stage: string; pos?: number }
export interface Quota { used: number; limit: number | null } // null = 不限
export interface QueueInfo { running: QueueItem[]; queued: QueueItem[]; limit: number; quota: { quick: Quota; deep: Quota } }

export type NewsTab = 'recommend' | 'h24' | 'week' | 'huaren' | 'society' | 'entertainment' | 'industry-investment' | 'deep' | 'latest';
export type NewsSource = 'site' | 'foreign';

export interface NewsItem {
  id: string;
  title: string;
  cat: string;
  huaren: boolean;
  medias: number;        // 几家媒体在报
  ago: string;           // 6分钟前
  rank: number;
  move: string;          // ▲1 / ▼2 / 新 / –
  images: number;        // 原图张数，少于 2 张不能剪视频；-1 = 列表里还不知道（进工作台才知道）
  thumb?: string | null;
}
export interface NewsPage { items: NewsItem[]; total: number; page: number; pageSize: number; updatedAt: string; nextAt: string }

export interface Article {
  quickTitleTagDefault?: boolean;
  reference?: { summary: string; event_id?: number };
  nativeTitle?: string;
  id: string;
  title: string;
  cat: string;
  source: string;        // 泰国中文社 / 公众号名 / 外站域名
  sourceType: 'site' | 'wechat' | 'foreign' | 'upload' | 'smart';
  date: string;
  medias: number;
  url?: string;
  paras: string[];
  images: { id: string; src?: string | null }[];
  minimumImages?: number;
}

export type MixedMaterial = { id: string; kind: 'image' | 'video'; title: string; url: string; source: string; thumbnail?: string | null };
export type MixedMaterials = {
  configured: boolean; items: MixedMaterial[]; unavailable?: string[];
  queries?: string[]; remaining_today?: number;
};

export interface Story {
  headline: string;
  summary: string;
  stats: { v: string; l: string }[];
  timeline: { d: string; t: string }[];
  latest: string;
  refs: { date: string; title: string; url: string }[];
  images: { id: string; src?: string | null; from: string; picked: boolean }[];
}

export interface EventLead { keyword: string; facebook: string; tiktok: string; youtube: string }

export type TuwenCopyFormat = 'platform' | 'full';
export type DraftFormat = TuwenCopyFormat | 'story';
export type NewsroomStyle = 'standard' | 'bbc' | 'cnn' | 'nikkei';
export interface DraftAdaptation {
  title: string;
  body: string;
  format: DraftFormat;
  style: NewsroomStyle;
}
export interface TuwenCopy {
  title: string;
  body: string;
  signoff: string;
  tags: string[];
}

export type JobKind = 'quick' | 'deep' | 'upload' | 'smart';
export type ScriptStyle = 'standard' | 'brief' | 'explainer' | 'timeline'
  | 'qa' | 'highlights' | 'factcheck' | 'focus' | 'scene' | 'responses';
export type JobStatus = 'queued' | 'running' | 'review' | 'done' | 'failed' | 'cancelled';

export interface Prefs { length: number; voice: string; speed: number; voiceVol: number; music: string; musicVol: number; voiceDelivery?: string }
export type UploadLayout = 'newsroom' | 'fullscreen';
export const THAI_NARRATION_RATE = 1.05;

export function vietnamNarrationRate(layout: UploadLayout = 'newsroom') {
  return layout === 'fullscreen' ? 1 : 1.05;
}

export interface CreateJobInput {
  storyBackground?: string;
  kind: JobKind;
  brief?: boolean;
  titleTag?: boolean;
  scriptStyle?: ScriptStyle;
  articleId?: string;
  hint?: string;
  referenceUrl?: string;
  referenceUrls?: string[];
  originalPictures?: string[];
  referencePictures?: string[];
  referenceFile?: File;
  articleVideoUploadId?: string;
  prefs?: Partial<Prefs>;
}

export interface Scene { n: number; key?: string; type: '图表卡' | '照片' | '视频片段'; sec: number; src?: string | null; changed?: boolean; replacementPicture?: string }

export interface AuthorDraft { title: string; script: string; notes: string[]; confirmed: boolean }

export interface Job {
  authorDraft?: AuthorDraft;
  id: string;
  brief?: boolean;
  scriptStyle?: ScriptStyle;
  kind: JobKind;
  title: string;
  status: JobStatus;
  progress: number;            // 0–100
  stage: string;               // 现在在做什么，给人看的
  phase: 0 | 1 | 2;            // 0 查资料写文案 1 配音找画面 2 剪辑导出
  eta?: string;                // 大约 5 分钟后做好
  queuePos?: number;
  createdAt: string;           // 17:01
  day: 'today' | 'yesterday' | 'earlier';
  duration?: number;           // 成片秒数
  failReason?: string;
  articleId?: string;
  sourceUrl?: string;
  publishTitle?: string;
  titleEditable?: boolean;
  script?: string[];
  scenes?: Scene[];
  videoUrl?: string | null;
  hasVideo?: boolean;
  inWorks?: boolean;
  finishedWork?: boolean;
  hasCover?: boolean;
  coverUrl?: string | null;
  scenesNote?: string;         // 不能换画面时给人看的原因
}

export interface DraftPara { key: string; label: string; text: string; locked?: boolean; editedBy?: string; editedAt?: string }
export interface DeepDraft {
  job: Job;
  paras: DraftPara[];
  original: DraftPara[];
  checks: { ok: boolean; text: string }[];
  timeline: { d: string; t: string; sources: number }[];
  sources: { kind: '一手' | '媒体'; title: string; at: string; url: string }[];
  share: { url: string; canEdit: boolean };
  comments: { who: string; role: string; at: string; para: string; text: string }[];
  seconds: number;
  chars: number;
  maxChars: number;
}

export interface WechatItem { id: string; title: string; account: string; at: string; images: number; chars: number; done?: string; summary: string }

export interface SmartResult {
  materials: { id: string; type: 'video' | 'image'; from: string; dur?: string; ok: boolean; reason?: string }[];
  summary: string;
  script: string;
  refs: { title: string; url: string }[];
}
