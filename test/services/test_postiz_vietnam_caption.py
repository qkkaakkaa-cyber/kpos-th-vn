from app.services.postiz_vietnam_news import facebook_caption


def test_facebook_caption_omits_links_and_uses_one_newsroom_tag():
    title = "越南南定省经济区规划获批"
    body = (
        f"{title}\n规划划分为三个发展分区。\n"
        "原文：https://yuenan.com/news-450966/\n"
        "相关报道 www.yuenan.com/news-450966/\n#越南中文社"
    )

    assert facebook_caption(title, body) == f"{title}\n\n规划划分为三个发展分区。\n\n#越南中文社"


def test_facebook_caption_splits_long_paragraph_at_sentence_boundaries():
    first = "第一区建设都市服务和旅游区，" + "设置休闲与公共服务空间，" * 8 + "完善交通。"
    second = "第二区发展辅助工业和城市服务。"

    assert facebook_caption("经济区规划", first + second).split("\n\n") == [
        "经济区规划", first, second, "#越南中文社",
    ]
