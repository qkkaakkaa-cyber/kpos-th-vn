"""Bilingual morning covers: six teasers, native Thai shaping, no invented footer data."""
from datetime import date,timedelta
from functools import lru_cache
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont,features
from app.utils import utils

MONTHS=('ม.ค.','ก.พ.','มี.ค.','เม.ย.','พ.ค.','มิ.ย.','ก.ค.','ส.ค.','ก.ย.','ต.ค.','พ.ย.','ธ.ค.')
DAYS=('วันจันทร์','วันอังคาร','วันพุธ','วันพฤหัสบดี','วันศุกร์','วันเสาร์','วันอาทิตย์')
LABELS={'politics':('时政','การเมือง'),'society':('社会','สังคม'),'economy':('经济','เศรษฐกิจ'),
        'community':('社区','ชุมชน'),'tourism':('旅游','ท่องเที่ยว'),'traffic':('交通','คมนาคม'),
        'weather':('天气','อากาศ'),'culture':('文化','วัฒนธรรม'),'world':('国际','โลก')}


def render(day:date,items:list[dict],destination:Path,*,language='zh')->Path:
    if len(items) not in (10,15):raise ValueError('早报需要10或15个已核实事件。')
    thai=language=='th'
    font=Path(utils.resource_dir('fonts'))/('NotoSansThai-Variable.ttf' if thai else 'SourceHanSansSC-Heavy.otf')
    logo=Path(utils.resource_dir('public/daily-fx'))/'logo.png'
    if not font.is_file() or not logo.is_file():raise ValueError('早报模板字体或台标缺失。')
    if thai and not features.check_feature('raqm'):raise ValueError('当前环境缺少泰语排版引擎，不能生成错位文字。')
    canvas=Image.new('RGB',(1080,1350));draw=ImageDraw.Draw(canvas)
    for y in range(1350):
        t=y/1349;draw.line((0,y,1079,y),fill=(round(54-36*t),round(19-10*t),round(103-61*t)))
    glow=Image.new('RGBA',canvas.size);g=ImageDraw.Draw(glow)
    for radius in range(560,0,-8):
        alpha=round((1-radius/560)*210);g.ellipse((1000-radius,-10-radius,1000+radius,-10+radius),fill=(255,186,68,alpha))
    canvas=Image.alpha_composite(canvas.convert('RGBA'),glow)
    grid=Image.new('RGBA',canvas.size);grid_draw=ImageDraw.Draw(grid)
    for y in range(0,1350,8):grid_draw.line((0,y,1080,y),fill=(224,203,255,20),width=1)
    canvas=Image.alpha_composite(canvas,grid).convert('RGB');draw=ImageDraw.Draw(canvas)
    for radius in (310,400,490):draw.ellipse((1060-radius,-40-radius,1060+radius,-40+radius),outline='#795b70',width=1)
    @lru_cache(maxsize=64)
    def face(size):
        f=ImageFont.truetype(str(font),size,layout_engine=ImageFont.Layout.RAQM if thai else ImageFont.Layout.BASIC)
        if thai:
            try:f.set_variation_by_name('Bold')
            except ValueError:pass
        return f
    def text(x,y,value,size,color='white',width=None,min_size=25):
        while True:
            f=face(size)
            if width is None or draw.textlength(value,font=f)<=width:break
            size-=1
            if size<min_size:raise ValueError('封面标题过长，请按自然短语缩短分行。')
        draw.text((x,y),value,font=f,fill=color,anchor='lt')
    icon=Image.open(logo).convert('RGBA').resize((105,105),Image.Resampling.LANCZOS)
    canvas.paste(icon,(49,43),icon)
    text(176,72,'THAIS NEWS' if thai else '泰国中文社',43,width=730)
    text(48,186,'ข่าวเช้า' if thai else '早报',148 if thai else 170,width=495)
    text(585,186,'MORNING BRIEF',37,'#ffe05c',width=450)
    text(581,242,f'{day.day} {MONTHS[day.month-1]}' if thai else f'{day.month}月{day.day}日',67,width=455)
    text(584,324,f'พ.ศ. {day.year+543} · {DAYS[day.weekday()]}' if thai else f'{day.year} · 星期'+ '一二三四五六日'[day.weekday()],33,width=445)
    tag=f'6 ข่าวเด่น · ฉบับเต็ม {len(items)} ข่าวในโพสต์' if thai else f'6条精选 · 展开正文看完整{len(items)}条'
    draw.rounded_rectangle((48,388,980,451),31,fill='#ffdf4b')
    text(72,404,tag,35,'#2d154c',width=880)
    draw.rounded_rectangle((48,474,1032,1130),30,fill='#ffffff')
    for index,item in enumerate(items[:6],1):
        y=495+(index-1)*103
        if index>1:draw.line((81,y-12,1003,y-12),fill='#e7e2ef',width=2)
        draw.rounded_rectangle((80,y+12,137,y+71),15,fill='#360b5b' if index<=3 else '#eee8f6')
        text(94,y+26,str(index),34,'white' if index<=3 else '#452363')
        label=LABELS.get(item.get('category'),LABELS['society'])[1 if thai else 0]
        draw.rounded_rectangle((882,y+22,1008,y+65),10,fill='#f0ebf7')
        text(894,y+31,label,26,'#654885',width=104,min_size=20)
        title=str(item['headline']).strip()
        if thai:
            lines=item.get('cover_lines') or [title]
            if not 1<=len(lines)<=2:raise ValueError('泰语封面最多两行，须按自然词组分行。')
        else:
            lines=['']
            for char in title:
                if draw.textlength(lines[-1]+char,font=face(40))>710:lines.append(char)
                else:lines[-1]+=char
            if len(lines)>2:raise ValueError('中文封面标题过长。')
        size=40 if len(lines)==1 else 34
        for line_number,line in enumerate(lines):
            text(164,y+(30 if len(lines)==1 else 4)+line_number*42,line,size,'#21142f',width=710)
    previous=day-timedelta(days=1)
    footer=(f'สรุปข่าววันที่ {previous.day} {MONTHS[previous.month-1]} · News Brain' if thai
            else f'昨日{previous.month}月{previous.day}日热点 · 基于新闻大脑报道热度')
    text(49,1174,footer,26,'#dfd1ec',width=980)
    text(49,1226,'อ่านพาดหัวพร้อมรายละเอียดในโพสต์' if thai else '每天一分钟 · 读懂泰国热点',28,width=970)
    text(49,1291,'06:30 น. · ภาษาไทย' if thai else '07:00 · 中文早报',27,'#ded0ec',width=680)
    text(815,1285,'THAIS.COM',31,width=220)
    destination.parent.mkdir(parents=True,exist_ok=True);canvas.save(destination,'PNG',optimize=True)
    return destination
