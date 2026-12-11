"""A public Thai newsroom post is an approved Facebook source, copied verbatim."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

VERSION = 2


def canonical(value, *, host="thais.com"):
    try:
        parts = urlsplit(str(value or ''))
        if (parts.scheme != 'https' or parts.hostname not in {host, 'www.' + host}
                or parts.username or parts.password or parts.port not in (None, 443)):
            return ''
        match = re.fullmatch(r'/news-(\d+)/?', parts.path)
        return f'https://{host}/news-{match[1]}/' if match else ''
    except ValueError:
        return ''


def is_candidate(candidate):
    return (candidate.get('kind') in {'routine', 'breaking'}
            and bool(candidate.get('own')) and bool(canonical(candidate.get('source_url'))))


def published_at(post):
    from app.services import postiz_auto_rules as policy
    value = post.get('date_gmt')
    if value:
        try:
            at = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
            return at.astimezone(timezone.utc) if at.tzinfo else at.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return policy.stamp(post.get('date'))


def _read_post(url, *, host="thais.com"):
    from app.services import news, postiz_auto_rules as policy
    link = canonical(url, host=host)
    if not link:
        raise policy.AutoReject('不是本工作区的公开文章地址。')
    post_id = int(re.search(r'news-(\d+)', link)[1])
    raw, _ = news._fetch(f'https://{host}/wp-json/wp/v2/posts/{post_id}?_embed',
                         news_source=True, limit=4_000_000, timeout=(4, 12))
    post = json.loads(raw)
    if (not isinstance(post, dict) or post.get('id') != post_id or post.get('status') != 'publish'
            or canonical(post.get('link'), host=host) != link or (post.get('content') or {}).get('protected')):
        raise policy.AutoReject('官网文章尚未公开或已撤下，未同步。')
    return post


def _fingerprint(candidate, prepared):
    snapshot = {key: prepared.get(key) for key in
                ('title', 'body', 'message', 'images', 'image_checks', 'source_urls', 'source_checks', 'policy_version')}
    snapshot['candidate_url'] = canonical(candidate.get('source_url'))
    snapshot['site_sync'] = {key: value for key, value in (prepared.get('site_sync') or {}).items()
                             if key != 'fingerprint'}
    return sha256(json.dumps(snapshot, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def checked(candidate, prepared, policy_version):
    site = prepared.get('site_sync') or {}
    link = canonical(candidate.get('source_url'))
    if (not is_candidate(candidate) or site.get('version') != VERSION or site.get('status') != 'publish'
            or not link or site.get('url') != link or prepared.get('source_urls') != [link]
            or prepared.get('policy_version') != policy_version or not prepared.get('body')
            or not isinstance(prepared.get('images'), list) or not prepared['images']):
        return False
    if site.get('body_sha256') != sha256(prepared['body'].encode()).hexdigest():
        return False
    return site.get('fingerprint') == _fingerprint(candidate, prepared)


def prepare(candidate, previous, moment, policy_version, photo_check):
    from app.services import news, postiz_auto_rules as policy
    post = _read_post(candidate['source_url'])
    link = canonical(post['link'])
    title = news._plain(post['title']['rendered'])
    body = news._plain(post['content']['rendered'])
    at = published_at(post)
    if not title or len(body) < 40 or at is None:
        raise policy.AutoReject('官网原稿内容或发布日期不完整，暂未同步。')
    if not timedelta(0) <= moment - at <= timedelta(hours=24):
        raise policy.AutoReject('官网文章不在过去24小时的同步范围内。')
    if policy.promotional_tourism(title, body[:600]):
        raise policy.AutoReject('按现有选题设置，不同步旅游景点介绍或攻略。')
    featured = post.get('_embedded', {}).get('wp:featuredmedia', [])
    photo_urls = [featured[0]['source_url']] if featured and featured[0].get('source_url') else []
    photo_urls += news._image_urls(news._HTML(post['content']['rendered']).root, link)
    if not photo_urls:
        raise policy.AutoReject('官网文章没有可用新闻图片，暂不同步Facebook；不发送纯文字帖。')
    lead = '\n'.join(body.splitlines()[:2])[:850]
    images, image_checks = photo_check(
        [{'id': 'own', 'title': title, 'text': lead, 'images': news._deduplicate_images(photo_urls), 'own': True}],
        title, site_main_event=True,
    )
    if not images:
        raise policy.AutoReject('没有通过主事件核对的配图，暂不同步Facebook。')
    message = title + '\n\n' + body
    if not re.search(r'泰国中文社\s*\d{1,2}月\d{1,2}日报道', body):
        day = at.astimezone(policy.ZONE)
        message += '\n\n泰国中文社' + f'{day.month}月{day.day}日报道'
    if not message.rstrip().endswith('#泰国中文社'):
        message += '\n#泰国中文社'
    prepared = {'title': title, 'body': body, 'message': message, 'images': images,
                'image_checks': image_checks,
                'category': 'society', 'source_urls': [link],
                'source_checks': [{'id': 'own', 'url': link, 'title': title,
                                   'text_sha256': sha256(body.encode()).hexdigest()}],
                'policy_version': policy_version,
                'previous_hash': sha256(previous.encode()).hexdigest(),
                'china_related': policy.china_related(title, body),
                'editorial_topic': policy.editorial_topic(title, body[:1200]),
                'site_sync': {'version': VERSION, 'status': 'publish', 'url': link,
                              'post_id': post['id'], 'published_at': at.isoformat(),
                              'checked_at': moment.isoformat(),
                              'body_sha256': sha256(body.encode()).hexdigest()}}
    prepared['site_sync']['fingerprint'] = _fingerprint(candidate, prepared)
    return prepared


def recent(moment):
    """Scan the published archive beyond the app's twenty-item latest feed."""
    from app.services import news, postiz_auto_rules as policy
    rows = []
    floor = moment - timedelta(hours=24)
    for page in range(1, 4):
        raw, _ = news._fetch('https://thais.com/wp-json/wp/v2/posts?per_page=100&page=' + str(page)
                             + '&status=publish&orderby=date&order=desc'
                             + '&_fields=id,status,date,date_gmt,link,title,excerpt',
                             news_source=True, limit=3_000_000, timeout=(4, 12))
        posts = json.loads(raw)
        if not isinstance(posts, list):
            raise ValueError('Published archive unavailable')
        for post in posts:
            at = published_at(post)
            link = canonical(post.get('link'))
            if (post.get('status') != 'publish' or not link or at is None
                    or not floor <= at <= moment + timedelta(minutes=5)):
                continue
            title = news._plain(post.get('title', {}).get('rendered', ''))
            summary = news._plain(post.get('excerpt', {}).get('rendered', ''))
            if not title or policy.promotional_tourism(title, summary):
                continue
            rows.append({'url': link, 'date': at.isoformat(), 'title': title,
                         'summary': summary, 'site_post_id': post['id']})
        dates = [published_at(post) for post in posts]
        if len(posts) < 100 or any(at and at < floor for at in dates):
            break
    return rows
