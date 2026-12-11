import copy
import json
import time

import pytest

from app.services import mobile_manual, mobile_subtitles as s, speech_to_text


def cues(count=10):
    return [{"id":str(i),"clip":0,"start":float(i-1),"end":float(i),"original":f"原话{i}",
             "text":"","needs_review":False,"source_uncertain":False} for i in range(1,count+1)]


def source_map(prompt):
    return json.loads(prompt.split("输入：\n",1)[1])


def test_incomplete_json_retries_smaller_batches_without_inventing_cues(monkeypatch):
    rows=cues();calls=[]
    def model(prompt,**kwargs):
        sources=source_map(prompt);calls.append(list(sources))
        assert kwargs["raise_on_error"] and kwargs["max_retries"]==0
        if len(calls)==1:return '{"1":"没有结束'
        return json.dumps({key:f"译文{key}" for key in sources},ensure_ascii=False)
    monkeypatch.setattr(s.llm,"_generate_response",model)
    s._translated(rows)
    assert [len(x) for x in calls]==[10,5,5]
    assert [r["text"] for r in rows]==[f"译文{i}" for i in range(1,11)]


def test_partial_valid_response_keeps_completed_ids_and_retries_only_missing(monkeypatch):
    rows=cues(4);calls=[];saved=[]
    def model(prompt,**kwargs):
        ids=list(source_map(prompt));calls.append(ids)
        return json.dumps({key:"译文"+key for key in (ids[:2] if len(calls)==1 else ids)})
    monkeypatch.setattr(s.llm,"_generate_response",model)
    s._translated(rows,checkpoint=lambda:saved.append(copy.deepcopy(rows)))
    assert calls==[["1","2","3","4"],["3","4"]]
    assert saved[0][0]["text"]=="译文1" and saved[0][2]["text"]==""


@pytest.mark.parametrize("bad", ['{"unknown":"错配"}', '{"1":42}', '{"1":"'+"长"*101+'"}'])
def test_unknown_ids_or_bad_values_never_overwrite_original_identity(monkeypatch,bad):
    rows=cues(1);calls=[]
    def model(**kwargs):
        calls.append(1);return bad if len(calls)==1 else '{"1":"正确译文"}'
    monkeypatch.setattr(s.llm,"_generate_response",model)
    s._translated(rows)
    assert rows[0]["text"]=="正确译文" and rows[0]["original"]=="原话1"


def test_upstream_errors_are_not_retried_as_json_or_treated_as_subtitles(monkeypatch):
    calls=[]
    def model(**kwargs):calls.append(1);raise RuntimeError("provider unavailable")
    monkeypatch.setattr(s.llm,"_generate_response",model)
    with pytest.raises(s.TranslationUnavailable):s._translated(cues())
    assert len(calls)==1


def test_retry_resumes_saved_translations_without_repeating_audio_recognition(tmp_path,monkeypatch):
    source=tmp_path/"source.mp4";source.write_bytes(b"video")
    folder=tmp_path/"draft";folder.mkdir()
    draft={"clips":[{"file":str(source),"duration":4.0}]};recognitions=[];requests=[]
    monkeypatch.setattr(speech_to_text,"extract_audio",lambda *args:True)
    def transcribe(*args,**kwargs):
        recognitions.append(1)
        return {"words":[{"type":"word","text":"一","start":0.1,"end":1.0,"speaker_id":"a"},
                         {"type":"word","text":"二","start":2.0,"end":3.0,"speaker_id":"a"}]}
    monkeypatch.setattr(speech_to_text,"transcribe",transcribe)
    def model(prompt,**kwargs):
        ids=list(source_map(prompt));requests.append(ids)
        if len(requests)==1:return '{"1":"第一条"}'
        if len(requests)==2:raise RuntimeError("response contains no complete JSON value")
        return json.dumps({key:"第二条" for key in ids})
    monkeypatch.setattr(s.llm,"_generate_response",model)
    def terminal():
        deadline=time.monotonic()+4
        while time.monotonic()<deadline:
            value=s.view(folder)
            if value["state"]!="processing":return value
            time.sleep(.01)
        pytest.fail("worker did not complete")
    with mobile_manual.locked(folder):s.start(folder,draft)
    failed=terminal()
    assert failed["state"]=="failed" and "原文和时间轴已保存" in failed["message"]
    assert "JSON" not in failed["message"] and failed["cues"][0]["text"]=="第一条"
    assert "source_versions" not in failed and "worker" not in failed
    with mobile_manual.locked(folder):s.start(folder,draft,retry=True)
    ready=terminal()
    assert ready["state"]=="ready" and [r["text"] for r in ready["cues"]]==["第一条","第二条"]
    assert len(recognitions)==1 and requests==[["1","2"],["2"],["2"]]
    assert not (folder/"news-job-request.json").exists()
    with pytest.raises(ValueError):s.approve(ready,{"different":"不能错配"})


def test_changed_source_and_invalid_timing_cannot_reuse_old_recognition(tmp_path):
    source=tmp_path/"source.mp4";source.write_bytes(b"old")
    draft={"clips":[{"file":str(source),"duration":10}]};rows=cues(2)
    state={"source_versions":s._source_versions(draft),"cues":rows}
    assert s._reusable_cues(state,draft,s._source_versions(draft))==rows
    source.write_bytes(b"changed")
    assert s._reusable_cues(state,draft,s._source_versions(draft))==[]
    state["source_versions"]=s._source_versions(draft);rows[0]["end"]=float("nan")
    assert s._reusable_cues(state,draft,s._source_versions(draft))==[]


def test_long_clip_resumes_at_the_failed_part_and_keeps_the_original_clock(tmp_path, monkeypatch):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"video")
    folder = tmp_path / "draft"
    folder.mkdir()
    draft = {"clips": [{"file": str(source), "duration": 120.0}]}
    extracted, calls = [], []

    def extract(_file, _output, *, start_seconds, duration_seconds):
        assert duration_seconds <= 60.36
        extracted.append(start_seconds)
        return True

    def word(text, start, end):
        return {"type": "word", "text": text, "start": start, "end": end}

    def recognize(*args, **kwargs):
        calls.append(extracted[-1])
        if len(calls) == 1:
            return {"words": [word("第一段", 0.2, 0.8), word("分界右侧", 60.1, 60.25)]}
        if len(calls) in (2, 3):
            return {"reason": "语音识别暂时连不上。"}
        return {"words": [word("分界左侧", 0.1, 0.25), word("第二段", 0.65, 1.35)]}

    monkeypatch.setattr(speech_to_text, "extract_audio", extract)
    monkeypatch.setattr(speech_to_text, "transcribe", recognize)
    monkeypatch.setattr(s.llm, "_generate_response",
                        lambda prompt, **kwargs: json.dumps(source_map(prompt), ensure_ascii=False))

    def terminal():
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            value = s.view(folder)
            if value["state"] != "processing":
                return value
            time.sleep(.01)
        pytest.fail("worker did not complete")

    with mobile_manual.locked(folder):
        s.start(folder, draft)
    failed = terminal()
    assert failed["state"] == "failed" and "已保存 1/2 段" in failed["message"]
    assert "recognition_cursor" not in failed
    with mobile_manual.locked(folder):
        s.start(folder, draft, retry=True)
    ready = terminal()
    assert ready["state"] == "ready"
    assert extracted == pytest.approx([0.0, 59.65, 59.65])
    assert calls == pytest.approx([0.0, 59.65, 59.65, 59.65])
    assert [(r["original"], r["start"], r["end"]) for r in ready["cues"]] == [
        ("第一段", 0.2, 0.8), ("第二段", 60.3, 61.0)
    ]


def test_interrupted_worker_and_legacy_json_error_have_actionable_messages(tmp_path,monkeypatch):
    monkeypatch.setattr(s,"_worker_running",lambda _:False)
    mobile_manual.write(tmp_path/s.RESULT,{"state":"processing","deadline":time.time()+100,"worker":"gone","cues":cues(1)})
    value=s.view(tmp_path)
    assert value["state"]=="failed" and value["cues"] and "worker" not in value and "deadline" not in value
    mobile_manual.write(tmp_path/s.RESULT,{"state":"failed","message":"response contains no complete JSON value"})
    assert "JSON" not in s.view(tmp_path)["message"]
