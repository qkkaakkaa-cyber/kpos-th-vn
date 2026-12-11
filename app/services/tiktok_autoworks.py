"""Prepare newly collected Thai TikTok footage for the newsroom."""

import argparse
import fcntl
import json
import os
import threading
import time
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_URL, uuid5

from loguru import logger

from app.services import news_auth, news_military, tiktok_monitor

INTERVAL = 30
MAX_ATTEMPTS = 3
ROYAL_NEWS_SOURCE = "wintery_jp"


class RenderFailed(RuntimeError):
    pass


def _record_recipient(handle, owner, *, reviewed_by=None):
    if (os.environ.get("KPOS_WORKSPACE") == "th" and news_auth.is_automation_code(owner)
            and handle in (tiktok_monitor.ONSITE_SOURCE, ROYAL_NEWS_SOURCE)):
        from app.services.mobile_onsite_review import REVIEWER

        return reviewed_by or REVIEWER
    return None


def recover_automatic_draft(task_id, recipient, *, source_url, title=None):
    from app.models.schema import VideoParams
    from app.services import mobile_api, news_author_review

    original = mobile_api._task_folder(task_id)
    params = VideoParams.model_validate(mobile_api._original_job_params(original))
    if title:
        params = params.model_copy(update={"video_subject": title})
    record_id = str(uuid5(NAMESPACE_URL, f"kpos-th-tiktok-record:{task_id}:{recipient}"))
    news_author_review.stage_automatic(record_id, recipient, params, source_url=source_url)
    return record_id


class AutoWorks:
    def __init__(self, monitor=None):
        self.monitor = monitor or tiktok_monitor.Store()
        with self.monitor.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS auto_work_sources (
                    handle TEXT PRIMARY KEY, enabled_since REAL NOT NULL, owner TEXT);
                CREATE TABLE IF NOT EXISTS auto_work_jobs (
                    id TEXT PRIMARY KEY, state TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 0,
                    next_attempt REAL NOT NULL DEFAULT 0,
                    draft TEXT, task_id TEXT, error TEXT NOT NULL DEFAULT '', owner TEXT);
            """)
            db.execute("BEGIN IMMEDIATE")
            for table in ("auto_work_sources", "auto_work_jobs"):
                if not any(row["name"] == "owner" for row in db.execute(f"PRAGMA table_info({table})")):
                    db.execute(f"ALTER TABLE {table} ADD COLUMN owner TEXT")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(auto_work_jobs)")}
            for column, kind in (("reviewed_by", "TEXT"), ("reviewed_at", "REAL"), ("inspection", "TEXT")):
                if column not in columns:
                    db.execute(f"ALTER TABLE auto_work_jobs ADD COLUMN {column} {kind}")

    def enable(self, url, *, now=None, military=False):
        if military:
            if tiktok_monitor.account(url) != news_military.SOURCE:
                raise ValueError("军事频道自动账号只处理指定的军事来源。")
            news_military.require_artwork()
        handle = self.monitor.register(url)
        with self.monitor.db() as db:
            db.execute("INSERT OR IGNORE INTO auto_work_sources(handle,enabled_since) VALUES (?,?)",
                       (handle, time.time() if now is None else now))
            if military:
                db.execute("UPDATE auto_work_sources SET owner=? WHERE handle=?", (news_military.OWNER, handle))
            db.execute("UPDATE sources SET enabled=1,next_poll=0 WHERE handle=? AND enabled=0", (handle,))
        return handle

    def enable_screened_sources(self, owner, *, now=None):
        if not news_auth.is_automation_code(owner):
            raise ValueError("请指定自动化推送账号。")
        now = time.time() if now is None else now
        handles = (tiktok_monitor.ONSITE_SOURCE, tiktok_monitor.SCREENED_SOURCE)
        for handle in handles:
            self.monitor.register(tiktok_monitor.profile_url(handle))
        with self.monitor.db() as db:
            for handle in handles:
                db.execute("INSERT OR IGNORE INTO auto_work_sources(handle,enabled_since) VALUES (?,?)",
                           (handle, now))
                db.execute("UPDATE auto_work_sources SET owner=? WHERE handle=?", (owner, handle))
                db.execute("UPDATE sources SET enabled=1,next_poll=0 WHERE handle=? AND enabled=0", (handle,))
                db.execute("UPDATE auto_work_jobs SET owner=? WHERE state='queued' AND id IN "
                           "(SELECT id FROM items WHERE handle=?)", (owner, handle))

    def status(self):
        with self.monitor.db() as db:
            return {
                "sources": [dict(row) for row in db.execute(
                    "SELECT a.handle,a.enabled_since,a.owner,s.enabled,s.last_success,s.error "
                    "FROM auto_work_sources a JOIN sources s USING(handle) ORDER BY a.handle")],
                "jobs": [dict(row) for row in db.execute(
                    "SELECT j.id,i.handle,j.state,j.attempt,j.task_id,j.error,j.owner FROM auto_work_jobs j "
                    "JOIN items i USING(id) ORDER BY i.published DESC LIMIT 25")],
            }

    def _next(self, now):
        with self.monitor.db() as db:
            db.execute("""
                INSERT OR IGNORE INTO auto_work_jobs(id,state,owner)
                SELECT i.id,'queued',a.owner FROM items i JOIN auto_work_sources a USING(handle)
                JOIN sources s USING(handle)
                WHERE s.enabled=1 AND i.state='ready'
                  AND i.published>=a.enabled_since AND i.discovered>=a.enabled_since
                  AND i.completed>?""", (now - tiktok_monitor.KEEP,))
            db.execute("""
                UPDATE auto_work_jobs SET state=CASE WHEN state='awaiting_review' THEN 'review_expired'
                         ELSE 'needs_editor' END,error='原始素材已过期。'
                WHERE state IN ('queued','script_ready','awaiting_review') AND id IN
                    (SELECT id FROM items WHERE state='expired' OR completed<=?)""",
                       (now - tiktok_monitor.KEEP,))
            # Move the former material-review queue into the automatic author-review flow.
            db.execute("""
                UPDATE auto_work_jobs SET state='queued',attempt=0,next_attempt=0,error=''
                WHERE state='awaiting_review' AND owner LIKE 'MK-222%' AND reviewed_by IS NULL
                  AND task_id IS NULL AND id IN (
                      SELECT i.id FROM items i JOIN auto_work_sources a USING(handle)
                      JOIN sources s USING(handle) WHERE i.handle=? AND s.enabled=1
                        AND i.state='ready' AND i.completed>?
                  )""", (tiktok_monitor.ONSITE_SOURCE, now - tiktok_monitor.KEEP))
            row = db.execute("""
                SELECT j.*, i.url, i.description, i.handle FROM auto_work_jobs j JOIN items i USING(id) JOIN sources s USING(handle)
                WHERE j.next_attempt<=? AND (
                    j.state='rendering'
                    OR (s.enabled=1 AND j.state='queued')
                    OR (s.enabled=1 AND j.state='script_ready'
                        AND NOT EXISTS(SELECT 1 FROM auto_work_jobs AS x WHERE x.state='rendering'))
                )
                ORDER BY CASE j.state WHEN 'rendering' THEN 0 WHEN 'script_ready' THEN 1 ELSE 2 END,
                         i.published LIMIT 1""", (now,)).fetchone()
        return dict(row) if row else None

    def _update(self, vid, *, state, attempt, retry=0, draft=None, task_id=None, error=""):
        with self.monitor.db() as db:
            db.execute("""UPDATE auto_work_jobs SET state=?,attempt=?,next_attempt=?,draft=?,
                          task_id=?,error=? WHERE id=?""", (state, attempt, retry, draft, task_id, error, vid))

    def tick(self, *, now=None):
        now = time.time() if now is None else now
        with (self.monitor.root / "auto-works.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            job = self._next(now)
            if not job:
                return
            from app.services import mobile_editor_tools, mobile_oneclick, mobile_works, news_thairath_live
            vid, attempt = job["id"], job["attempt"]
            owner = job["owner"] or mobile_works.TIKTOK_AUTO_OWNER
            try:
                if owner == news_military.OWNER:
                    draft_data = json.loads(job["draft"] or "{}")
                    if news_military.involves_china(job.get("description"), draft_data.get("title"),
                                                    draft_data.get("text")):
                        self._update(vid, state="publication_blocked", attempt=attempt,
                                     draft=job["draft"], task_id=job["task_id"],
                                     error=news_military.CHINA_PUBLICATION_BLOCK)
                        return
                if job["state"] == "queued":
                    attempt += 1
                    task_id = str(uuid5(NAMESPACE_URL, f"kpos-th-tiktok-auto:{vid}:{attempt}"))
                    if owner == news_military.OWNER:
                        news_military.require_artwork()
                    if job["handle"] == news_thairath_live.HANDLE and owner != news_military.OWNER:
                        options = {}
                        if _record_recipient(job["handle"], owner):
                            options = {"defer_editor_review": True, "human_review": bool(job["reviewed_by"]),
                                       "inspection": json.loads(job["inspection"] or "null")}
                        prepared = self._onsite_draft(job["url"], owner, **options)
                    elif job["handle"] == tiktok_monitor.SCREENED_SOURCE:
                        prepared = self._screened_draft(job["url"], owner)
                    else:
                        prepared = self._draft(job["url"], owner)
                    draft = json.dumps(prepared, ensure_ascii=False)
                    if owner == news_military.OWNER and news_military.involves_china(
                            prepared.get("title"), prepared.get("text")):
                        self._update(vid, state="publication_blocked", attempt=attempt, draft=draft,
                                     error=news_military.CHINA_PUBLICATION_BLOCK)
                    else:
                        self._update(vid, state="script_ready", attempt=attempt, draft=draft, task_id=task_id)
                    return
                if job["state"] == "script_ready":
                    job["state"] = "rendering"
                    self._update(vid, state="rendering", attempt=attempt, draft=job["draft"], task_id=job["task_id"])
                outcome = self._render_and_push(job, owner)
                if outcome:
                    self._update(vid, state=outcome if isinstance(outcome, str) else "in_works",
                                 attempt=attempt, task_id=job["task_id"],
                                 draft=job["draft"] if owner == news_military.OWNER else None)
                else:
                    # Leave room for the next caption while this video renders.
                    self._update(vid, state="rendering", attempt=attempt, draft=job["draft"],
                                 task_id=job["task_id"], retry=time.time() + INTERVAL * 2)
            except news_thairath_live.OutsideScope as exc:
                self._update(vid, state="skipped", attempt=attempt, error=str(exc))
            except mobile_editor_tools.ToolError as exc:
                fact_failure = owner == news_military.OWNER and isinstance(exc, mobile_oneclick.CaptionFactMismatch)
                retryable = ("暂" in str(exc) or fact_failure) and attempt < MAX_ATTEMPTS
                reason = "；".join(exc.issues) if fact_failure and exc.issues else str(exc)
                self._update(vid, state="queued" if retryable else "source_review_failed" if fact_failure else "needs_editor",
                             attempt=attempt, retry=now + (900 if fact_failure else 300) * attempt if retryable else 0,
                             error=reason[:250])
            except Exception as exc:
                logger.warning("TikTok auto work {} failed ({})", vid, type(exc).__name__)
                keep_render = job["state"] == "rendering" and not isinstance(exc, RenderFailed)
                attempt += int(keep_render)
                retryable = attempt < MAX_ATTEMPTS
                next_state = ("rendering" if keep_render else "queued") if retryable else "needs_editor"
                self._update(vid, state=next_state, attempt=attempt, draft=job["draft"] if keep_render else None,
                             task_id=job["task_id"], retry=now + 300 * attempt if retryable else 0,
                             error="自动剪辑暂未完成，将重试。" if retryable else "自动剪辑未完成，请在采集页处理。")

    @staticmethod
    def _draft(url, owner):
        from app.services import mobile_editor_tools, mobile_oneclick

        def cached(payload):
            folder = mobile_oneclick.mobile_download._base() / payload["job_id"]
            folder.mkdir(parents=True, exist_ok=True)
            found = tiktok_monitor.reuse(payload["url"], folder)
            if found is None:
                raise mobile_editor_tools.ToolError("采集素材不可用，请在采集页核对原视频。")
            Path(found["file"]).replace(folder / "media.mp4")
            return {**found, "file_type": "mp4"}

        result = mobile_oneclick._recognise(
            {"url": url, "owner": owner, "style": "standard", "caption_only": True}, fetch=cached)
        if not result["upload_id"] and result.get("narration_review"):
            raise mobile_editor_tools.ToolError("口播已转人工，审核编号 " + result["narration_review"]["id"])
        draft = {"upload_ids": [result["upload_id"]], "mode": "verbatim", "layout": result["layout"],
                "frame_fit": result["frame_fit"], "title": result["title"][:100], "text": result["script"],
                "source_trim_start": 0, "signoff": owner != news_military.OWNER}
        if result.get("style_check"):
            draft["style_check"] = result["style_check"]
        if owner == news_military.OWNER:
            draft["caption_evidence"] = result["_caption_evidence"]
        return draft

    @staticmethod
    def _onsite_draft(url, owner, **options):
        from app.services import mobile_download, mobile_editor_tools, mobile_oneclick, news_thairath_live

        with TemporaryDirectory(prefix="thairath-", dir=mobile_download._base()) as folder:
            found = tiktok_monitor.reuse(url, folder)
            if found is None:
                raise mobile_editor_tools.ToolError("采集素材暂时不可用，稍后重试。")
            path = Path(found["file"])
            return news_thairath_live.prepare(path, found, mobile_oneclick.probe(path), owner, **options)

    @staticmethod
    def _screened_draft(url, owner):
        from app.services import mobile_download, mobile_editor_tools, mobile_oneclick, news_tiktok_visual_screen

        with TemporaryDirectory(prefix="tiktok-screen-", dir=mobile_download._base()) as folder:
            found = tiktok_monitor.reuse(url, folder)
            if found is None:
                raise mobile_editor_tools.ToolError("采集素材暂时不可用，稍后重试。")
            path = Path(found["file"])
            description = found.get("description") if news_auth.is_automation_code(owner) else ""
            return news_tiktok_visual_screen.prepare(path, mobile_oneclick.probe(path), owner, description=description)

    @staticmethod
    def _render_and_push(job, owner):
        from app.models import const
        from app.services import mobile_api, mobile_editor_tools, mobile_work_drafts, mobile_works
        from app.services import news_author_review, news_jobs
        from app.services import news_thairath_live, news_tiktok_visual_screen

        task_id = job["task_id"]
        folder = mobile_api._task_folder(task_id)
        draft = json.loads(job["draft"])
        onsite = job.get("handle") == news_thairath_live.HANDLE and owner != news_military.OWNER
        screened = job.get("handle") == tiktok_monitor.SCREENED_SOURCE
        instagram = job.get("platform") == "instagram"
        internal_review = onsite or screened or instagram
        assignee = _record_recipient(job.get("handle"), owner, reviewed_by=job.get("reviewed_by"))
        request = folder / "news-job-request.json"
        if (assignee or screened) and request.is_file() and news_author_review.read(folder).get("automatic"):
            # Drafts already handed to an editor retain their record and review history.
            if assignee and not news_jobs.get_status(task_id):
                from app.models.schema import VideoParams

                stored = VideoParams.model_validate_json(request.read_text(encoding="utf-8"))
                saved_check = news_author_review.read(folder).get("style_check")
                news_author_review.stage_automatic(task_id, assignee, stored, source_url=job["url"],
                                                   style_check=saved_check)
            return "in_records"
        if not request.is_file():
            # A top-level source URL sends the render down the article import path.
            param_updates = ({"news_bgm_auto": False, "bgm_type": "", "bgm_file": "", "bgm_volume": 0}
                             if internal_review or assignee else {"news_source_url": job["url"]})
            military = owner == news_military.OWNER
            if military:
                param_updates["news_manual_card_title"] = draft["title"]
                param_updates["voice_rate"] = news_military.NARRATION_VOICE_RATE
            params = mobile_api._manual_params(draft, owner, task_id, military_caption=military)
            layout_field = "news_layout"
            if internal_review and draft["mode"] == "source":
                cues = draft["subtitle_cues"]
                param_updates.update(news_subtitle_cues=cues, subtitle_enabled=bool(cues))
                layout_field = "news_subtitle_layout"
            elif instagram and draft.get("original_duration") is not None:
                param_updates.update(news_subtitle_only=True, news_subtitle_layout=draft["layout"],
                                     news_subtitle_frame_fit=draft["frame_fit"],
                                     news_subtitle_cues=draft["subtitle_cues"], subtitle_enabled=True)
                layout_field = "news_subtitle_layout"
            elif onsite or instagram:
                from app.services import news_layouts

                param_updates.update(news_layouts.request_settings(draft))
            if (internal_review or assignee) and params.video_materials:
                param_updates["video_materials"] = [replace(material, source_info={
                    **(material.source_info or {}), "source_url": job["url"],
                    **({"fixed_mark_treatment": draft.get("fixed_mark_treatment", "")} if onsite else {}),
                    **({"caption": draft["caption"]} if (screened or instagram) and draft.get("caption") else {}),
                }) for material in params.video_materials]
            params = params.model_copy(update=param_updates)
            if getattr(params, layout_field, "newsroom") != draft["layout"]:
                raise mobile_editor_tools.ToolError("成片版式不可用，请在采集页手工剪辑。")
            if assignee:
                if screened and draft.get("review_narration"):
                    params = params.model_copy(update={"news_manual_text": draft["review_narration"]})
                news_author_review.stage_automatic(task_id, assignee, params, source_url=job["url"],
                                                   style_check=draft.get("style_check"))
                return "in_records"
            news_jobs.submit_generation(task_id, params, owner, automatic=True)
            return False
        snapshot = news_jobs.get_status(task_id)
        if snapshot and snapshot.get("state") == const.TASK_STATE_PROCESSING:
            return False
        if not snapshot or snapshot.get("state") != const.TASK_STATE_COMPLETE:
            raise RenderFailed("TikTok render failed")
        if assignee:
            job["task_id"] = recover_automatic_draft(task_id, assignee, source_url=job["url"])
            return "in_records"
        if instagram:
            from app.services import instagram_royal

            instagram_tag = instagram_royal.WORKFLOWS.get(job["handle"], instagram_royal.TAG)
            if not mobile_works.pushed(folder):
                instagram_royal.check_render(folder, draft)
        with mobile_work_drafts.lifecycle(folder):
            record = mobile_works._read(folder / mobile_works.WORK)
            if not record.get("withdrawn"):
                if not mobile_works.pushed(folder):
                    if internal_review:
                        from app.services.material_upload import mobile_video_metadata

                        story_checked = draft.get("onsite_format") == news_thairath_live.STORY_FORMAT
                        if story_checked:
                            news_thairath_live.check_subtitles(folder / "subtitle.srt", draft["onsite_review"])
                        movie = mobile_video_metadata(str(folder / "final-1.mp4"))
                        treatment = draft.get("fixed_mark_treatment", "crop" if draft.get("fixed_mark_cropped") else "")
                        crop_note = {"crop": "固定标识已裁切。", "masked": "固定标识已局部处理，保留原构图。"}.get(
                            treatment, "保留原构图。")
                        detail = ("已人工确认继续制作。 " if onsite and job.get("reviewed_by") else
                                  "中文社口播已复核。 " if story_checked else "")
                        note = (f"{news_thairath_live.TAG} · Thairath · {crop_note} {detail}请编辑确认成片。"
                                if onsite else f"{news_tiktok_visual_screen.TAG} · @{job['handle']} · 画面已筛查，请编辑确认成片。")
                        if instagram:
                            note = f"{instagram_tag} · Instagram @{job['handle']} · 成片已检查，请编辑审核。"
                        mobile_works._update(folder, lambda row: row.update(
                            source_url=job["url"], seconds=movie["duration"], landscape=movie["width"] > movie["height"],
                            review={"state": "look", "note": note},
                        ))
                    mobile_works.push(folder, {"employee_id": owner}, draft["title"],
                                      tag=news_thairath_live.TAG if onsite else
                                      news_tiktok_visual_screen.TAG if screened else
                                      instagram_tag if instagram else
                                      "军事" if owner == news_military.OWNER else "")
                if not internal_review:
                    mobile_works.enqueue(folder)
        return True


def _worker():
    while True:
        try:
            AutoWorks().tick()
        except Exception as exc:
            logger.warning("TikTok automatic works worker could not check its queue ({})", type(exc).__name__)
        time.sleep(INTERVAL)


def start():
    if os.environ.get("KPOS_WORKSPACE") == "th":
        threading.Thread(target=_worker, name="tiktok-auto-works", daemon=True).start()
        logger.info("Thai TikTok automatic works worker started")


if __name__ == "__main__":
    if os.environ.get("KPOS_WORKSPACE") != "th":
        raise SystemExit("TikTok automatic works is only enabled in the Thai workspace.")
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("enable", "disable", "status"))
    parser.add_argument("profile", nargs="?")
    parser.add_argument("--military", action="store_true")
    args = parser.parse_args()
    workflow = AutoWorks()
    if args.action == "enable":
        workflow.enable(args.profile, military=args.military)
    elif args.action == "disable":
        handle = tiktok_monitor.account(args.profile)
        with workflow.monitor.db() as db:
            db.execute("DELETE FROM auto_work_sources WHERE handle=?", (handle,))
            db.execute("UPDATE auto_work_jobs SET state='needs_editor',error='已关闭自动剪辑。' "
                       "WHERE state IN ('queued','script_ready') AND id IN (SELECT id FROM items WHERE handle=?)", (handle,))
    print(json.dumps(workflow.status(), ensure_ascii=False))
