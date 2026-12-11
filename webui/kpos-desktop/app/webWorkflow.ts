export const WEB_WORKFLOW_PATH = '/tools/web-workflow';
export const THAI_DRESS_SCRIPT = '泰服被列入人类非物质文化遗产代表作名录。12月2日，曼谷市政府与文化部在市政厅城市广场举行庆祝活动，民众穿泰服到场庆祝。泰国中文社12月2日报道。';

export type WorkflowMaterial = {
  id: string;
  kind: 'video' | 'image';
  title: string;
  platform: string;
  source_url: string;
  review: string;
  reason: string;
  date?: string;
  evidence?: string;
  poster_path?: string;
  selected: { start: number; end: number } | null;
};

export type WorkflowRun = {
  id: string;
  status: 'searching' | 'ready' | 'cancelled' | 'failed';
  phase: string;
  progress: number;
  script: string;
  clues: string;
  event_date: string;
  queries: { thai?: string; chinese?: string };
  assets: WorkflowMaterial[];
  mode: '混合剪辑' | '视频剪辑' | '图文剪辑' | null;
  excluded: number;
  unreadable: number;
  sources: { title: string; url: string; date: string }[];
  task_id: string | null;
};
