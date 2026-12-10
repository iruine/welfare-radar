# 📡 AI 公益中转站雷达

每小时自动聚合 AI 公益中转站与免费模型信息，生成手机可看的清单。

## 手机访问

**https://iruine.github.io/welfare-radar/**

## 数据源

| 源 | 类型 | 更新 |
|---|---|---|
| [free-pool-radar](https://github.com/vikramdex-ops/free-pool-radar) | JSON API | 每 5 小时 |
| [ai-welfare-hub](https://github.com/wynx1123/ai-welfare-hub) | README | 每 24 小时 |
| [free-ai-models](https://github.com/ClawLabsAI/free-ai-models) | JSON | 每日 |

## 运行方式

- GitHub Actions 每小时自动跑 `scrape.py`，提交到 `docs/` 与 `history/`
- 手动：`python scrape.py`
- 本地开发：需要代理访问部分源（Actions 内不需要）

## 说明

- 状态 = 探测时快照，"在线"不代表能注册/调用成功，仅过滤明显死站
- 赠送/签到规则以站点实际显示为准
