"""作品 · 个人主页：某位同事今天做了几个、这一周几个、传了哪些。

只读，数据全部来自作品目录里已有的 ``work.json``，不另存东西。
界面上显示名字，完整工号不出接口：看别人是「从他的某条作品点进去」，看自己用登录身份。
"""
import os
import time
from datetime import datetime, timedelta

from app.services import mobile_works as works

WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
DAYS = 7


def _average(values):
    return round(sum(values) / len(values)) if values else None


def profile(tasks_root, user, owner, *, now=None, zone=None, names=None):
    from app.services.news_country import NEWS_TIMEZONE

    zone = zone or NEWS_TIMEZONE
    thailand = os.environ.get("KPOS_WORKSPACE", "").strip().lower() != "vn"
    now = float(now if now is not None else time.time())
    today = datetime.fromtimestamp(now, zone).replace(hour=0, minute=0, second=0, microsecond=0)
    dates = [today - timedelta(days=back) for back in range(DAYS - 1, -1, -1)]
    counts = {date.strftime("%Y-%m-%d"): 0 for date in dates}
    grades = {level: 0 for level in works.GRADES}
    rows, shared, scores = [], 0, {"平台剪辑": [], "手工剪辑": []}
    for folder in works._recent_folders(tasks_root, now):
        if works._owner(folder) != owner:
            continue
        try:
            row = works.item(folder, user, now=now, zone=zone, names=names)
        except OSError:
            continue
        if row["days_left"] < 1:
            continue
        uploaded = datetime.fromisoformat(row["uploaded_at"]).timestamp()
        day = datetime.fromtimestamp(uploaded, zone).strftime("%Y-%m-%d")
        if day not in counts:
            continue
        if thailand:
            counted = not (row.get("recut") or {}).get("asked", False)
            row["counted_upload"] = counted
        else:
            counted = not row["not_adopted"]
        if counted:
            counts[day] += 1
        if counted and not row["not_adopted"]:
            shared += bool(row["shares"])
            if row["grade"].get("score") is not None:
                scores.setdefault(row["made"], []).append(row["grade"]["score"])
            if row["grade"]["level"] in grades:
                grades[row["grade"]["level"]] += 1
        row["_at"] = uploaded
        row["day"] = day
        rows.append(row)
    rows.sort(key=lambda row: row.pop("_at"), reverse=True)
    key = today.strftime("%Y-%m-%d")
    from app.services import mobile_works_pay
    points = mobile_works_pay.summary(tasks_root, owner, now=now, zone=zone, sync=False)
    return {
        "today_points": points["today"]["amount"],
        "period_points": points["balance"],
        "points_since": points.get("period_start"),
        "uploader": (names(owner) if names else "") or works.mask(owner),   # 名字；没起名字才是打码工号
        "mine": owner == user.get("employee_id"),
        "today": counts[key],
        "week": sum(counts.values()),
        "shared": shared,
        # 这一周有分数的作品的平均分；分平台剪辑、手工剪辑各算一个
        "score_avg": _average([value for values in scores.values() for value in values]),
        "score_by": [{"made": made, "avg": _average(values), "count": len(values)} for made, values in scores.items()],
        "last_minutes_ago": rows[0]["minutes_ago"] if rows else None,
        "days": [{"day": date.strftime("%Y-%m-%d"),
                  "label": "今天" if date == today else WEEKDAYS[date.weekday()],
                  "count": counts[date.strftime("%Y-%m-%d")]} for date in dates],
        "grades": [{"level": level, "count": grades[level]} for level in works.GRADES],
        "keep_days": works.KEEP_DAYS,
        "upload_keep_days": works.UPLOAD_KEEP_DAYS,
        "works": rows,
    }


def routes(api, names):
    """``names`` 是 mobile_works.routes 里的名字查询工厂。要排在 ``/works/{work_id}`` 前面注册，否则 ``/works/profile`` 会被当成作品编号。"""
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    @api._endpoint
    async def my_profile(request):
        user = await api._user(request)
        return JSONResponse(await run_in_threadpool(
            lambda: profile(api._tasks_root(), user, user["employee_id"], names=names())))

    @api._endpoint
    async def uploader_profile(request):
        user = await api._user(request)

        def run():
            folder = api._task_folder(request.path_params["work_id"])
            if (not folder.is_dir() or not works.is_work(folder)
                    or works._expires_at(folder, works._read(folder / works.WORK)) <= time.time()):
                raise api.ApiError("作品不存在，或已过保留期。", 404)
            owner = works._owner(folder)
            if not owner:
                raise api.ApiError("这条作品没有上传人信息。", 404)
            return profile(api._tasks_root(), user, owner, names=names())
        return JSONResponse(await run_in_threadpool(run))

    prefix = api.PREFIX
    return [
        Route(f"{prefix}/works/profile", my_profile, methods=["GET"]),
        Route(f"{prefix}/works/{{work_id}}/uploader", uploader_profile, methods=["GET"]),
    ]
