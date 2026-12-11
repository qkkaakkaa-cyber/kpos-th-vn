"""工号 → 显示名字。

内部凡是「谁传的、谁剪的、谁发的」都显示建账号时填的名字，不再显示工号。
账号没起名字（还是默认的「员工」）、已停用或查不到时返回空串，由调用方退回打码工号或尾号。
"""
DEFAULT = "员工"


def resolver(store=None):
    """返回 ``name(employee_id) -> str``；同一次请求里查过的工号不重复查库。"""
    cache = {}
    box = [store]

    def name(employee_id):
        key = str(employee_id or "").strip()
        if not key:
            return ""
        if key not in cache:
            try:
                if box[0] is None:
                    from app.services.news_auth import StaffStore

                    box[0] = StaffStore()
                user = box[0].get_user(key)
            except Exception:                      # 名字只是显示用，查不到不能让列表打不开
                user = None
            label = " ".join(str((user or {}).get("name") or "").split())[:20]
            cache[key] = "" if label == DEFAULT else label
        return cache[key]
    return name
