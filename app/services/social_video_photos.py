"""Public TikTok photo posts: ordered images in a size-bounded ZIP."""
import re
from collections import OrderedDict
import time
import zipfile
from pathlib import Path
from urllib.parse import urlparse, urljoin
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError
from fastapi import HTTPException
from yt_dlp.extractor.tiktok import TikTokIE
from yt_dlp.utils import ExtractorError

LIMIT = 1024 ** 3
_PHOTO_CACHE = OrderedDict()
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def valid_host(url, domains):
    p = urlparse(url); h = (p.hostname or '').lower()
    return (p.scheme == 'https' and not p.username and not p.password
            and p.netloc.lower() == h and any(h == d or h.endswith('.'+d) for d in domains))

def canonical(url):
    opener = build_opener(NoRedirect())
    for _ in range(6):
        if not valid_host(url, ('tiktok.com',)):
            raise HTTPException(400, '请粘贴单个 TikTok 视频或图集链接')
        p = urlparse(url)
        if re.fullmatch(r'/@[\w.-]+/(?:photo|video)/\d+/?', p.path):
            return 'https://www.tiktok.com' + p.path.rstrip('/')
        if p.hostname not in ('vt.tiktok.com','vm.tiktok.com') and not p.path.startswith('/t/'):
            raise HTTPException(400, '请粘贴单个 TikTok 视频或图集链接')
        try:
            with opener.open(Request(url, headers={'User-Agent':'Mozilla/5.0'}), timeout=15) as r:
                location = r.headers.get('Location')
        except HTTPError as e:
            location = e.headers.get('Location') if e.code in (301,302,303,307,308) else None
            e.close()
        if not location:
            raise HTTPException(400, 'TikTok 分享链接暂时无法打开，请使用完整链接')
        url = urljoin(url, location)
    raise HTTPException(400, 'TikTok 分享链接跳转过多')

def photo_info(ydl, url):
    if '/photo/' not in urlparse(url).path:
        return None
    cached = _PHOTO_CACHE.get(url)
    if cached and time.monotonic()-cached[0] < 300:
        return dict(cached[1])
    video_id = urlparse(url).path.rstrip('/').rsplit('/',1)[1]
    extractor = TikTokIE(ydl)
    try:
        data, status = extractor._extract_web_data_and_status(url.replace('/photo/','/video/',1),video_id)
    except ExtractorError:
        data, status = {}, -1
    data = data or {}
    if any(data.get(key) for key in ('privateItem','secret','forFriend')):
        raise HTTPException(403, '这条图集为私密或仅好友可见内容，无法下载')
    images = (data.get('imagePost') or {}).get('images') or []
    source = 'tiktok'
    if status or not images:
        raise HTTPException(400, 'TikTok 暂未提供这条公开图集的图片，请稍后重试')
    if len(images) > 40:
        raise HTTPException(400, '单次最多下载40张图片')
    urls = []
    for image in images:
        candidates = (image.get('imageURL') or {}).get('urlList') or []
        candidates = [u for u in candidates if valid_host(u, ('tiktokcdn.com','tiktokcdn-us.com','tiktokcdn-eu.com','byteoversea.com','ibytedtos.com','byteimg.com','muscdn.com'))]
        if not candidates:
            raise HTTPException(400, 'TikTok 图片地址暂不可用')
        urls.append(candidates)
    info = {'platform':'tiktok','media_type':'photos','photo_count':len(urls),'title':data.get('desc') or 'TikTok photos '+video_id,
            'description':data.get('desc') or '',
            'uploader':(data.get('author') or {}).get('uniqueId'),'duration':None,'thumbnail':urls[0][0],
            'webpage_url':url,'qualities':[],'_photo_urls':urls,'_source':source,'id':video_id}
    _PHOTO_CACHE[url] = (time.monotonic(), info)
    _PHOTO_CACHE.move_to_end(url)
    while len(_PHOTO_CACHE)>128: _PHOTO_CACHE.popitem(last=False)
    return dict(info)

class PhotoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not valid_host(newurl, ('tiktokcdn.com','tiktokcdn-us.com','tiktokcdn-eu.com','byteoversea.com','ibytedtos.com','byteimg.com','muscdn.com')):
            raise HTTPException(400, 'TikTok 图片跳转地址无效')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def image_ext(header):
    if header.startswith(b'\xff\xd8\xff'): return 'jpg'
    if header.startswith(b'\x89PNG\r\n\x1a\n'): return 'png'
    if header.startswith(b'RIFF') and header[8:12] == b'WEBP': return 'webp'
    if header[4:8] == b'ftyp' and (b'avif' in header[:40] or b'avis' in header[:40]): return 'avif'
    raise HTTPException(400, 'TikTok 返回的文件不是有效图片')

def download_photos(info, directory, limit=None):
    limit = min(LIMIT, limit if limit is not None else LIMIT)
    path = Path(directory)/('TikTok-'+info['id']+'-photos.zip')
    started=time.monotonic();total=0;opener=build_opener(PhotoRedirect())
    try:
        with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_STORED) as archive:
            for index, candidates in enumerate(info['_photo_urls'],1):
                last_error=None
                for url in candidates:
                    # Try an alternative TikTok CDN only when opening fails.
                    try:
                        response=opener.open(Request(url,headers={'User-Agent':'Mozilla/5.0','Referer':'https://www.tiktok.com/'}),timeout=20)
                        break
                    except (OSError,HTTPError) as e: last_error=e
                else:
                    raise HTTPException(400, 'TikTok 图片下载失败，请稍后重试') from last_error
                with response:
                    length=int(response.headers.get('Content-Length') or 0)
                    if total+length > limit: raise HTTPException(413,'图集超过下载大小上限')
                    first=response.read(65536);ext=image_ext(first)
                    with archive.open(f'{index:03d}.{ext}','w') as dest:
                        chunk=first
                        while chunk:
                            total+=len(chunk)
                            if total > limit or path.stat().st_size+len(chunk)+65536 > limit:
                                raise HTTPException(413,'图集超过下载大小上限')
                            if time.monotonic()-started > 240: raise HTTPException(400,'图集下载超时，请稍后重试')
                            dest.write(chunk);chunk=response.read(65536)
        if path.stat().st_size > limit: raise HTTPException(413,'图集超过下载大小上限')
        return {'path':str(path),'name':path.name,'size':path.stat().st_size}
    except Exception:
        path.unlink(missing_ok=True)
        raise
