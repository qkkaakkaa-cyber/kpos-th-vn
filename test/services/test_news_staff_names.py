"""工号→名字：默认名「员工」、停用、查库出错都当作没名字。"""
import json
import time

from app.services import news_edit_status as status
from app.services import news_staff_names as staff


class Store:
    def __init__(self, users, fail=False):
        self.users, self.fail, self.calls = users, fail, 0

    def get_user(self, employee_id):
        self.calls += 1
        if self.fail:
            raise RuntimeError("db down")
        return self.users.get(employee_id)


def test_name_or_empty_and_one_lookup_per_code():
    store = Store({"MK-6612333": {"name": " 小  陈 "}, "MK-6612347": {"name": "员工"}, "MK-1": {"name": ""}})
    name = staff.resolver(store)
    assert [name("MK-6612333"), name("MK-6612347"), name("MK-1"), name("MK-404"), name(""), name(None)] == \
        ["小 陈", "", "", "", "", ""]
    name("MK-6612333")
    assert store.calls == 4


def test_lookup_failure_never_raises():
    assert staff.resolver(Store({}, fail=True))("MK-6612333") == ""


def job(root, owner, url, state="complete"):
    from app.models.const import TASK_STATE_COMPLETE, TASK_STATE_PROCESSING

    folder = root / f"{owner}-{state}"
    folder.mkdir()
    (folder / "news-owner").write_text(owner)
    (folder / "news-job-request.json").write_text(json.dumps({"news_source_url": url}))
    done = state == "complete"
    (folder / "news-job-status.json").write_text(json.dumps(
        {"state": TASK_STATE_COMPLETE if done else TASK_STATE_PROCESSING, "news_source_url": url}))
    if done:
        (folder / "final-1.mp4").write_bytes(b"0")


def test_edit_marks_use_names_and_fall_back_to_tails(tmp_path):
    url = "https://example.com/news/1"
    job(tmp_path, "MK-6612333", url)
    job(tmp_path, "MK-6612347", url)
    job(tmp_path, "MK-6612388", url, state="processing")
    names = {"MK-6612333": "小陈", "MK-6612388": "阿明"}
    index = status._index(tmp_path, time.time(), lambda code: names.get(code, ""))
    assert sorted(status.link_tails(index, url)) == sorted(["小陈", "47"])
    assert status.editing_tails(index, url) == ["阿明"]
    from app.services.news_brain import url_key
    who = {entry["who"] for entry in index.people[url_key(url)]}
    assert who == {"小陈", "MK-66***47", "阿明"}


def test_edit_marks_without_names_stay_tails(tmp_path):
    url = "https://example.com/news/2"
    job(tmp_path, "MK-6612333", url)
    assert status.link_tails(status._index(tmp_path, time.time()), url) == ["33"]


def test_name_opt_in_does_not_change_cached_legacy_marks(tmp_path):
    url = "https://example.com/news/3"
    job(tmp_path, "MK-6612333", url)
    assert status.link_tails(status.recent(tmp_path, names=lambda _: "小陈"), url) == ["小陈"]
    assert status.link_tails(status.recent(tmp_path), url) == ["33"]
