# Slack 频道配置指南

本文档介绍如何在 CoPaw 中配置和使用 Slack 频道。

## 前置准备

### 1. 创建 Slack App

1. 访问 [https://api.slack.com/apps](https://api.slack.com/apps)
2. 点击 **Create New App**
3. 选择 **From scratch**
4. 输入 App Name（例如：CoPaw Bot）
5. 选择你的 Slack Workspace

### 2. 配置 Bot Token

1. 在左侧菜单点击 **OAuth & Permissions**
2. 在 **Scopes** 部分，添加以下 Bot Token Scopes：
   - `app_mentions:read` - 读取提及机器人的消息
   - `channels:history` - 读取频道消息历史
   - `channels:read` - 读取频道信息
   - `chat:write` - 发送消息
   - `files:read` - 读取文件
   - `files:write` - 上传文件
   - `im:history` - 读取私信消息
   - `im:read` - 读取私信信息
   - `im:write` - 发送私信
   - `groups:history` - 读取群组消息
   - `groups:read` - 读取群组信息
   - `groups:write` - 发送群组消息
   - `mpim:history` - 读取多人私信
   - `mpim:read` - 读取多人私信信息
   - `mpim:write` - 发送多人私信
   - `users:read` - 读取用户信息

3. 滚动到页面顶部，点击 **Install to Workspace**
4. 授权后，复制 **Bot User OAuth Token**（以 `xoxb-` 开头）

### 3. 启用 Socket Mode

1. 在左侧菜单点击 **Socket Mode**
2. 开启 **Enable Socket Mode**
3. 点击 **Generate Token** 创建 App-Level Token
4. 复制生成的 Token（以 `xapp-` 开头）

### 4. 配置 Event Subscriptions

1. 在左侧菜单点击 **Event Subscriptions**
2. 开启 **Enable Events**
3. 订阅以下 Bot Events：
   - `app_mention` - 当有人提及机器人时
   - `message` - 消息事件（需要在 Subscriptions 中添加）

4. 点击 **Save Changes**

### 5. 将 Bot 添加到频道

1. 在 Slack 中找到你想让 Bot 工作的频道
2. 输入 `/invite @CoPaw Bot`（替换为你的 Bot 名称）
3. 或者在频道信息中点击 **Add apps**

## CoPaw 配置

### 配置文件方式

编辑 `config.json` 文件，添加 Slack 配置：

```json
{
  "channels": {
    "slack": {
      "enabled": true,
      "bot_token": "xoxb-your-bot-token-here",
      "app_token": "xapp-your-app-token-here",
      "bot_prefix": "[CoPaw] ",
      "media_dir": "~/.copaw/media"
    }
  }
}
```

### 环境变量方式

你也可以使用环境变量：

```bash
export SLACK_CHANNEL_ENABLED=1
export SLACK_BOT_TOKEN=xoxb-your-bot-token-here
export SLACK_APP_TOKEN=xapp-your-app-token-here
export SLACK_BOT_PREFIX="[CoPaw] "
export SLACK_MEDIA_DIR=~/.copaw/media
```

## 启动 CoPaw

配置完成后，启动 CoPaw：

```bash
copaw app
```

## 使用方式

### 私信机器人

直接在 Slack 中私信你的 Bot 即可开始对话。

### 在频道中使用

在公共频道或群组中，需要 **@提及** 机器人才能触发回复：

```
@CoPaw Bot 今天天气怎么样？
```

### 定时任务

CoPaw 支持定时任务，可以定期向 Slack 频道发送消息。配置示例：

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

## 常见问题

### Bot 没有响应

1. 检查 Bot Token 和 App Token 是否正确
2. 确认 Bot 已添加到相关频道
3. 检查 CoPaw 日志是否有错误信息

### 无法上传文件

确保 Bot 有 `files:write` 权限，并且文件大小不超过 50MB（Slack 限制）。

### Socket Mode 连接失败

1. 检查网络连接
2. 确认 App-Level Token 正确
3. 确认已在 Slack App 配置中启用 Socket Mode

## 相关资源

- [Slack API 文档](https://api.slack.com/)
- [Slack Bolt Python SDK](https://slack.dev/bolt-python/)
- [CoPaw 文档](https://copaw.agentscope.io/)
