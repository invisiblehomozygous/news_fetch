=====================================
  AI 新闻日报自动推送系统 - README
=====================================


一、项目整体说明
----------------

本系统实现了 AI 新闻日报的完整自动化流程：新闻爬取 -> LLM 智能分析 -> 飞书群聊推送。

系统每日自动从多个主流新闻网站抓取前一日新闻，经去重、分类、排序后，
调用大语言模型（LLM）生成结构化新闻日报（整体摘要 + 逐条摘要），
最终通过飞书机器人 Webhook 推送至指定群聊。

核心特性：
  - 通用爬虫引擎 + JSON 配置驱动，支持动态增删改新闻站点
  - 默认 9 个新闻源，分优先源和备选源两级调度
  - 基于标题关键词的自动分类，优先级：政治 > 游戏 > 娱乐 > 其他
  - 标题相似度去重（阈值 0.55），避免跨源重复
  - 支持 5 种 LLM 提供商，统一 OpenAI 兼容协议调用
  - 飞书富文本推送，失败自动降级为纯文本
  - 支持每日定时自动运行和手动指定日期运行
  - 添加新站点时自动爬虫测试，不可达站点自动回滚

项目文件：
  run.py               自动化运行脚本（主入口）
  fetch_news.py        新闻爬取模块（通用爬虫引擎）
  process_news.py      LLM 内容分析模块
  push_feishu.py       飞书推送模块
  sites_config.json    新闻站点配置文件（可动态管理）
  llm_config.json      LLM 与飞书配置文件
  news/                爬取的新闻数据（JSON）
  result/              LLM 分析结果（JSON）


二、运行方式
------------

【环境依赖】

  Python 3.10+

  安装依赖包：
    pip install requests beautifulsoup4 lxml openai httpx

【配置】

  1. 设置 LLM API Key（至少配置一个提供商）：
     python run.py --set-key glm YOUR_API_KEY
     python run.py --set-key deepseek YOUR_API_KEY

  2. 设置默认 LLM 提供商：
     python run.py --set-default glm

  3. 设置飞书 Webhook（用于推送）：
     python push_feishu.py --set-webhook "https://open.feishu.cn/open-apis/bot/v2/hook/xxx"

  4. 查看可用提供商及配置状态：
     python run.py --list-providers

【启动步骤】

  方式一：每日自动运行（推荐）
    python run.py                    默认每日 08:00 自动执行全流程
    python run.py --time 09:30       自定义执行时间
    python run.py --provider glm     指定 LLM 提供商
    （按 Ctrl+C 停止）

  方式二：手动运行指定日期（不推送飞书）
    python run.py --manual                         运行昨日新闻
    python run.py --manual --date 2026-03-24       运行指定日期
    python run.py --manual --provider glm          指定 LLM 提供商

  方式三：分步单独运行
    python fetch_news.py [--date YYYY-MM-DD]                       仅爬取
    python process_news.py [--date YYYY-MM-DD] [--provider ID]     仅分析
    python push_feishu.py [--date YYYY-MM-DD]                      仅推送

【站点管理】

  查看所有站点：
    python run.py --list-sites

  添加站点（自动测试爬取，失败则回滚）：
    python run.py --add-site 澎湃新闻 https://www.thepaper.cn
    python run.py --add-site 澎湃新闻 https://www.thepaper.cn --tier 1 --category politics

  删除站点：
    python run.py --remove-site 澎湃新闻

  修改站点属性：
    python run.py --edit-site 新华网 --tier 2
    python run.py --edit-site 新华网 --url https://www.xinhuanet.com --category other


三、关键设计说明
----------------

【整体流程】

  新闻爬取 --> 去重/分类/排序 --> 保存至 news/ --> LLM 分析 --> 保存至 result/ --> 飞书推送

  1. 优先源爬取：依次爬取 tier=1 的站点，提取目标日期新闻，合并去重
  2. 备选源爬取：若优先源不足 10 条，继续爬取 tier=2 的站点补充
  3. 去重与分类：基于标题相似度去重，按关键词自动分类并排序
  4. 链接验证：HEAD + GET 双重策略验证新闻链接可访问性
  5. LLM 分析：调用大模型生成整体摘要（约 200 字）和逐条摘要（约 50 字/条）
  6. 飞书推送：富文本格式推送，标题带超链接，失败自动降级纯文本

【爬虫架构】

  采用通用爬虫引擎 + JSON 配置驱动的架构。所有站点共用一个 scrape_site()
  通用爬虫函数，站点的差异（URL、日期匹配方式、链接过滤规则等）通过
  sites_config.json 配置。爬虫列表在运行时动态从配置文件构建。

  站点配置支持两种链接过滤模式：
    - date_in_url=true：通过 URL 中的日期路径匹配（适用于大多数站点）
    - link_pattern：通过正则表达式匹配链接路径（适用于网易、腾讯等）
    - 两种模式可叠加使用（满足其一即匹配）

  添加新站点时自动执行爬虫测试：
    - 尝试用昨日和今日两个日期爬取
    - 验证页面可达性
    - 测试失败则自动回滚删除，不会留下无效配置

【LLM 多提供商支持】

  所有提供商统一使用 OpenAI SDK 兼容协议，无需为每个提供商编写独立逻辑。
  支持：OpenAI GPT / OpenRouter / Google Gemini / DeepSeek / 智谱 GLM
  通过 llm_config.json 管理 API Key、模型、端点等配置，可随时切换。

【分类优先级】

  优先级从高到低：政治(1) > 游戏(2) > 娱乐(3) > 其他(4)
  分类依据为标题关键词匹配，未命中任何关键词时采用数据源默认分类。
