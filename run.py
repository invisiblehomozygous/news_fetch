"""
新闻日报自动化脚本
支持：
  1. 每日自动运行全流程（爬取 -> LLM 分析 -> 飞书推送）
  2. 手动运行指定日期的爬取+分析（不推送）
  3. 切换 LLM 提供商 / 设置 API Key
  4. 新闻站点管理（查看/添加/删除/修改）
"""

import sys
import io
import argparse
import time
import signal
from datetime import datetime, timedelta

from fetch_news import (
    main as fetch_main, get_target_date,
    load_sites_config, add_site, remove_site, update_site,
    test_scrape_site,
)
from process_news import (
    process_news, list_providers, set_api_key,
    set_default_provider, load_config,
)
from push_feishu import push_latest


# ============ 流程执行 ============


def run_pipeline(date_str: str, provider: str = None, push: bool = True):
    """
    执行完整流程：爬取 -> LLM 分析 -> 飞书推送（可选）。
    返回 True 表示成功，False 表示失败。
    """
    print("=" * 60)
    print(f" 新闻日报流程 -- 目标日期: {date_str}")
    print(f" 模式: {'自动（含推送）' if push else '手动（不推送）'}")
    print("=" * 60)

    # 第一步：爬取
    print(f"\n[步骤 1/{'3' if push else '2'}] 新闻爬取")
    try:
        articles = fetch_main(date_str)
        if not articles:
            print("[x] 爬取失败，流程终止。")
            return False
        print(f"[v] 爬取完成，共 {len(articles)} 条")
    except Exception as e:
        print(f"[x] 爬取出错: {e}")
        return False

    # 第二步：LLM 分析
    print(f"\n[步骤 2/{'3' if push else '2'}] LLM 分析")
    try:
        result = process_news(date_str, provider)
        if result.get("success") is False:
            print(f"[x] 分析失败: {result.get('error')}")
            return False
        print(f"[v] 分析完成 -- {result['provider']} ({result['model']})")
        if "daily_report" in result:
            print(f"\n--- 日报内容 ---\n")
            print(result["daily_report"])
            print()
    except FileNotFoundError as e:
        print(f"[x] {e}")
        return False
    except ValueError as e:
        print(f"[x] 配置错误: {e}")
        return False
    except Exception as e:
        print(f"[x] 分析出错: {e}")
        return False

    # 第三步：飞书推送（仅自动模式）
    if push:
        print(f"\n[步骤 3/3] 飞书推送")
        try:
            push_result = push_latest(date_str, provider)
            if push_result.get("success"):
                print(f"[v] {push_result['message']}")
            else:
                print(f"[x] 推送失败: {push_result.get('error')}")
                return False
        except Exception as e:
            print(f"[x] 推送出错: {e}")
            return False

    print(f"\n{'=' * 60}")
    print(f" 流程完成!")
    print(f"{'=' * 60}")
    return True


def run_daily_loop(provider: str = None, hour: int = 8, minute: int = 0):
    """每日定时运行全流程。"""
    print("=" * 60)
    print(f" 每日自动模式")
    print(f" 执行时间: 每日 {hour:02d}:{minute:02d}")
    print(f" LLM 提供商: {provider or '默认'}")
    print(f" 按 Ctrl+C 停止")
    print("=" * 60)

    def handle_signal(sig, frame):
        print("\n\n[!] 收到停止信号，退出。")
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_signal)

    while True:
        now = datetime.now()
        target_time = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if now >= target_time:
            target_time += timedelta(days=1)

        wait_seconds = (target_time - now).total_seconds()
        print(f"\n[等待] 下次执行: {target_time.strftime('%Y-%m-%d %H:%M:%S')}"
              f"（{wait_seconds / 3600:.1f} 小时后）")

        while datetime.now() < target_time:
            time.sleep(min(60, (target_time - datetime.now()).total_seconds()))

        date_str = get_target_date()
        print(f"\n[触发] {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} 开始执行")
        try:
            run_pipeline(date_str, provider, push=True)
        except Exception as e:
            print(f"[x] 流程异常: {e}")

        time.sleep(61)


# ============ LLM 提供商管理 ============


def show_providers():
    """显示所有 LLM 提供商"""
    providers = list_providers()
    config = load_config()
    print(f"\n{'提供商ID':<14} {'名称':<16} {'模型':<28} {'已配置'}")
    print("-" * 70)
    for p in providers:
        default = " (默认)" if p["id"] == config["default_provider"] else ""
        status = "Yes" if p["configured"] else "No"
        print(f"{p['id']:<14} {p['name']:<16} {p['model']:<28} {status}{default}")
    print()


# ============ 站点管理 ============


CATEGORY_NAMES = {
    "politics": "政治", "gaming": "游戏",
    "entertainment": "娱乐", "other": "其他",
}


def show_sites():
    """显示所有新闻站点"""
    config = load_sites_config()
    sites = config["sites"]

    print(f"\n 当前新闻站点（共 {len(sites)} 个）")
    print("=" * 80)
    print(f" {'序号':<4} {'名称':<10} {'层级':<10} {'分类':<8} {'URL'}")
    print("-" * 80)
    for i, site in enumerate(sites, 1):
        tier_name = "优先源" if site["tier"] == 1 else "备选源"
        cat_name = CATEGORY_NAMES.get(site["category_hint"], site["category_hint"])
        urls = ", ".join(site["urls"])
        print(f" {i:<4} {site['name']:<10} {tier_name:<10} {cat_name:<8} {urls}")
    print()


def handle_add_site(name: str, url: str, tier: int, category: str):
    """添加站点并自动测试爬取"""
    print(f"\n[添加站点] {name} ({url})")
    print(f"  层级: {'优先源' if tier == 1 else '备选源'}  分类: {CATEGORY_NAMES.get(category, category)}")

    # 添加到配置
    try:
        new_site = add_site(name, url, tier, category)
    except ValueError as e:
        print(f"[x] {e}")
        return

    # 自动测试爬取
    print(f"\n[爬虫测试] 正在测试 {name} 的爬取能力...")
    result = test_scrape_site(new_site)

    if result["success"]:
        print(f"[v] 测试通过! 爬取到 {result['count']} 条新闻")
        if result["count"] == 0:
            print(f"    （页面可访问，但未匹配到目标日期新闻，属正常情况）")
        print(f"[v] 站点 '{name}' 已添加")
    else:
        # 测试失败，回滚删除
        print(f"[x] 测试失败: {result['error']}")
        print(f"[x] 已回滚，站点 '{name}' 未添加")
        try:
            remove_site(name)
        except ValueError:
            pass


def handle_remove_site(name: str):
    """删除站点"""
    try:
        remove_site(name)
        print(f"[v] 站点 '{name}' 已删除")
    except ValueError as e:
        print(f"[x] {e}")


def handle_edit_site(name: str, url: str = None, tier: int = None, category: str = None):
    """修改站点"""
    kwargs = {}
    if url:
        kwargs["url"] = url
    if tier is not None:
        kwargs["tier"] = tier
    if category:
        kwargs["category"] = category

    if not kwargs:
        print("[x] 请指定要修改的属性（--url, --tier, --category）")
        return

    try:
        site = update_site(name, **kwargs)
        print(f"[v] 站点 '{name}' 已更新:")
        tier_name = "优先源" if site["tier"] == 1 else "备选源"
        cat_name = CATEGORY_NAMES.get(site["category_hint"], site["category_hint"])
        print(f"    层级: {tier_name}  分类: {cat_name}  URL: {', '.join(site['urls'])}")

        # 如果修改了 URL，自动测试
        if url:
            print(f"\n[爬虫测试] URL 已变更，正在测试...")
            result = test_scrape_site(site)
            if result["success"]:
                print(f"[v] 测试通过! 爬取到 {result['count']} 条新闻")
            else:
                print(f"[!] 测试失败: {result['error']}")
                print(f"    站点已保存但可能无法正常爬取，请检查 URL 是否正确")
    except ValueError as e:
        print(f"[x] {e}")


# ============ 主入口 ============


def main():
    parser = argparse.ArgumentParser(
        description="新闻日报自动化脚本",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
使用示例:
  # 运行模式
  python run.py                              每日自动运行（默认 08:00）
  python run.py --time 09:30                 每日 09:30 自动运行
  python run.py --manual                     手动运行昨日新闻（不推送）
  python run.py --manual --date 2026-03-24   手动运行指定日期（不推送）

  # LLM 管理
  python run.py --list-providers             查看 LLM 提供商
  python run.py --set-key glm YOUR_KEY       设置 API Key
  python run.py --set-default glm            设置默认提供商

  # 站点管理
  python run.py --list-sites                 查看所有新闻站点
  python run.py --add-site 澎湃新闻 https://www.thepaper.cn
  python run.py --add-site 澎湃新闻 https://www.thepaper.cn --tier 1 --category politics
  python run.py --remove-site 澎湃新闻
  python run.py --edit-site 新华网 --tier 2
  python run.py --edit-site 新华网 --url https://www.xinhuanet.com --category other
        """,
    )

    # 运行模式
    parser.add_argument("--manual", action="store_true",
                        help="手动模式：运行一次爬取+分析，不推送飞书")
    parser.add_argument("--date", type=str, default=None,
                        help="目标日期 YYYY-MM-DD（手动模式下有效，默认昨日）")
    parser.add_argument("--time", type=str, default="08:00",
                        help="每日执行时间 HH:MM（自动模式下有效，默认 08:00）")

    # LLM 配置
    parser.add_argument("--provider", type=str, default=None,
                        help="LLM 提供商 ID: openai/openrouter/gemini/deepseek/glm")
    parser.add_argument("--list-providers", action="store_true",
                        help="列出所有可用的 LLM 提供商")
    parser.add_argument("--set-key", nargs=2, metavar=("PROVIDER", "KEY"),
                        help="设置 API Key，如 --set-key deepseek sk-xxx")
    parser.add_argument("--set-default", type=str, metavar="PROVIDER",
                        help="设置默认 LLM 提供商")

    # 站点管理
    parser.add_argument("--list-sites", action="store_true",
                        help="查看所有新闻站点及优先级")
    parser.add_argument("--add-site", nargs=2, metavar=("NAME", "URL"),
                        help="添加新闻站点（自动测试爬取）")
    parser.add_argument("--remove-site", type=str, metavar="NAME",
                        help="删除新闻站点")
    parser.add_argument("--edit-site", type=str, metavar="NAME",
                        help="修改新闻站点（配合 --url/--tier/--category）")
    parser.add_argument("--url", type=str, default=None,
                        help="站点 URL（用于 --add-site 或 --edit-site）")
    parser.add_argument("--tier", type=int, default=None, choices=[1, 2],
                        help="站点层级: 1=优先源 2=备选源")
    parser.add_argument("--category", type=str, default=None,
                        choices=["politics", "gaming", "entertainment", "other"],
                        help="默认分类: politics/gaming/entertainment/other")

    args = parser.parse_args()

    # ---- LLM 配置操作 ----
    if args.list_providers:
        show_providers()
        return

    if args.set_key:
        provider, key = args.set_key
        try:
            set_api_key(provider, key)
            print(f"[v] 已设置 {provider} 的 API Key")
        except ValueError as e:
            print(f"[x] {e}")
        return

    if args.set_default:
        try:
            set_default_provider(args.set_default)
            print(f"[v] 默认提供商已设为: {args.set_default}")
        except ValueError as e:
            print(f"[x] {e}")
        return

    # ---- 站点管理操作 ----
    if args.list_sites:
        show_sites()
        return

    if args.add_site:
        name, url = args.add_site
        handle_add_site(name, url, args.tier or 1, args.category or "other")
        return

    if args.remove_site:
        handle_remove_site(args.remove_site)
        return

    if args.edit_site:
        handle_edit_site(args.edit_site, url=args.url, tier=args.tier, category=args.category)
        return

    # ---- 运行模式 ----
    if args.manual:
        date_str = get_target_date(args.date)
        success = run_pipeline(date_str, args.provider, push=False)
        sys.exit(0 if success else 1)

    # 自动模式（每日定时）
    try:
        parts = args.time.split(":")
        hour, minute = int(parts[0]), int(parts[1])
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError
    except (ValueError, IndexError):
        print(f"[x] 时间格式错误: {args.time}，请使用 HH:MM 格式（如 08:00）")
        sys.exit(1)

    run_daily_loop(args.provider, hour, minute)


if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
    main()
