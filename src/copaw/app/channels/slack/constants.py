2# -*- coding: utf-8 -*-
"""Slack channel constants."""

# Token cache TTL (1 hour)
SLACK_TOKEN_TTL_SECONDS = 3600

# Time debounce (300ms) - same as DingTalk
SLACK_DEBOUNCE_SECONDS = 0.3

# Short suffix length for session_id from conversation_id
SLACK_SESSION_ID_SUFFIX_LEN = 8

# Slack message type to runtime content type mapping
SLACK_TYPE_MAPPING = {
    "image": "image",
    "file": "file",
}

# Maximum number of processed message IDs to cache (deduplication)
SLACK_PROCESSED_IDS_MAX = 1000

# Maximum number of channel info cache entries
SLACK_CHANNEL_CACHE_MAX = 100

# Maximum number of user info cache entries
SLACK_USER_CACHE_MAX = 500

# Timeout for Slack API requests (seconds)
SLACK_API_TIMEOUT = 15

# Maximum file size for uploads (50MB - Slack limit)
SLACK_FILE_MAX_BYTES = 50 * 1024 * 1024

# Socket Mode connection max reconnect attempts
SLACK_SOCKET_MAX_RECONNECT = 5

# Socket Mode reconnect delay (seconds)
SLACK_SOCKET_RECONNECT_DELAY = 5
