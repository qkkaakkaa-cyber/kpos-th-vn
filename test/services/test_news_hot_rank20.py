from pathlib import Path
import pytest
from app.services import news_feed,mobile_api


@pytest.mark.parametrize('style,text,expected',[
 ('rank-change--up','▲较上次上升2名',('up',2)),
 ('rank-change--down','▼较上次下降3名',('down',3)),
 ('rank-change--same','—与上次排名相同',('same',0)),
 ('rank-change--new','新上榜',('new',0)),
 ('rank-change--up','没有幅度',('',0)),
])
def test_rank_markers_follow_website_data(style,text,expected):
 page=f'''<main data-hot-page data-ranking-snapshot="snapshot"><section id="hot-day">
 <li class="tn-hot-item"><h3><a href="https://thais.com/news-9/">热点新闻</a></h3>
 <span class="tn-hot-media">12家媒体</span><span class="rank-change {style}">{text}</span></li>
 </section><section id="hot-week"></section></main>'''
 row=news_feed.parse_hot_page(page)['day'][0]
 assert (row['move'],row['move_by'])==expected
 assert row['media_count']==12
 api=mobile_api._feed_row(row)
 assert api['media_count']==12 and (api['move'],api['move_by'])==expected


def test_unknown_rank_values_are_not_fabricated_for_latest_articles():
 api=mobile_api._feed_row({'title':'最新文章','url':'https://thais.com/news-9/','media':'泰国中文社'})
 assert api['media_count']==0 and api['move']=='' and api['move_by']==0
 assert news_feed._media_count('过去24小时更新')==0


@pytest.mark.parametrize('values',[
 {'media_count':True,'move':'up','move_by':-3},
 {'media_count':'12','move':'invented','move_by':'NaN'},
 {'media_count':500000,'move':None,'move_by':None},
])
def test_bad_metadata_cannot_break_the_feed_endpoint(values):
 row=mobile_api._feed_row({'title':'新闻','url':'https://thais.com/news-9/',**values})
 assert row['media_count']==0 and row['move_by']==0


def test_current_website_snapshot_exposes_numeric_counts_and_only_known_moves():
 raw=Path('deployment/hot-rank20-20261109/hot-page.html').read_text()
 parsed=news_feed.parse_hot_page(raw)
 assert parsed['day'] and parsed['week']
 for period in ['day','week']:
  for row in parsed[period]:
   assert type(row['media_count']) is int and row['media_count']>=0
   assert row['move'] in {'','up','down','same','new'}
