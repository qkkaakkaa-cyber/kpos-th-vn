from pathlib import Path
from unittest.mock import patch
import threading
import json
import pytest
from app.services import news_images, mobile_api
from app.services.news_preparation import PreparationProgress,overall_progress,visible_steps
from test.services.test_news_images import _pictures,_settings


def test_progress_counts_real_completed_work_and_never_uses_wait_time_as_completion():
    states=[];report=PreparationProgress(lambda **fields:states.append(fields))
    report('正在提取新闻正文和发布日期…');report('正在下载新闻原图…')
    report('正在撰写新闻口播并核对原图…')
    report('配图审核：已处理 4/12 张，完成 1/3 批；已通过 3 张，已等待 20 秒')
    first=states[-1]['news_preparation_progress']
    report('配图审核：已处理 4/12 张，完成 1/3 批；已通过 3 张，已等待 50 秒')
    assert states[-1]['news_preparation_progress']==first
    report('正在确认新闻配图审核结果…')
    report('配图审核：已处理 12/12 张，完成 3/3 批；已通过 8 张，已等待 60 秒')
    report('正在并行挑选封面图和准备新闻标题…');report('正在准备新闻画面…');report.finish()
    values=[overall_progress(s,0) for s in states]
    assert values==sorted(values)
    assert values[-1]==30
    ready=states[-1]
    assert overall_progress(ready,5)>=30
    assert overall_progress(ready,50)==65
    assert overall_progress(ready,99)==99
    assert all(s['state']=='done' for s in ready['news_preparation_steps'])
    assert any(step['name']=='生成配音' and step['state']=='running' for step in visible_steps({**ready,'progress':20}))


def test_three_review_batches_start_together_and_return_source_order(tmp_path):
    paths=_pictures(tmp_path,12);app,storage=_settings(tmp_path);barrier=threading.Barrier(3)
    def answer(*args):
        barrier.wait(timeout=2)
        return {'images':[{'index':i,'kind':'news','evidence':'国会举行会议'} for i in range(1,5)]}
    updates=[]
    with app,storage,patch.object(news_images,'_review_response',side_effect=answer) as model:
        assert news_images.select_news_images({'title':'国会举行会议'},paths,'会议新闻',updates.append)==paths
        assert model.call_count==3
    assert any('已处理 12/12 张' in msg for msg in updates)
    assert json.loads((tmp_path/'image-review.json').read_text())['accepted_count']==12


def test_preparation_steps_never_turn_quick_news_into_deep_mode(tmp_path):
    folder=tmp_path/'12345678-1234-1234-1234-123456789abc';folder.mkdir()
    (folder/'news-job-request.json').write_text(json.dumps({'news_source_url':'https://thais.com/news-1/','news_deep':False}))
    states=[];r=PreparationProgress(lambda **x:states.append(x));r('正在下载新闻原图…')
    status={'state':4,'progress':0,**states[-1]}
    with patch.object(mobile_api.news_jobs,'get_status',return_value=status),patch.object(mobile_api.news_jobs,'can_cancel',return_value=False):
        job=mobile_api._job(folder)
    assert job['deep'] is False
    assert job['progress']>0
    assert len(job['steps'])==12


def test_cover_cache_is_scoped_to_the_exact_request_and_keeps_original_selection_rules(tmp_path):
    from types import SimpleNamespace as S
    paths=_pictures(tmp_path,2);app,storage=_settings(tmp_path)
    result=S(choices=[S(message=S(content='{"cover":2,"reason":"主体清晰"}'))])
    with app,storage,patch.object(news_images,'OpenAI') as sdk:
        sdk.return_value.__enter__.return_value.chat.completions.create.return_value=result
        assert news_images.choose_cover_image('新闻','口播',paths)==[paths[1],paths[0]]
        assert news_images.choose_cover_image('新闻','口播',paths)==[paths[1],paths[0]]
        assert sdk.call_count==1
        news_images.choose_cover_image('新闻','另一份口播',paths)
        assert sdk.call_count==2
