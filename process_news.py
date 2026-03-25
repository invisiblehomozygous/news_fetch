"""
新闻内容处理模块（第三步）
使用 LLM 对已爬取的新闻进行分析处理，支持多种模型提供商。
支持：OpenAI GPT / OpenRouter / Google Gemini / DeepSeek / 智谱 GLM
"""

import json
import os
import sys
import httpx
from datetime import datetime
from openai import OpenAI

# ============ 路径 ============

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
NEWS_DIR = os.path.join(BASE_DIR, "news")
RESULT_DIR = os.path.join(BASE_DIR, "result")
CONFIG_PATH = os.path.join(BASE_DIR, "llm_config.json")


# ============ 配置加载 ============


def load_config() -> dict:
    """加载 LLM 配置"""
    with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
        return json.load(f)


def save_config(config: dict):
    """保存 LLM 配置"""
    with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
        json.dump(config, f, ensure_ascii=False, indent=2)


def list_providers() -> list:
    """列出所有可用的 LLM 提供商"""
    config = load_config()
    result = []
    for key, provider in config["providers"].items():
        result.append({
            "id": key,
            "name": provider["display_name"],
            "model": provider["model"],
            "configured": bool(provider.get("api_key")),
        })
    return result


def set_api_key(provider_id: str, api_key: str):
    """设置指定提供商的 API Key"""
    config = load_config()
    if provider_id not in config["providers"]:
        raise ValueError(f"未知提供商: {provider_id}")
    config["providers"][provider_id]["api_key"] = api_key
    save_config(config)


def set_default_provider(provider_id: str):
    """设置默认提供商"""
    config = load_config()
    if provider_id not in config["providers"]:
        raise ValueError(f"未知提供商: {provider_id}")
    config["default_provider"] = provider_id
    save_config(config)


# ============ LLM 客户端 ============


def create_client(provider_id: str = None) -> tuple:
    """
    创建 OpenAI 兼容客户端。
    所有提供商均使用 OpenAI SDK 的兼容模式。
    返回 (client, model_name, display_name)
    """
    config = load_config()
    provider_id = provider_id or config["default_provider"]
    provider = config["providers"].get(provider_id)

    if not provider:
        raise ValueError(f"未知提供商: {provider_id}")
    if not provider.get("api_key"):
        raise ValueError(
            f"{provider['display_name']} 未配置 API Key。"
            f"请在 llm_config.json 中设置，或调用 set_api_key('{provider_id}', 'your-key')"
        )

    # 代理处理：
    # - 配置了 proxy 字段时使用指定代理
    # - 否则显式绕过系统代理（避免系统代理 SSL 干扰）
    proxy = provider.get("proxy") or config.get("proxy")
    if proxy:
        http_client = httpx.Client(proxy=proxy, timeout=60)
    else:
        http_client = httpx.Client(proxy=None, timeout=60)

    client = OpenAI(
        api_key=provider["api_key"],
        base_url=provider["base_url"],
        http_client=http_client,
    )

    return client, provider["model"], provider["display_name"]


def call_llm(prompt: str, system_prompt: str = None, provider_id: str = None) -> str:
    """
    调用 LLM，返回文本响应。
    所有提供商统一使用 OpenAI chat completions 接口。
    """
    config = load_config()
    analysis_config = config.get("analysis", {})

    client, model, display_name = create_client(provider_id)

    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    response = client.chat.completions.create(
        model=model,
        messages=messages,
        max_tokens=analysis_config.get("max_tokens", 2000),
        temperature=analysis_config.get("temperature", 0.7),
    )

    return response.choices[0].message.content


# ============ 新闻加载 ============


def load_news(date_str: str) -> dict:
    """加载指定日期的新闻 JSON"""
    filepath = os.path.join(NEWS_DIR, f"{date_str}.json")
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"未找到 {date_str} 的新闻数据: {filepath}")
    with open(filepath, 'r', encoding='utf-8') as f:
        return json.load(f)


# ============ 分析功能 ============

SYSTEM_PROMPT = """你是一位专业的新闻编辑。请对提供的新闻列表进行内容加工，生成适合阅读的中文文本。
内容需具备一定可读性，语言简洁流畅。

请严格按照以下固定结构输出，不要添加额外的章节或评论：

（1）整体总结
对当日所有新闻进行综合总结（整体概览），需提及每一条新闻事件，字数控制在200字左右。

（2）逐条内容（按提供的排序结果依次输出）
对每条新闻输出以下三项，保持编号与输入一致：
- 标题：原始标题
- 摘要：用约50字概括该新闻的核心内容与意义
- 原文链接：提供的链接"""


def analyze_batch(articles: list, provider_id: str = None) -> str:
    """
    批量分析：按固定输出结构生成新闻日报。
    输出：(1) 整体摘要（约50字）  (2) 逐条内容（标题 + 摘要约50字 + 原文链接）
    """
    news_list = "\n".join(
        f"{i+1}. 标题：{a['title']}\n"
        f"   来源：{a['source']}\n"
        f"   分类：{a.get('category', 'other')}\n"
        f"   原文链接：{a['link']}"
        for i, a in enumerate(articles)
    )

    prompt = (
        f"以下是 {articles[0].get('date', '今日')} 的新闻列表（共 {len(articles)} 条，已按优先级排序）：\n\n"
        f"{news_list}\n\n"
        f"请按照系统提示中的固定结构输出处理结果。"
    )
    return call_llm(prompt, SYSTEM_PROMPT, provider_id)


def process_news(date_str: str, provider_id: str = None) -> dict:
    """
    处理新闻的主入口。
    固定输出结构：(1) 整体摘要  (2) 逐条内容（标题+摘要+原文链接）
    """
    news_data = load_news(date_str)
    articles = news_data.get("articles", [])

    if not articles:
        return {"success": False, "error": "无新闻数据可分析"}

    config = load_config()
    provider_id = provider_id or config["default_provider"]
    _, model, display_name = create_client(provider_id)

    result = {
        "date": date_str,
        "process_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "provider": display_name,
        "model": model,
        "article_count": len(articles),
        "articles": articles,
    }

    print(f"  使用模型: {display_name} ({model})")
    print(f"  正在生成新闻日报（整体摘要 + 逐条内容）...")

    result["daily_report"] = analyze_batch(articles, provider_id)
    print(f"  日报生成完成")

    # 保存结果
    output_path = save_analysis(result, date_str, provider_id)
    result["output_file"] = output_path

    return result


def save_analysis(result: dict, date_str: str, provider_id: str) -> str:
    """保存分析结果到 result 文件夹"""
    os.makedirs(RESULT_DIR, exist_ok=True)
    filename = f"{date_str}_analysis_{provider_id}.json"
    filepath = os.path.join(RESULT_DIR, filename)
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return filepath


# ============ CLI 入口 ============

def main():
    import argparse
    parser = argparse.ArgumentParser(description="新闻内容处理（LLM 分析）")
    parser.add_argument("--date", type=str, default=None,
                        help="目标日期 YYYY-MM-DD，默认昨日")
    parser.add_argument("--provider", type=str, default=None,
                        help="LLM 提供商: openai/openrouter/gemini/deepseek/glm")
    parser.add_argument("--list-providers", action="store_true",
                        help="列出所有可用的 LLM 提供商")
    parser.add_argument("--set-key", nargs=2, metavar=("PROVIDER", "KEY"),
                        help="设置 API Key，如 --set-key deepseek sk-xxx")
    parser.add_argument("--set-default", type=str, metavar="PROVIDER",
                        help="设置默认提供商")
    args = parser.parse_args()

    # 列出提供商
    if args.list_providers:
        providers = list_providers()
        print(f"\n{'提供商ID':<14} {'名称':<16} {'模型':<28} {'已配置'}")
        print("-" * 70)
        config = load_config()
        for p in providers:
            default = " (默认)" if p["id"] == config["default_provider"] else ""
            status = "Yes" if p["configured"] else "No"
            print(f"{p['id']:<14} {p['name']:<16} {p['model']:<28} {status}{default}")
        return

    # 设置 API Key
    if args.set_key:
        provider, key = args.set_key
        set_api_key(provider, key)
        print(f"已设置 {provider} 的 API Key")
        return

    # 设置默认提供商
    if args.set_default:
        set_default_provider(args.set_default)
        print(f"默认提供商已设为: {args.set_default}")
        return

    # 分析新闻
    from fetch_news import get_target_date
    date_str = get_target_date(args.date)

    print("=" * 60)
    print(f" 新闻内容处理 -- 目标日期: {date_str}")
    print("=" * 60)

    try:
        result = process_news(date_str, args.provider)
        if result.get("success") is False:
            print(f"\n[x] {result['error']}")
            return

        print(f"\n{'=' * 60}")
        print(f" 处理完成!")
        print(f" 提供商: {result['provider']} ({result['model']})")
        print(f" 输出文件: {result.get('output_file', 'N/A')}")
        print(f"{'=' * 60}")

        if "daily_report" in result:
            print(f"\n--- 日报分析 ---\n")
            print(result["daily_report"])

    except FileNotFoundError as e:
        print(f"\n[x] {e}")
        print("    请先运行 fetch_news.py 获取新闻数据")
    except ValueError as e:
        print(f"\n[x] 配置错误: {e}")
    except Exception as e:
        print(f"\n[x] 处理出错: {e}")


if __name__ == "__main__":
    main()
