"""Market context, not a public-holiday/working-day calculator.

Festival dates are celebration dates, never substituted bank-holiday dates.
Preparation offsets are editable planning assumptions, not measured lead times.
No live network access or guessed future Amazon campaign dates.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

SITES = {"UK": "英国", "DE": "德国", "FR": "法国", "IT": "意大利", "ES": "西班牙",
         "NL": "荷兰", "BE": "比利时", "PL": "波兰", "SE": "瑞典", "IE": "爱尔兰",
         "US": "美国", "CA": "加拿大", "AU": "澳洲"}
REVIEWED_ON = "2026-10-26"
SOURCES = {
    "UK": "https://www.gov.uk/bank-holidays",
    "US": "https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/",
    "CA": "https://www.canada.ca/en/library-archives/services/public/visit/holiday-closures.html",
    "AU": "https://www.nsw.gov.au/about-nsw/public-holidays",
    "FR": "https://www.service-public.gouv.fr/particuliers/vosdroits/F24496",
    "BE": "https://employment.belgium.be/en/themes/international/posting/working-conditions-be-respected-case-posting-belgium/public-holidays",
    "NL": "https://business.gov.nl/staff/terms-of-employment/public-holidays-in-the-netherlands/",
    "IE": "https://www.workplacerelations.ie/en/what_you_should_know/public-holidays/",
}


def site_code(shop: str) -> str:
    """Region EU/NA is not a country. Only accept an exact supported suffix."""
    suffix = str(shop or "").strip().rsplit("-", 1)[-1].upper()
    return "UK" if suffix == "GB" else suffix if suffix in SITES else "UNKNOWN"


def easter(year: int) -> date:
    
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    return date(year, (h + l - 7 * m + 114) // 31, (h + l - 7 * m + 114) % 31 + 1)


def nth_weekday(year: int, month: int, weekday: int, nth: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (nth - 1))


def season_context(site: str, day: date) -> dict:
    if site not in SITES:
        return {"season": "待确认", "hemisphere": "未知", "note": "站点未识别，不套用季节或节日规则。"}
    season = ("冬季", "春季", "夏季", "秋季")[(day.month % 12) // 3]
    if site == "AU":
        season = {"冬季": "夏季", "春季": "秋季", "夏季": "冬季", "秋季": "春季"}[season]
    return {"season": season, "hemisphere": "南半球" if site == "AU" else "北半球",
            "note": ("按温带气象季节；澳洲北部应结合雨季/旱季和目的地区域，不代表实时天气。"
                     if site == "AU" else "按气象季节提供背景；气温、降雨及开学时间仍需按地区核实。"),
            "source": "https://www.bom.gov.au/news-and-media/solstices-equinoxes-and-the-seasons"}


def market_calendar(site: str, as_of: date, *, horizon: int = 120,
                    production_days: int = 10, transit_days: int = 45,
                    buffer_days: int = 14) -> dict:
    season = season_context(site, as_of)
    if site not in SITES:
        return {"site": site, "context": season, "events": [], "notices": ["未识别站点，不生成当地节日。"]}
    events = []
    finish = as_of + timedelta(days=horizon)

    def add(day: date, title: str, tags: list[str], kind="festival", source=None, status="规则日期", end_day=None):
        if not (as_of <= day <= finish or (end_day and day <= as_of <= end_day)):
            return
        arrival = day - timedelta(days=buffer_days)
        dispatch = arrival - timedelta(days=transit_days)
        production = dispatch - timedelta(days=production_days)
        events.append({"id": f"{site}:{day}:{title}", "site": site, "title": title,
                       "date": day.isoformat(), "endDate": end_day.isoformat() if end_day else None,
                       "daysAway": (day - as_of).days,
                       "kind": kind, "dateStatus": status, "tags": tags,
                       "arrivalBy": arrival.isoformat(), "dispatchBy": dispatch.isoformat(),
                       "prepareBy": production.isoformat(),
                       "planningStatus": ("当季窗口，优先核对现货" if end_day and day <= as_of else
                                          "准备窗口已过，优先核对现货" if production < as_of else "可评估备货"),
                       "source": source or SOURCES.get(site, SOURCES["UK"]), "reviewedOn": REVIEWED_ON})

    season_tags = {"春季": ["园艺", "花园", "gardening", "garden"],
                   "夏季": ["泳", "沙滩", "防晒", "swim", "beach", "sunshade"],
                   "秋季": ["落叶", "秋季", "autumn", "fall decor"],
                   "冬季": ["保暖", "手套", "围巾", "winter", "thermal", "scarf"]}
    for year in range(as_of.year - 1, finish.year + 1):
        for month in (3, 6, 9, 12):
            begin = date(year, month, 1)
            end_month = month + 3
            end = date(year + (end_month > 12), (end_month - 1) % 12 + 1, 1) - timedelta(days=1)
            local_season = season_context(site, begin)["season"]
            add(begin, f"{local_season}消费窗口（温带季节参考）", season_tags[local_season], "season",
                "https://www.bom.gov.au/news-and-media/solstices-equinoxes-and-the-seasons",
                "气象季节，需结合目的地区域", end_day=end)
    for year in range(as_of.year, finish.year + 1):
        add(date(year, 1, 1), "元旦", ["派对", "装饰", "party", "decoration"])
        add(easter(year), "复活节", ["复活节", "兔", "彩蛋", "easter", "bunny", "egg"])
        if site == "UK":
            add(easter(year) - timedelta(days=21), "英国母亲节", ["母亲", "礼物", "mother", "gift"],
                source="https://www.churchofengland.org/media/stories-and-features/mothering-sunday-what-are-its-origins-church")
        add(date(year, 12, 25), "圣诞节", ["圣诞", "礼物", "christmas", "gift"])
        
        add(date(year, 10, 31), "万圣节消费节点", ["万圣", "装扮", "halloween", "costume"], "retail",
            "https://www.aboutamazon.com/news/retail/amazon-prime-big-deals-day-2026-when-october-6-7", "固定消费节点")
        black_friday = nth_weekday(year, 11, 3, 4) + timedelta(days=1)
        add(black_friday, "黑五消费节点（非平台官宣档期）", [], "retail", SOURCES["US"], "按感恩节次日推算")
        add(black_friday + timedelta(days=3), "网一消费节点（非平台官宣档期）", [], "retail", SOURCES["US"], "按黑五后周一推算")
        if site == "US":
            add(nth_weekday(year, 5, 6, 2), "美国母亲节", ["母亲", "礼物", "mother", "gift"],
                source="https://uscode.house.gov/us/usc/119-124/t36/s117/")
            add(nth_weekday(year, 11, 3, 4), "美国感恩节", ["餐桌", "聚会", "thanksgiving", "table", "dinner"])
            add(date(year, 7, 4), "美国独立日", ["派对", "旗", "party", "flag"])
        if site == "CA":
            add(nth_weekday(year, 10, 0, 2), "加拿大感恩节", ["餐桌", "聚会", "thanksgiving", "table"])
            add(date(year, 7, 1), "加拿大国庆日", ["派对", "旗", "party", "flag"])
        if site in {"UK", "IE", "CA", "AU"}:
            add(date(year, 12, 26), "节礼日", ["礼物", "gift"], "festival")
        if site == "AU":
            add(date(year, 1, 26), "澳大利亚日", ["户外", "派对", "outdoor", "party"])
            add(date(year, 4, 25), "澳新军团日", [], "festival")
        if site == "IE":
            add(date(year, 3, 17), "圣帕特里克节", ["绿色", "派对", "patrick", "green", "party"])
        if site == "FR":
            add(date(year, 7, 14), "法国国庆日", ["派对", "旗", "party", "flag"])
        if site == "BE":
            add(date(year, 7, 21), "比利时国庆日", ["派对", "旗", "party", "flag"])
        if site == "NL":
            kings_day = date(year, 4, 27)
            if kings_day.weekday() == 6:
                kings_day -= timedelta(days=1)
            add(kings_day, "荷兰国王节", ["橙", "派对", "orange", "party"])
        
        lunar_new_year = {2026: date(2026, 2, 17), 2027: date(2027, 2, 6)}.get(year)
        if lunar_new_year:
            add(lunar_new_year, "供应端春节节点（工厂停复工待核实）", [], "supply",
                "https://www.gov.hk/en/about/abouthk/holiday/index.htm", "农历节日，非供应商停工承诺")
    events.sort(key=lambda item: (item["date"], item["title"]))
    return {"site": site, "context": season, "events": events,
            "assumptions": {"productionDays": production_days, "transitDays": transit_days, "bufferDays": buffer_days},
            "notices": ["倒排时间采用本页填写的情景参数，未读取实际供应商或航线承诺。",
                        "节庆日期与补休日分开；此日历不用于承诺物流停运或当地法定休假。",
                        "Prime Day、开学季、地方节庆、天气与供应商春节停复工尚需独立核实，不推算平台未来档期。",
                        "日历提供需求背景，不直接给销量乘增长系数。"]}


def relevant_events(name: str, category: str, events: list[dict]) -> list[dict]:
    haystack = f"{name} {category}".casefold()
    return [event for event in events if any(
        (tag in haystack if not tag.isascii() else re.search(r"\b" + re.escape(tag) + r"\w*\b", haystack))
        for tag in event["tags"])]
