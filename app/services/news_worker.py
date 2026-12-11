"""Private subprocess entry point; emit bounded logs and state to its supervisor."""

import json
from pathlib import Path
import sys
import threading
from uuid import UUID

PREFIX = "NEWS_JOB_EVENT "
_output_lock = threading.Lock()


def emit(event):
    with _output_lock:
        print(PREFIX + json.dumps(event, ensure_ascii=False, default=str), flush=True)


def main():
    from loguru import logger
    from app.models.schema import VideoParams
    from app.services import state, webui_task
    from app.utils import utils
    from app.utils.request_logging import sanitize_payload

    task_id = str(UUID(sys.argv[1]))
    request = Path(utils.task_dir(task_id)) / "news-job-request.json"
    params = VideoParams.model_validate_json(request.read_text(encoding="utf-8"))
    if "--author-confirmed" in sys.argv[2:]:
        from app.services import news_author_review
        params = news_author_review.apply_confirmed(request.parent, params)

    # 提交到开始之间的排队时间也记下来：一次只跑一个任务，排队可能比生成本身更长。
    from app.services import stage_timing
    import time
    try:
        queued = max(0.0, time.time() - request.stat().st_mtime)
    except OSError:
        queued = 0.0
    stage_timing.begin(task_id, queued_seconds=queued)
    logger.remove()
    logger.add(lambda message: emit({"event": "log", "message":
                                    sanitize_payload(message.record["message"])}),
               level="INFO", filter=lambda record: not record["extra"].get("request_trace"),
               backtrace=False, diagnose=False)
    original_update, original_patch = state.state.update_task, state.state.patch_task

    def snapshot():
        emit({"event": "state", "data": state.state.get_task(task_id) or {}})

    def update(*args, **kwargs):
        original_update(*args, **kwargs)
        snapshot()

    def patch(*args, **kwargs):
        result = original_patch(*args, **kwargs)
        snapshot()
        return result

    state.state.update_task, state.state.patch_task = update, patch
    try:
        webui_task._run_generation(task_id, params, capture_logs=False)
    finally:
        stage_timing.finish(task_id)
    snapshot()


if __name__ == "__main__":
    main()
