"""Real preparation milestones shared by the website and mobile API."""
import re
import threading

from app.models.const import TASK_STATE_FAILED

SPECS = (("article", "提取正文", 8), ("download", "查找和下载新闻素材", 7),
         ("draft", "撰写和核对口播", 30), ("images", "审核新闻配图", 30),
         ("cover", "选择封面", 10), ("title", "生成短标题", 5), ("cards", "准备新闻画面", 10))


class PreparationProgress:
    def __init__(self, publish, manual=False, *, uploaded_video=False):
        self.publish = publish
        self.lock = threading.RLock()
        self.specs = SPECS
        self.asset_step = "upload_analysis" if uploaded_video else "images"
        if uploaded_video:
            self.specs = tuple(
                ("upload_analysis", "分析上传视频", weight) if key == "images" else (key, name, weight)
                for key, name, weight in SPECS
            )
        self.fractions = {key: 0.0 for key, _, _ in self.specs}
        self.details = {key: "" for key, _, _ in self.specs}
        self.running = set()
        self.hidden = {"article","download","images"} if manual else set()
        if manual:
            self._done(self.hidden.intersection(self.fractions))
            self.details.update(article="已提供新闻文字", download="已上传素材")
        self.manual = manual

    def _start(self, keys, message):
        for key in keys:
            if self.fractions[key] < 1:
                self.running.add(key)
                self.details[key] = message

    def _done(self, keys):
        for key in keys:
            self.fractions[key] = 1
            self.running.discard(key)

    def _snapshot(self, message, done=False):
        steps = [{"key": "prepare_"+key, "name": name,
                  "state": "done" if self.fractions[key] >= 1 else "running" if key in self.running else "pending",
                  "detail": self.details[key]} for key, name, _ in self.specs if key not in self.hidden]
        self.publish(news_phase=message, news_preparation_progress=sum(
            self.fractions[key]*weight for key, _, weight in self.specs),
            news_preparation_done=done, news_preparation_steps=steps)

    def __call__(self, message):
        with self.lock:
            if self.asset_step == "images" and message.startswith("配图审核："):
                match = re.search(r"已处理 (\d+)/(\d+) 张", message)
                if match:
                    count, total = map(int, match.groups())
                    self.fractions['images'] = max(self.fractions['images'], min(1, count/max(1,total)))
                self._start(['images'], message)
                self.details['images'] = message
                if self.fractions['images'] >= 1: self.running.discard('images')
            elif '提取新闻正文' in message:
                self._start(['article'], message)
            elif '泰语口播翻译成中文' in message:
                self.fractions['draft'] = max(self.fractions['draft'], 0.6)
                self._start(['draft'], message)
            elif '中文译稿' in message:
                self.fractions['draft'] = max(self.fractions['draft'], 0.85)
                self._start(['draft'], message)
            elif '翻译' in message:
                self._start(['article'], message)
            elif any(phrase in message for phrase in ('下载新闻原图', 'Brave 查找', '现场视频', '候选配图')):
                self._done(['article']); self._start(['download'], message)
            elif '撰写新闻口播' in message:
                self._done(['article','download']); self._start(['draft'], message)
                if '原图' in message and self.asset_step == "images":
                    self._start(['images'], message)
            elif message == '口播文案已确认。':
                self._done(['draft'])
                self.details['draft'] = ''
            elif self.asset_step == "upload_analysis" and message == '正在分析上传视频…':
                self._done(['draft'])
                self.details['draft'] = ''
                self._start(['upload_analysis'], message)
            elif self.asset_step == "upload_analysis" and message == '上传视频分析结束。':
                self._done(['upload_analysis'])
                self.details['upload_analysis'] = ''
            elif 'upload_analysis' in self.running:
                self._start(['upload_analysis'], message)
            elif message == '正在选择上传素材的封面…':
                self._start(['cover'], message)
            elif message in ('正在生成标题…', '正在生成短标题…'):
                if self.manual:
                    self._done(['draft'])
                    self.details['draft'] = ''
                self._start(['title'], message)
            elif '确认新闻配图审核结果' in message or '按最终口播核对新闻配图' in message:
                self._done(['draft']); self._start([self.asset_step], message)
            elif '封面选择完成' in message:
                self._done(['cover'])
                self.details['cover'] = ''
            elif '短标题生成完成' in message:
                self._done(['title'])
                self.details['title'] = ''
            elif '并行挑选封面图' in message:
                self._done(['draft', self.asset_step]); self._start(['cover','title'], message)
            elif '挑选封面图' in message:
                self._done(['draft', self.asset_step]); self._start(['cover'], message)
            elif '准备新闻标题' in message:
                self._done(['cover']); self._start(['title'], message)
            elif '准备新闻画面' in message or '准备新闻版式' in message:
                if not self.manual:
                    self._done(['cover','title'])
                self._start(['cards'], message)
            elif '精修' in message:
                self.fractions['draft'] = max(self.fractions['draft'],0.7)
                self._start(['draft'],message)
            elif any(word in message for word in ('口播','压缩')):
                self._start(['draft'], message)
            self._snapshot(message)

    def finish(self):
        with self.lock:
            self._done(self.fractions)
            self.details['cards'] = ''
            self._snapshot('', done=True)


def overall_progress(status, raw):
    """Preparation is 30% of work; existing synthesis/encoding is the other 70%."""
    if 'news_preparation_progress' not in status:
        return int(raw)
    if status.get('news_preparation_done'):
        return min(99, 30 + int(float(raw)*0.7))
    return min(30, int(float(status.get('news_preparation_progress') or 0)*0.3))


def visible_steps(status):
    steps = [dict(step) for step in status.get('news_preparation_steps') or []]
    if not steps:return []
    raw = float(status.get('progress') or 0)
    ready = bool(status.get('news_preparation_done'))
    if not ready and status.get('state') == TASK_STATE_FAILED and not status.get('cancelled'):
        for step in steps:
            if step['state'] == 'running':
                step.update(state='failed', detail='')
    pipeline = (("settings", "确认制作参数", 0,20), ("voice", "生成配音", 20,30), ("subtitle", "生成字幕",30,40),
                ("visuals", "剪辑新闻画面",40,50), ("encode", "合成声音、字幕和封面",50,100))
    extra = [{"key":key,"name":name,"state":'done' if ready and raw>=end else 'running' if ready and start<=raw<end else 'pending',
              "detail": str(status.get('news_phase') or name) if ready and start<=raw<end else ''}
             for key,name,start,end in pipeline]
    return steps + extra
