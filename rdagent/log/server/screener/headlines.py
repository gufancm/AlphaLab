"""On-demand media headlines kept separate from formal issuer disclosures."""

import html
import re
from datetime import date, timedelta
from urllib.parse import urlsplit

import requests

from rdagent.log.server.team.plans import ResearchError

FEED = "https://vip.stock.finance.sina.com.cn/corp/view/vCB_AllNewsStock.php"
ENTRY = re.compile(r"""(\d{4}-\d{2}-\d{2})\s+\d\d:\d\d\s*<a\b[^>]*?href=['"]([^'"]+)['"][^>]*>([^<]+)</a>""", re.I)


def parse(page: str, end: str) -> list[dict]:
    start = (date.fromisoformat(end) - timedelta(days=59)).isoformat()
    matches = ENTRY.findall(html.unescape(page).replace("\xa0", " "))
    if not matches:
        raise ResearchError("未识别到新闻列表。请稍后重试。")
    result = []
    seen = set()
    for day, url, title in matches:
        if not start <= day <= end or url in seen:
            continue
        link = urlsplit(url)
        if link.scheme != "https" or link.netloc not in (
            "finance.sina.com.cn",
            "wap.cj.sina.cn",
            "stock.finance.sina.com.cn",
        ):
            continue
        seen.add(url)
        positive = re.search("增持|预增|中标|增长|扭亏|回购|上调", title)
        negative = re.search("减持|下滑|下跌|亏损|预亏|立案|下调|处罚", title)
        tag = "中性"
        if positive and not negative:
            tag = "偏积极"
        elif negative and not positive:
            tag = "偏消极"
        result.append(dict(day=day, title=title.strip()[:180], url=url, tag=tag))
        if len(result) == 6:
            break
    return result


def fetch(symbol: str, end: str) -> list[dict]:
    for page in range(1, 4):
        try:
            response = requests.get(FEED, params={"symbol": symbol.lower(), "Page": page}, timeout=(4, 8))
            response.raise_for_status()
        except requests.RequestException:
            raise ResearchError("新闻源暂不可用。") from None
        body = response.content.decode("gb18030", errors="replace")
        result = parse(body, end)
        if result or "下一页" not in body:
            return result
    return []
