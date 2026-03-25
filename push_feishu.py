"""
飞书推送模块
将新闻分析结果推送至飞书群聊（通过自定义机器人 Webhook）。
支持富文本消息格式，包含整体摘要和逐条新闻内容。
"""

import json
import os
import re
import requests
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RESULT_DIR = os.path.join(BASE_DIR, "result")
CONFIG_PATH = os.path.join(BASE_DIR, "llm_config.json")


# ============ 配置 ============


def load_config() -> dict:
    with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
        return json.load(f)


def save_config(config: dict):
    with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
        json.dump(config, f, ensure_ascii=False, indent=2)


def get_feishu_config() -> dict:
    """获取飞书推送配置"""
    config = load_config()
    return config.get("feishu", {})


def set_feishu_webhook(webhook_url: str):
    """设置飞书 Webhook URL"""
    config = load_config()
    if "feishu" not in config:
        config["feishu"] = {}
    config["feishu"]["webhook_url"] = webhook_url
    save_config(config)


# ============ 消息构建 ============


def parse_daily_report(report_text: str) -> dict:
    """
    解析 LLM 生成的日报文本，提取整体摘要和逐条内容。
    返回 {"summary": str, "items": [{"title": str, "abstract": str, "link": str}, ...]}
    """
    result = {"summary": "", "items": []}

    # 提取整体摘要
    summary_match = re.search(
        r'（1）整体摘要\s*\n(.*?)(?=\n\s*（2）|\Z)',
        report_text, re.DOTALL
    )
    if summary_match:
        result["summary"] = summary_match.group(1).strip()

    # 提取逐条内容
    item_pattern = re.compile(
        r'\d+\.\s*标题[：:]\s*(.*?)\n'
        r'\s*摘要[：:]\s*(.*?)\n'
        r'\s*原文链接[：:]\s*(https?://\S+)',
        re.DOTALL
    )
    for match in item_pattern.finditer(report_text):
        result["items"].append({
            "title": match.group(1).strip(),
            "abstract": match.group(2).strip(),
            "link": match.group(3).strip(),
        })

    return result


def build_feishu_rich_message(analysis_data: dict) -> dict:
    """
    构建飞书富文本（post）消息。
    使用飞书的 interactive card 格式，排版更美观。
    """
    date_str = analysis_data.get("date", "未知日期")
    provider = analysis_data.get("provider", "未知")
    model = analysis_data.get("model", "未知")
    report_text = analysis_data.get("daily_report", "")

    parsed = parse_daily_report(report_text)

    # 构建富文本内容行
    content_lines = []

    # 标题行
    content_lines.append([
        {"tag": "text", "text": f"日期：{date_str}    模型：{provider}({model})"}
    ])
    content_lines.append([{"tag": "text", "text": ""}])

    # 整体摘要
    content_lines.append([
        {"tag": "text", "text": "整体摘要", "style": ["bold"]}
    ])
    content_lines.append([
        {"tag": "text", "text": parsed["summary"] or report_text[:200]}
    ])
    content_lines.append([{"tag": "text", "text": ""}])

    # 分隔线
    content_lines.append([
        {"tag": "text", "text": "━" * 20}
    ])
    content_lines.append([{"tag": "text", "text": ""}])

    # 逐条新闻
    content_lines.append([
        {"tag": "text", "text": "逐条内容", "style": ["bold"]}
    ])
    content_lines.append([{"tag": "text", "text": ""}])

    for i, item in enumerate(parsed["items"], 1):
        # 标题（带链接）
        content_lines.append([
            {"tag": "text", "text": f"{i}. "},
            {"tag": "a", "text": item["title"], "href": item["link"]},
        ])
        # 摘要
        content_lines.append([
            {"tag": "text", "text": f"   {item['abstract']}"}
        ])
        content_lines.append([{"tag": "text", "text": ""}])

    # 构建 post 消息体
    message = {
        "msg_type": "post",
        "content": {
            "post": {
                "zh_cn": {
                    "title": f"AI 新闻日报 - {date_str}",
                    "content": content_lines,
                }
            }
        }
    }

    return message


def build_feishu_text_message(analysis_data: dict) -> dict:
    """
    构建飞书纯文本消息（降级方案，兼容所有 webhook）。
    """
    date_str = analysis_data.get("date", "未知日期")
    provider = analysis_data.get("provider", "未知")
    model = analysis_data.get("model", "未知")
    report_text = analysis_data.get("daily_report", "")

    text = (
        f"🗞️ AI 新闻日报 - {date_str}\n"
        f"🤖 模型：{provider}({model})\n"
        f"{'━' * 20}\n\n"
        f"{report_text}"
    )

    return {
        "msg_type": "text",
        "content": {"text": text}
    }


# ============ 推送 ============


def push_to_feishu(analysis_data: dict, webhook_url: str = None,
                   use_rich: bool = True) -> dict:
    """
    推送分析结果到飞书。
    参数：
      - analysis_data: 分析结果 dict（来自 result JSON）
      - webhook_url: 飞书 webhook 地址（不传则从配置读取）
      - use_rich: 是否使用富文本格式（默认 True）
    返回：{"success": bool, "message": str}
    """
    if not webhook_url:
        feishu_config = get_feishu_config()
        webhook_url = feishu_config.get("webhook_url")

    if not webhook_url:
        return {
            "success": False,
            "error": "未配置飞书 Webhook URL。请在 llm_config.json 中设置 feishu.webhook_url，"
                     "或调用 set_feishu_webhook('https://open.feishu.cn/open-apis/bot/v2/hook/xxx')"
        }

    # 构建消息
    if use_rich:
        message = build_feishu_rich_message(analysis_data)
    else:
        message = build_feishu_text_message(analysis_data)

    # 发送
    try:
        resp = requests.post(
            webhook_url,
            json=message,
            headers={"Content-Type": "application/json"},
            timeout=15,
        )
        resp_data = resp.json()

        if resp.status_code == 200 and resp_data.get("code") == 0:
            return {"success": True, "message": "推送成功"}
        else:
            # 富文本失败时降级为纯文本重试
            if use_rich:
                print("  富文本推送失败，降级为纯文本重试...")
                return push_to_feishu(analysis_data, webhook_url, use_rich=False)
            return {
                "success": False,
                "error": f"飞书返回错误: {resp_data.get('msg', resp.text)}"
            }
    except requests.RequestException as e:
        return {"success": False, "error": f"网络错误: {str(e)}"}


def push_latest(date_str: str = None, provider_id: str = None,
                webhook_url: str = None) -> dict:
    """
    推送指定日期的分析结果到飞书。
    如果未指定 provider，则查找该日期最新的分析文件。
    """
    os.makedirs(RESULT_DIR, exist_ok=True)

    if not date_str:
        from fetch_news import get_target_date
        date_str = get_target_date()

    # 查找分析文件
    if provider_id:
        filepath = os.path.join(RESULT_DIR, f"{date_str}_analysis_{provider_id}.json")
        if not os.path.exists(filepath):
            return {"success": False, "error": f"未找到 {date_str}/{provider_id} 的分析结果"}
    else:
        # 查找该日期最新的分析文件
        candidates = [
            f for f in os.listdir(RESULT_DIR)
            if f.startswith(f"{date_str}_analysis_") and f.endswith(".json")
        ]
        if not candidates:
            return {"success": False, "error": f"未找到 {date_str} 的分析结果"}
        # 按修改时间取最新
        candidates.sort(
            key=lambda f: os.path.getmtime(os.path.join(RESULT_DIR, f)),
            reverse=True
        )
        filepath = os.path.join(RESULT_DIR, candidates[0])

    with open(filepath, 'r', encoding='utf-8') as f:
        analysis_data = json.load(f)

    print(f"  推送文件: {filepath}")
    return push_to_feishu(analysis_data, webhook_url)


# ============ CLI 入口 ============

def main():
    import argparse
    parser = argparse.ArgumentParser(description="飞书推送新闻日报")
    parser.add_argument("--date", type=str, default=None,
                        help="目标日期 YYYY-MM-DD，默认昨日")
    parser.add_argument("--provider", type=str, default=None,
                        help="指定分析结果的 LLM 提供商")
    parser.add_argument("--webhook", type=str, default=None,
                        help="飞书 Webhook URL（不指定则从配置读取）")
    parser.add_argument("--set-webhook", type=str, metavar="URL",
                        help="设置飞书 Webhook URL 到配置文件")
    parser.add_argument("--text", action="store_true",
                        help="使用纯文本格式（不使用富文本）")
    args = parser.parse_args()

    if args.set_webhook:
        set_feishu_webhook(args.set_webhook)
        print(f"飞书 Webhook 已设置")
        return

    from fetch_news import get_target_date
    date_str = get_target_date(args.date)

    print("=" * 60)
    print(f" 飞书推送 -- 目标日期: {date_str}")
    print("=" * 60)

    result = push_latest(date_str, args.provider, args.webhook)

    if result.get("success"):
        print(f"\n[v] {result['message']}")
    else:
        print(f"\n[x] {result.get('error', '推送失败')}")


if __name__ == "__main__":
    main()
