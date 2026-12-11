"""Thai newsroom narration must explain the story within the usable footage."""
import math
import re

FRAUD = re.compile(r"诈骗|传销|庞氏|电诈|骗局|แชร์ลูกโซ่|หลอกลวง|ฉ้อโกง")
THAI_MIN_NARRATION_SECONDS = 20


def target(article, requested, *, available=None):
    """Plan within the editor's limit and usable footage, never expand to fill footage."""
    if available is not None and available < THAI_MIN_NARRATION_SECONDS:
        raise ValueError("可用视频不足20秒，请补充同一事件的素材后再制作。")
    requested = max(THAI_MIN_NARRATION_SECONDS, int(requested or available or 45))
    if FRAUD.search(str(article.get('title', '')) + str(article.get('text', ''))):
        requested = max(45, requested)
    return min(requested, int(available)) if available is not None else requested


def minimum_seconds(article, seconds):
    """Text planning estimate, not a hard minimum for synthesized audio."""
    floor = 40 if seconds >= 40 and FRAUD.search(str(article.get('title', '')) + str(article.get('text', ''))) else THAI_MIN_NARRATION_SECONDS
    return min(seconds, max(floor, seconds * .85))


def minimum_characters(article, seconds, rate=1.05):
    return math.ceil(minimum_seconds(article, seconds) * 4.2 * min(1.5, max(.8, float(rate or 1.05))))


def instruction(article, seconds, rate=1.05):
    count = minimum_characters(article, seconds, rate)
    return (f"\n制作规则：口播按约{seconds}秒规划，最终中文正文与署名合计至少{count}字；"
            "不能把充分的原文压成十几秒摘要。先讲最新结果，再交代人物身份、地点、经过、手法、金额性质和警方进展，"
            "只写原文能核实的内容。有核实的完整姓名就保留完整姓名；只有姓氏且来源明确中国国籍和性别时写中国籍×姓男子/女子，不写刘某或李某，不编造全名、国籍或性别。"
            "例如来源只有Li且明确中国籍女性时，内部写中国籍李（Li）姓女子，配音读李，字幕保留Li；原拼写大小写照留，国籍、性别和姓氏均以来源为准。"
            "诈骗类把培训或投资名义、如何收费或拉人、嫌疑人的角色和追查结果讲清。"
            "不能靠重复、空话、放慢语速或填充静帧凑时长；原文资料不够则停止并提示补充资料。")


def validate(script, article, seconds, rate=1.05):
    count = len(re.sub(r'\s+', '', script))
    needed = minimum_characters(article, seconds, rate)
    if count < needed:
        raise ValueError(f"口播信息过短：仅{count}字，约{seconds}秒的稿件至少需要{needed}字。请根据原文补充关键经过后再生成。")


def complete(script, article, seconds, rate, revise):
    """One source-grounded expansion at most; never silently accept a short fallback."""
    try:
        validate(script, article, seconds, rate)
        return script
    except ValueError:
        expanded = revise(script, instruction(article, seconds, rate))
        validate(expanded, article, seconds, rate)
        return expanded


def audio_minimum(params, site_host):
    """Return the floor only for jobs that actually add Thai newsroom narration."""
    if site_host != 'thais.com':
        return None
    if getattr(params, 'news_subtitle_only', False):
        has_narration = bool((getattr(params, 'news_manual_text', None) or '').strip())
    else:
        has_narration = any(getattr(params, flag, None) for flag in
                            ('news_source_url', 'news_manual_upload', 'news_review_id', 'news_deep'))
    if not has_narration or getattr(params, 'voice_volume', None) == 0:
        return None
    from app.services import voice

    if not getattr(params, 'custom_audio_file', None) and voice.is_no_voice(getattr(params, 'voice_name', None)):
        return None
    if getattr(params, 'news_deep', False) and getattr(params, 'news_deep_kind', 'deep') == 'deep':
        from app.services.news_deep import THAI_DEEP_MIN_SECONDS

        return THAI_DEEP_MIN_SECONDS * .95
    return THAI_MIN_NARRATION_SECONDS


def validate_audio(params, actual, site_host):
    minimum = audio_minimum(params, site_host)
    if minimum is None:
        return
    if not math.isfinite(actual) or actual <= 0:
        raise ValueError("口播时长无效，请重新生成配音。")
    if actual < minimum:
        if minimum != THAI_MIN_NARRATION_SECONDS:
            raise ValueError(f"深度口播实际只有{actual:.1f}秒，少于约2分钟。请补充能解释核心问题的材料后重新生成。")
        raise ValueError(f"口播实际只有{actual:.2f}秒，至少需要20秒。请根据原文补充已核实的经过后再生成。")


def validate_audio_file(params, audio_file, site_host):
    if audio_minimum(params, site_host) is not None:
        from app.services import voice

        # The renderer's duration estimate is rounded up. Check the written file.
        validate_audio(params, voice.get_audio_duration(audio_file), site_host)
