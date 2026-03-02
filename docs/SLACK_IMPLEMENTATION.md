# Slack 渠道实现总结

## 概述

参考 `app/channels/dingtalk` 和 `app/channels/feishu` 的实现，为 CoPaw 添加了 Slack 渠道支持。

## 实现内容

### 1. 新增文件

```
src/copaw/app/channels/slack/
├── __init__.py      # 包导出
├── channel.py       # SlackChannel 主类实现
├── constants.py     # 常量定义
├── handler.py       # Slack Event API 回调处理器
└── utils.py         # 工具函数
```

### 2. 修改文件

- `src/copaw/config/config.py` - 添加 `SlackConfig` 配置类
- `src/copaw/app/channels/registry.py` - 注册 Slack 渠道
- `pyproject.toml` - 添加 `slack-bolt` 和 `slack_sdk` 依赖

### 3. 文档

- `docs/SLACK_SETUP.md` - Slack 配置和使用指南

## 核心功能

### 消息接收

- 使用 **Slack Socket Mode** 接收消息（无需公网 IP）
- 支持 `app_mention` 和 `message` 事件
- 自动去重（基于 event_id）
- 支持文本、图片、文件消息

### 消息发送

- 通过 Slack Web API 发送消息
- 支持文本消息（`chat.postMessage`）
- 支持文件上传（`files.upload`）
- 支持线程回复（thread_ts）

### 会话管理

- session_id = channel_id 的后 8 位字符（用于定时任务查找）
- 持久化 channel 映射到磁盘（`~/.copaw/config/slack_channels.json`）
- 支持主动推送（proactive send）

### 用户/频道信息缓存

- 用户名称缓存（避免频繁 API 调用）
- 频道信息缓存
- 自动清理过期缓存

## 配置方式

### config.json

```json
{
  "channels": {
    "slack": {
      "enabled": true,
      "bot_token": "xoxb-...",
      "app_token": "xapp-...",
      "bot_prefix": "[CoPaw] ",
      "media_dir": "~/.copaw/media"
    }
  }
}
```

### 环境变量

```bash
export SLACK_CHANNEL_ENABLED=1
export SLACK_BOT_TOKEN=xoxb-...
export SLACK_APP_TOKEN=xapp-...
export SLACK_BOT_PREFIX="[CoPaw] "
export SLACK_MEDIA_DIR=~/.copaw/media
```

## 依赖

- `slack-bolt>=1.18.0` - Slack Bolt 框架
- `slack_sdk>=3.27.0` - Slack SDK

## 使用示例

### 私信机器人

直接在 Slack 中私信 Bot 即可。

### 频道中使用

```
@CoPaw Bot 今天天气怎么样？
```

### 定时任务

```json
{
  "agents": {
    "defaults": {
      "heartbeat": {
        "every": "0 8 * * *",
        "target": "slack:channel:C1234567890"
      }
    }
  }
}
```

## 设计要点

### 1. Socket Mode

使用 Socket Mode 而非 HTTP Event API，优势：
- 无需公网 IP
- 无需配置回调 URL
- 实时双向通信
- 开发调试更方便

### 2. 线程模型

- Socket Mode 在后台线程运行
- 事件处理通过 `asyncio.run_coroutine_threadsafe` 转发到主事件循环
- 与 DingTalk/Feishu 实现保持一致

### 3. 会话追踪

- 从消息事件提取 `channel_id` 和 `thread_ts`
- 保存到内存和磁盘
- 支持定时任务主动推送

### 4. 消息去重

- 基于 `event_id` 去重
- 缓存最近 1000 个消息 ID
- 自动清理 1 小时前的记录

### 5. 文件处理

- 下载：通过 Web API + Bot Token 授权
- 上传：支持图片/文件，最大 50MB（Slack 限制）
- 存储：本地 `media_dir` 目录

## 与 DingTalk/Feishu 对比

| 特性 | DingTalk | Feishu | Slack |
|------|----------|--------|-------|
| 接收方式 | Stream SDK | WebSocket (lark-oapi) | Socket Mode (slack-bolt) |
| 发送方式 | sessionWebhook / Open API | Open API | Web API |
| 会话 ID | conversation_id 后缀 | chat_id/open_id 后缀 | channel_id 后缀 |
| 文件上传 | 支持 | 支持 | 支持 |
| 消息去重 | 否 | 是 (message_id) | 是 (event_id) |

## 注意事项

1. **Token 权限**：确保 Bot Token 有所需的所有 scopes
2. **文件大小**：上传文件不能超过 50MB
3. **速率限制**：Slack API 有速率限制，大量发送需注意
4. **Socket 连接**：最多支持 10 个并发 Socket 连接

## 测试建议

1. 单元测试
   - 消息解析（blocks、attachments）
   - 会话 ID 生成
   - 用户名称格式化

2. 集成测试
   - Socket Mode 连接
   - 消息收发
   - 文件上传下载

3. 手动测试
   - 私信对话
   - 频道提及
   - 定时任务推送

## 后续优化

1. 支持更多消息类型（投票、表单等）
2. 支持消息反应（reactions）
3. 支持富文本格式化
4. 支持批量消息发送
5. 增加消息速率限制处理
