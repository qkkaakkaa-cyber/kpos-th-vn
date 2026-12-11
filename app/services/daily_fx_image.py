"""Official daily FX data and a deterministic, editable newsroom image template."""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

import httpx
from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.utils import utils

SOURCE = "https://www.thaifxrates.net/ER_CSV_EN.zip"
ARTICLE = "https://thais.com/exchange-rates/"
CURRENCIES = [
    ("CNY", "人民币", "cn", 1), ("USD", "美元", "us", 1),
    ("HKD", "港币", "hk", 1), ("TWD", "新台币", "tw", 1),
    ("SGD", "新加坡元", "sg", 1), ("MYR", "林吉特", "my", 1),
    ("JPY", "日元", "jp", 100), ("EUR", "欧元", "eu", 1),
    ("GBP", "英镑", "gb", 1),
]
TITLES = ["今日泰铢汇率｜9种货币一图看懂", "换汇前先看看：今日泰铢参考汇率",
          "人民币换泰铢是多少？今日9种货币参考价", "今日汇率速查｜人民币、美元等兑泰铢",
          "泰铢汇率早知道｜9种货币最新参考报价", "在泰生活实用表｜今日泰铢汇率",
          "收藏这张表：9种货币兑换泰铢参考价"]


def parse_quotes(content: bytes, today: date) -> dict:
    rows, bank_date = {}, None
    try:
        with ZipFile(BytesIO(content)) as archive:
            if len(archive.infolist()) > 20 or sum(f.file_size for f in archive.infolist()) > 2_000_000:
                raise ValueError("汇率文件异常过大。")
            for member in archive.infolist():
                match = re.fullmatch(r"ER_CSV([12])_(\d{4}-\d{2}-\d{2})\.csv", member.filename)
                if not match:
                    continue
                quoted = date.fromisoformat(match[2])
                if not 0 <= (today - quoted).days <= 7:
                    raise ValueError("官方报价日期异常，或超过7天未更新。")
                bank = match[1] == "1"
                if bank:
                    bank_date = quoted.isoformat()
                for line in archive.read(member).decode("utf-8-sig").splitlines():
                    parts = [piece.strip() for piece in line.split("|")]
                    code = parts[1] if len(parts) > 1 else ""
                    wanted = {item[0] for item in CURRENCIES if (item[0] != "TWD") == bank}
                    if code not in wanted:
                        continue
                    if len(parts) != (5 if bank else 4) or code in rows:
                        raise ValueError("官方汇率格式有变化。")
                    buy, sell = map(Decimal, parts[3:5] if bank else parts[2:4])
                    if not all(v.is_finite() for v in (buy, sell)) or buy <= 0 or sell < buy:
                        raise ValueError("官方汇率数值异常。")
                    rows[code] = {"buy": str(buy), "sell": str(sell), "date": quoted.isoformat(),
                                  "amount": 100 if code == "JPY" else 1}
    except (BadZipFile, UnicodeError, InvalidOperation) as exc:
        raise ValueError("官方汇率文件无法读取。") from exc
    if not bank_date or set(rows) != {item[0] for item in CURRENCIES}:
        raise ValueError("官方数据未包含全部9种货币。")
    return {"date": bank_date, "rows": rows}


def fetch_quotes(today: date) -> dict:
    with httpx.Client(timeout=20, follow_redirects=False) as client:
        with client.stream("GET", SOURCE) as reply:
            reply.raise_for_status()
            parts, size = [], 0
            for part in reply.iter_bytes():
                size += len(part)
                if size > 1_000_000:
                    raise ValueError("官方汇率文件异常过大。")
                parts.append(part)
    return parse_quotes(b"".join(parts), today)


def caption(day: date, quote: dict) -> str:
    return (f"{day.month}月{day.day}日 {TITLES[day.weekday()]}\n\n"
            f"截至{day.year}年{day.month}月{day.day}日08:00（泰国时间）的最新可得参考汇率。\n"
            "人民币、美元、港币、新台币、新加坡元、林吉特、日元、欧元、英镑兑泰铢。\n"
            "图中为参考买入价；日元按100日元，其他货币按1单位。\n\n"
            "查看完整买入、卖出价、来源数据日期及说明👇\n" + ARTICLE + "\n\n"
            "#泰国中文社 #泰铢汇率 #泰国生活")


def render(quote: dict, previous: dict | None, day: date, destination: Path) -> Path:
    assets = Path(utils.resource_dir("public/daily-fx"))
    font_path = Path(utils.resource_dir("fonts")) / "SourceHanSansSC-Heavy.otf"
    if not font_path.is_file():
        raise ValueError("汇率模板缺少中文字体。")
    image = Image.new("RGB", (1080, 1350))
    draw = ImageDraw.Draw(image)
    for y in range(1350):
        t = y / 1349
        draw.line((0, y, 1079, y), fill=(int(54 - 35*t), int(19 - 9*t), int(100 - 57*t)))
    for y in range(0, 1350, 7):
        draw.line((0, y, 1080, y), fill=(49, 29, 78))
    for x in range(650, 1200, 85):
        draw.line((x, 0, x-300, 280), fill=(76, 37, 125), width=5)

    def text(x, y, value, size, color="#ffffff", width=None):
        while True:
            font = ImageFont.truetype(str(font_path), size)
            if width is None or draw.textlength(value, font=font) <= width or size <= 14:
                break
            size -= 1
        draw.text((x, y), value, font=font, fill=color, anchor="lt")
        return draw.textlength(value, font=font)

    def flag(country, center, radius):
        size = radius*2
        icon = ImageOps.fit(Image.open(assets/(country+".png")).convert("RGB"), (size, size))
        mask = Image.new("L", (size, size)); ImageDraw.Draw(mask).ellipse((0, 0, size-1, size-1), fill=255)
        x, y = center
        draw.ellipse((x-radius-4, y-radius-4, x+radius+4, y+radius+4), fill="white")
        image.paste(icon, (x-radius, y-radius), mask)

    def delta(code, x, y, width=170):
        old = (previous or {}).get("rows", {}).get(code)
        if not old or old["date"] >= quote["rows"][code]["date"]:
            return text(x, y, "暂无对比", 22, "#88848d", width)
        change = (Decimal(quote["rows"][code]["buy"]) - Decimal(old["buy"])).quantize(Decimal("0.0001"))
        label = "— 持平" if change == 0 else ("▲ " if change > 0 else "▼ ") + f"{abs(change):.4f}"
        text(x, y, label, 25, "#8f8a92" if change == 0 else "#c9323d" if change > 0 else "#138562", width)

    logo = Image.open(assets/"logo.png").convert("RGBA").resize((140, 140), Image.Resampling.LANCZOS)
    image.paste(logo, (48, 45), logo)
    text(210, 53, "泰国中文社 · 每日汇率", 32, "#ffdd57")
    text(205, 105, "今日泰铢汇率", 88, width=827)
    draw.rounded_rectangle((48, 210, 563, 267), 29, fill="white")
    draw.rounded_rectangle((578, 210, 1032, 267), 29, outline="#ad94cd", width=2)
    weekdays = "一二三四五六日"
    text(68, 223, f"{day.year}年{day.month}月{day.day}日 星期{weekdays[day.weekday()]}", 30, "#2b0a52", 480)
    text(603, 224, "每日 08:00 · 泰国时间", 29, width=405)
    text(49, 284, f"截至 {day.isoformat()} 08:00（泰国时间）的最新可得参考汇率", 24, "#e0d6ea", 980)

    draw.rounded_rectangle((48, 328, 1032, 560), 25, fill="#ffe9a0")
    flag("cn", (133, 440), 64)
    text(225, 354, "1 人民币 CNY 兑", 37, "#705018")
    value = f"{Decimal(quote['rows']['CNY']['buy']):.4f}"
    length = text(220, 416, value, 111, "#2c0753", 527)
    text(235+length, 476, "泰铢", 39, "#2c0753", 140)
    text(823, 367, "较上次报价", 23, "#705018")
    delta("CNY", 823, 414)
    converted = (Decimal(quote["rows"]["CNY"]["buy"])*1000).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    text(697, 507, f"1000 人民币≈{converted:,.2f} 泰铢", 25, "#705018", 310)
    for index, (code, name, country, amount) in enumerate(CURRENCIES[1:]):
        x, y = 48+(index%2)*504, 580+(index//2)*157
        draw.rounded_rectangle((x, y, x+480, y+142), 23, fill="white")
        flag(country, (x+65, y+70), 44)
        text(x+126, y+19, f"{amount} {name} {code}", 28, "#5b4079", 337)
        value = f"{Decimal(quote['rows'][code]['buy']):.4f}"
        length = text(x+126, y+58, value, 51, "#251132", 270)
        text(x+134+length, y+84, "泰铢", 20, "#918d96", 63)
        delta(code, x+300, y+111)
    text(49, 1227, "▲ 外币升值（兑得泰铢更多）   ▼ 外币贬值 · 较上次有效报价", 22, "#d5ccdf", 984)
    text(49, 1264, "来源：泰国央行 · 平均电汇买入价；新台币为 LSEG 交叉买入价", 21, "#d5ccdf", 984)
    text(49, 1304, "仅供参考，以实际牌价为准；数据日期见官网。", 20, "#d5ccdf", 690)
    text(819, 1300, "THAIS.COM", 30, width=220)
    destination.parent.mkdir(parents=True, exist_ok=True)
    image.save(destination, "PNG", optimize=True)
    return destination
