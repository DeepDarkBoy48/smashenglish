# F001 整理、性能与换 DeepSeek

前半期（2026-11-01）：Work 整理、性能改进、ZGo 发布已完成，见 [Spec](simple-spec.md) 与 [日记](development-log.md)。下面是追加的 DeepSeek 迁移。

## 追加目标

原 Gemini 项目预付额度用完（402），默认改走 DeepSeek；适配层同时兼容 OpenAI 协议和 Gemini，按模型名路由，换厂商只改环境变量。

## 方案

- 适配层 `my-fastapi-app/llm_provider.py`：对外只有 `generate_json` / `generate_text`；`gemini-*` 走 Google 原生 SDK（原生 Schema、Google 搜索），其余走 OpenAI 兼容协议（`openai` SDK + `base_url`，DeepSeek/OpenAI 通用）。
- 业务层 `gemini.py` → `ai_service.py`：提示词不变，只换调用方式。
- 结构化输出：Gemini 用原生 `response_schema`；DeepSeek 只有 `json_object`，Schema 写进系统提示词。两边返回后统一 Pydantic 校验，失败重试 1 次。
- 思考档位：`minimal`=关闭思考，`low`=low，`medium/high`=high。
- 联网搜索：AI 助教、每日总结在 DeepSeek 用服务端联网搜索，在 Gemini 用 Google 搜索；助教回答末尾附参考来源。
- 模型：默认 `deepseek-flash`（V4.1 Flash）；可选 `deepseek-v4-pro`，配了 `GEMINI_API_KEY` 时再加 Gemini 3 Flash / 3.1 Flash Lite。整体切到 Gemini 只需设 `LLM_DEFAULT_MODEL` / `LLM_LITE_MODEL`。未配 Key 的厂商模型后端不接受。
- 前端：请求头改 `X-LLM-API-Key` / `X-LLM-Feature-Config`，本地存储键改名（旧 Gemini Key 不再发送），慢功能超时放宽到 45–180 秒。
- 复习朗读（TTS）：暂缓，接口返回 503「朗读功能升级中」。

## 进度

| 项 | 状态 |
| --- | --- |
| 适配层（OpenAI 兼容 + Gemini 双后端） | 完成 |
| 前端请求头/模型选项/超时 | 完成，构建通过 |
| 单测 3 项 + DeepSeek 真实调用 10 项 | 全部通过 |
| Gemini 真实调用 10 项 | 全部通过（搜索两项需有搜索额度的 Key） |
| 部署文档（密钥注入方式） | 完成 |
| GitHub 推送、ZGo 发布 | 完成：`0e83144` 已上线，公网健康/就绪/查词/句法分析通过 |
| DeepSeek 充值 | 余额 ¥3.43，待用户处理 |
| 复习朗读 TTS | 暂缓 |

## 部署要点

服务器 `/root/smashenglish/my-fastapi-app/.env`（root-only）写 `DEEPSEEK_API_KEY`，可选 `GEMINI_API_KEY`（原 Key 额度已用完，留空则界面不显示 Gemini）；compose 注入容器环境变量；新增 openai 依赖，必须标准 Dockerfile 全量构建。详见 [部署和回滚](../../deployment/README.md)。

## 验收

- [x] 10 个文本功能在 DeepSeek、Gemini 两个后端真实返回且通过 Schema 校验
- [x] 联网搜索带出处
- [x] 错误 Key、旧模型名、朗读接口行为符合预期
- [x] 线上发布后页面实测（句法分析页真实生成，约 25 秒）
- [ ] 用户验收
