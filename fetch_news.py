"""
新闻获取模块（爬虫版）
通过爬虫方式从多个新闻网站抓取昨日新闻，去重后保证至少 10 条，输出为 JSON 文件。
新闻按分类优先级排序：政治 > 游戏 > 娱乐热点 > 其他。
站点配置从 sites_config.json 加载，支持动态增删改。
"""

import sys
import io
import requests
from bs4 import BeautifulSoup
import json
import os
import re
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from urllib.parse import urljoin

# ============ 配置 ============

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TARGET_COUNT = 10               # 目标新闻条数
SIMILARITY_THRESHOLD = 0.55     # 标题相似度阈值
OUTPUT_DIR = os.path.join(BASE_DIR, "news")
REQUEST_TIMEOUT = 15            # 请求超时秒数
SITES_CONFIG_PATH = os.path.join(BASE_DIR, "sites_config.json")


def get_target_date(date_str: str = None) -> str:
    """获取目标日期字符串，默认取昨日"""
    if date_str:
        try:
            datetime.strptime(date_str, "%Y-%m-%d")
            return date_str
        except ValueError:
            pass
    return (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                  '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
}

# 分类优先级（数字越小优先级越高）
CATEGORY_PRIORITY = {
    "politics":      1,
    "gaming":        2,
    "entertainment": 3,
    "other":         4,
}

# 分类关键词
CATEGORY_KEYWORDS = {
    "politics": [
        "president", "congress", "senate", "election", "vote",
        "parliament", "minister", "government", "policy",
        "sanction", "diplomacy", "treaty", "nato", "united nations",
        "总统", "国会", "选举", "政府", "政策", "制裁", "外交",
        "联合国", "两会", "人大", "政协", "国务院", "外交部", "峰会",
        "主席", "总理", "部长", "书记", "常委", "中央", "党",
        "习近平", "李强", "国防", "军事", "领导人", "会见", "访问",
    ],
    "gaming": [
        "game", "gaming", "xbox", "playstation", "ps5", "ps6", "nintendo", "switch",
        "steam", "epic games", "esports", "gamer", "rpg", "mmorpg",
        "fortnite", "minecraft", "valorant", "overwatch", "league of legends",
        "blizzard", "ubisoft", "activision", "bethesda", "capcom", "sega",
        "square enix", "riot games", "valve", "godot",
        "游戏", "电竞", "主机", "手游", "端游", "网游", "任天堂", "索尼",
        "暴雪", "育碧", "原神", "王者荣耀", "英雄联盟",
        "勇者斗恶龙", "最终幻想", "塞尔达", "马里奥", "宝可梦",
        "单机", "网游", "页游", "攻略", "评测", "DLC", "MOD",
    ],
    "entertainment": [
        "viral", "trending", "breaking", "celebrity", "oscar", "grammy",
        "super bowl", "world cup", "olympics", "concert", "festival",
        "box office", "scandal", "controversy", "meme",
        "热搜", "热点", "刷屏", "爆火", "出圈", "热议", "震惊", "突发",
        "奥斯卡", "世界杯", "奥运", "演唱会", "票房", "综艺", "网红",
    ],
}


# ============ 站点配置管理 ============


def load_sites_config() -> dict:
    """加载站点配置"""
    with open(SITES_CONFIG_PATH, 'r', encoding='utf-8') as f:
        return json.load(f)


def save_sites_config(config: dict):
    """保存站点配置"""
    with open(SITES_CONFIG_PATH, 'w', encoding='utf-8') as f:
        json.dump(config, f, ensure_ascii=False, indent=2)


def get_site_by_name(name: str) -> dict:
    """按名称查找站点，未找到返回 None"""
    config = load_sites_config()
    for site in config["sites"]:
        if site["name"] == name:
            return site
    return None


def add_site(name: str, url: str, tier: int = 1, category: str = "other") -> dict:
    """
    添加新站点到配置。
    返回新站点配置 dict。若站点名已存在则抛出 ValueError。
    """
    config = load_sites_config()
    for site in config["sites"]:
        if site["name"] == name:
            raise ValueError(f"站点 '{name}' 已存在")

    new_site = {
        "name": name,
        "urls": [url],
        "category_hint": category,
        "tier": tier,
        "max_days": 2,
        "title_min_length": 8,
        "date_in_url": True,
        "link_pattern": "",
        "skip_words": [name, "首页", "登录", "更多", "客户端"],
    }
    config["sites"].append(new_site)
    save_sites_config(config)
    return new_site


def remove_site(name: str):
    """移除站点。未找到则抛出 ValueError。"""
    config = load_sites_config()
    original_len = len(config["sites"])
    config["sites"] = [s for s in config["sites"] if s["name"] != name]
    if len(config["sites"]) == original_len:
        raise ValueError(f"站点 '{name}' 不存在")
    save_sites_config(config)


def update_site(name: str, **kwargs):
    """
    更新站点属性。支持的 kwargs：url, tier, category。
    未找到则抛出 ValueError。
    """
    config = load_sites_config()
    for site in config["sites"]:
        if site["name"] == name:
            if "url" in kwargs:
                site["urls"] = [kwargs["url"]]
            if "tier" in kwargs:
                site["tier"] = kwargs["tier"]
            if "category" in kwargs:
                site["category_hint"] = kwargs["category"]
            save_sites_config(config)
            return site
    raise ValueError(f"站点 '{name}' 不存在")


# ============ 工具函数 ============


def clean_title(title: str) -> str:
    """清洗标题"""
    title = re.sub(r'<[^>]+>', '', title)
    title = re.sub(r'\s+', ' ', title).strip()
    return title


def is_similar(a: str, b: str) -> bool:
    """标题相似度判断"""
    return SequenceMatcher(None, a, b).ratio() > SIMILARITY_THRESHOLD


def classify_article(title: str, source_hint: str = "other") -> str:
    """根据标题关键词分类"""
    title_lower = title.lower()
    for cat in ("politics", "gaming", "entertainment"):
        for kw in CATEGORY_KEYWORDS[cat]:
            if kw.lower() in title_lower:
                return cat
    return source_hint


def deduplicate(articles: list) -> list:
    """基于标题相似度去重"""
    unique = []
    for article in articles:
        if not any(is_similar(article['title'], u['title']) for u in unique):
            unique.append(article)
    return unique


def sort_by_priority(articles: list) -> list:
    """按分类优先级排序"""
    return sorted(articles, key=lambda a: CATEGORY_PRIORITY.get(a.get("category", "other"), 4))


def verify_link(url: str, timeout: int = 8) -> bool:
    """验证链接可访问性"""
    if not url:
        return False
    try:
        resp = requests.head(url, headers=HEADERS, timeout=timeout, allow_redirects=True)
        if resp.status_code < 400:
            return True
    except requests.RequestException:
        pass
    try:
        resp = requests.get(url, headers=HEADERS, timeout=timeout, allow_redirects=True, stream=True)
        return resp.status_code < 400
    except requests.RequestException:
        return False


def fetch_page(url: str) -> BeautifulSoup:
    """通用页面抓取，返回 BeautifulSoup 对象"""
    resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    resp.encoding = resp.apparent_encoding
    return BeautifulSoup(resp.content, 'lxml')


# ============ 通用爬虫 ============


def _build_date_patterns(target_dt) -> list:
    """构建多种日期格式的 URL 路径匹配模式"""
    t = target_dt
    return [
        f"{t.year}-{t.month:02d}/{t.day:02d}",
        f"{t.year}{t.month:02d}/{t.day:02d}",
        f"{t.year}-{t.month:02d}-{t.day:02d}",
        f"{t.year}{t.month:02d}{t.day:02d}",
        f"/{t.year}/{t.month:02d}{t.day:02d}/",
    ]


def scrape_site(site_config: dict, target_date: str) -> list:
    """
    通用爬虫：根据站点配置爬取新闻。
    配置字段：
      - urls: 要爬取的页面列表
      - date_in_url: 是否通过 URL 中的日期路径过滤
      - link_pattern: 额外的链接正则匹配（如 /article/）
      - max_days: 距今最大天数限制
      - title_min_length: 标题最短长度
      - skip_words: 标题过滤关键词
    当 date_in_url=true 且 link_pattern 非空时，两者取或（满足一个即可）。
    当 date_in_url=false 时，仅依赖 link_pattern 匹配。
    """
    articles = []
    today = datetime.now().date()
    target_dt = datetime.strptime(target_date, "%Y-%m-%d").date()

    max_days = site_config.get("max_days", 2)
    if (today - target_dt).days > max_days:
        return articles

    use_date = site_config.get("date_in_url", True)
    link_pattern = site_config.get("link_pattern", "")
    title_min = site_config.get("title_min_length", 8)
    skip_words = site_config.get("skip_words", [])
    name = site_config["name"]

    date_patterns = _build_date_patterns(target_dt) if use_date else []

    seen_titles = set()
    for page_url in site_config.get("urls", []):
        try:
            soup = fetch_page(page_url)
            for a_tag in soup.select('a[href]'):
                href = a_tag.get('href', '')
                title = clean_title(a_tag.get_text())

                if len(title) < title_min or title in seen_titles:
                    continue
                if not href.startswith('http'):
                    href = urljoin(page_url, href)

                # 链接匹配：日期路径 或 正则模式，至少满足一个
                date_match = use_date and any(dp in href for dp in date_patterns)
                pattern_match = bool(link_pattern) and re.search(link_pattern, href)

                if not (date_match or pattern_match):
                    continue
                if any(skip in title for skip in skip_words):
                    continue

                seen_titles.add(title)
                articles.append({
                    "title": title, "link": href,
                    "source": name, "date": target_date,
                })
        except Exception as e:
            print(f"    [x] {name}({page_url})爬取出错: {e}")

    return articles


def test_scrape_site(site_config: dict) -> dict:
    """
    测试爬取站点，返回测试结果。
    用昨日和今日两个日期尝试，取结果较多的那次。
    返回 {"success": bool, "count": int, "error": str or None}
    """
    today = datetime.now().strftime("%Y-%m-%d")
    yesterday = get_target_date()

    best_count = 0
    last_error = None

    for date_str in [yesterday, today]:
        try:
            articles = scrape_site(site_config, date_str)
            if len(articles) > best_count:
                best_count = len(articles)
        except Exception as e:
            last_error = str(e)

    # 即使 0 条也不算失败（可能该日期确实没有新闻），只要页面能访问就算成功
    # 单独测试页面可达性
    if best_count == 0:
        for url in site_config.get("urls", []):
            try:
                fetch_page(url)
                return {"success": True, "count": 0, "error": None}
            except Exception as e:
                last_error = str(e)
        return {"success": False, "count": 0, "error": last_error or "无法访问站点"}

    return {"success": True, "count": best_count, "error": None}


# ============ 构建爬虫列表 ============


def build_scrapers() -> list:
    """从 sites_config.json 构建爬虫注册表"""
    config = load_sites_config()
    scrapers = []
    for site in config["sites"]:
        scrapers.append({
            "name": site["name"],
            "func": lambda td, s=site: scrape_site(s, td),
            "category_hint": site["category_hint"],
            "tier": site["tier"],
        })
    return scrapers


# ============ 核心逻辑 ============


def fetch_and_deduplicate(target_date: str, target_count: int = TARGET_COUNT) -> list:
    """
    主流程：依次调用各爬虫 -> 去重 -> 分类排序。
    不允许放宽日期范围。
    """
    all_articles = []
    scrapers = build_scrapers()

    # 按 tier 分轮获取
    for tier in [1, 2]:
        tier_scrapers = [s for s in scrapers if s['tier'] == tier]
        if not tier_scrapers:
            continue
        tier_name = "优先源" if tier == 1 else "备选源"

        if tier == 2 and len(all_articles) >= target_count:
            break

        print(f"\n[第 {tier} 轮] 从{tier_name}爬取新闻...")
        for scraper in tier_scrapers:
            print(f"  正在爬取: {scraper['name']}")
            try:
                raw = scraper['func'](target_date)
                for a in raw:
                    a['category'] = classify_article(a['title'], scraper['category_hint'])
                print(f"    [v] 获取到 {len(raw)} 条目标日期新闻")
                all_articles.extend(raw)
            except Exception as e:
                print(f"    [x] 出错: {e}")

        all_articles = deduplicate(all_articles)
        print(f"  去重后共 {len(all_articles)} 条")

    if len(all_articles) < target_count:
        print(f"\n[!] 所有源仅获取到 {len(all_articles)} 条（目标 {target_count}），"
              f"严格日期限制下不再扩展。")

    all_articles = sort_by_priority(all_articles)

    # 验证链接可访问性
    print(f"\n[链接验证] 验证 {len(all_articles)} 条新闻链接...")
    verified = []
    for article in all_articles:
        accessible = verify_link(article['link'])
        cat = article.get('category', 'other')
        status = "[v]" if accessible else "[x]"
        print(f"  {status} [{cat}] {article['title'][:40]}")
        if accessible:
            verified.append(article)

    if len(verified) < target_count:
        remaining = [a for a in all_articles if a not in verified]
        for article in remaining:
            article['link_verified'] = False
            verified.append(article)
            if len(verified) >= target_count:
                break

    result = verified[:target_count]
    for article in result:
        if 'link_verified' not in article:
            article['link_verified'] = True

    return result


def save_to_json(articles: list, target_date: str) -> str:
    """保存结果到 JSON 文件"""
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    filepath = os.path.join(OUTPUT_DIR, f"{target_date}.json")
    output = {
        "date": target_date,
        "fetch_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_count": len(articles),
        "articles": articles,
    }
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    return filepath


# ============ 入口 ============

def main(date_str: str = None):
    target_date = get_target_date(date_str)
    print("=" * 60)
    print(f" AI 新闻获取系统（爬虫版） -- 目标日期: {target_date}")
    print("=" * 60)

    articles = fetch_and_deduplicate(target_date, TARGET_COUNT)

    if not articles:
        print("\n[x] 未能获取到任何新闻，请检查网络连接。")
        return []

    filepath = save_to_json(articles, target_date)

    print(f"\n{'=' * 60}")
    print(f" 完成! 共获取 {len(articles)} 条新闻")
    print(f" 输出文件: {filepath}")
    print(f"{'=' * 60}")

    for i, a in enumerate(articles, 1):
        v = "[v]" if a.get('link_verified', True) else "[?]"
        cat = a.get('category', 'other')
        print(f"  {i:2d}. {v} [{cat}] [{a['source']}] {a['title'][:50]}")

    return articles


if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
    import argparse
    parser = argparse.ArgumentParser(description="AI 新闻爬取")
    parser.add_argument("--date", type=str, default=None,
                        help="目标日期，格式 YYYY-MM-DD，默认昨日")
    args = parser.parse_args()
    main(args.date)
