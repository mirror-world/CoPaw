# -*- coding: utf-8 -*-
# pylint: disable=too-many-statements,too-many-branches
# pylint: disable=too-many-return-statements
"""Slack Channel.

Uses slack_bolt Socket Mode to receive events (no public IP required).
Sends via Slack Web API. Supports text, image, file.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple
from collections import OrderedDict

import aiohttp

from agentscope_runtime.engine.schemas.agent_schemas import (
    FileContent,
    ImageContent,
    TextContent,
)

from ..base import (
    BaseChannel,
    ContentType,
    OnReplySent,
    OutgoingContentPart,
    ProcessHandler,
)
from ..utils import file_url_to_local_path

from ....config.config import SlackConfig as SlackChannelConfig
from ....config.utils import get_config_path

from .constants import (
    SLACK_TOKEN_TTL_SECONDS,
    SLACK_DEBOUNCE_SECONDS,
    SLACK_SESSION_ID_SUFFIX_LEN,
    SLACK_FILE_MAX_BYTES,
    SLACK_USER_CACHE_MAX,
    SLACK_API_TIMEOUT,
)
from .utils import (
    short_session_id_from_channel_id,
    sender_display_string,
)
from .handler import SlackChannelHandler

if TYPE_CHECKING:
    from agentscope_runtime.engine.schemas.agent_schemas import AgentRequest

logger = logging.getLogger(__name__)

# Try to import slack_bolt
try:
    from slack_bolt import App
    from slack_bolt.adapter.socket_mode import SocketModeHandler
    SLACK_BOLT_AVAILABLE = True
except ImportError:
    SLACK_BOLT_AVAILABLE = False
    App = None
    SocketModeHandler = None


class SlackChannel(BaseChannel):
    """Slack Channel: Socket Mode receive -> Web API send.
    
    Session: session_id = short suffix of channel_id (for cron lookup).
    We store (channel_id, thread_ts) for send target resolution.
    """

    channel = "slack"

    def __init__(
        self,
        process: ProcessHandler,
        enabled: bool,
        bot_token: str,
        app_token: str,
        bot_prefix: str = "[BOT] ",
        media_dir: str = "~/.copaw/media",
        on_reply_sent: OnReplySent = None,
        show_tool_details: bool = True,
    ):
        super().__init__(
            process,
            on_reply_sent=on_reply_sent,
            show_tool_details=show_tool_details,
        )
        self.enabled = enabled
        self.bot_token = bot_token
        self.app_token = app_token
        self.bot_prefix = bot_prefix
        self._media_dir = Path(media_dir).expanduser()

        self._app: Optional[App] = None
        self._socket_handler: Optional[SocketModeHandler] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stop_event = threading.Event()
        self._http: Optional[aiohttp.ClientSession] = None
        self._handler: Optional[SlackChannelHandler] = None

        # Cache: channel_id -> channel info
        self._channel_cache: OrderedDict[str, dict] = OrderedDict()
        self._channel_cache_lock = asyncio.Lock()
        
        # Cache: user_id -> user name
        self._user_cache: OrderedDict[str, str] = OrderedDict()
        self._user_cache_lock = asyncio.Lock()
        
        # Store channel info for proactive send
        # Key: short session_id, Value: (channel_id, thread_ts or None)
        self._channel_store: Dict[str, Tuple[str, Optional[str]]] = {}
        self._channel_store_lock = asyncio.Lock()

        # Debounce settings
        self._debounce_seconds = SLACK_DEBOUNCE_SECONDS

    @classmethod
    def from_env(
        cls,
        process: ProcessHandler,
        on_reply_sent: OnReplySent = None,
    ) -> "SlackChannel":
        return cls(
            process=process,
            enabled=os.getenv("SLACK_CHANNEL_ENABLED", "0") == "1",
            bot_token=os.getenv("SLACK_BOT_TOKEN", ""),
            app_token=os.getenv("SLACK_APP_TOKEN", ""),
            bot_prefix=os.getenv("SLACK_BOT_PREFIX", "[BOT] "),
            media_dir=os.getenv("SLACK_MEDIA_DIR", "~/.copaw/media"),
            on_reply_sent=on_reply_sent,
        )

    @classmethod
    def from_config(
        cls,
        process: ProcessHandler,
        config: SlackChannelConfig,
        on_reply_sent: OnReplySent = None,
        show_tool_details: bool = True,
    ) -> "SlackChannel":
        return cls(
            process=process,
            enabled=config.enabled,
            bot_token=config.bot_token or "",
            app_token=config.app_token or "",
            bot_prefix=config.bot_prefix or "[BOT] ",
            media_dir=config.media_dir or "~/.copaw/media",
            on_reply_sent=on_reply_sent,
            show_tool_details=show_tool_details,
        )

    # ==================== Session and Target Resolution ====================

    def resolve_session_id(
        self,
        sender_id: str,
        channel_meta: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Session_id = short suffix of channel_id for cron lookup."""
        meta = channel_meta or {}
        channel_id = meta.get("slack_channel_id") or ""
        if channel_id:
            return short_session_id_from_channel_id(channel_id)
        return f"{self.channel}:{sender_id}"

    def build_agent_request_from_native(
        self,
        native_payload: Any,
    ) -> "AgentRequest":
        """Build AgentRequest from Slack native dict (content_parts)."""
        payload = native_payload if isinstance(native_payload, dict) else {}
        channel_id = payload.get("channel_id") or self.channel
        sender_id = payload.get("sender_id") or ""
        content_parts = payload.get("content_parts") or []
        meta = dict(payload.get("meta") or {})
        session_id = payload.get("session_id") or self.resolve_session_id(
            sender_id, meta
        )
        user_id = meta.get("slack_user_id") or payload.get("user_id") or sender_id
        
        request = self.build_agent_request_from_user_content(
            channel_id=channel_id,
            sender_id=user_id,
            session_id=session_id,
            content_parts=content_parts,
            channel_meta=meta,
        )
        return request

    def to_handle_from_target(
        self,
        *,
        user_id: str,
        session_id: str,
    ) -> str:
        """Build to_handle key for proactive send (by session_id)."""
        if session_id:
            return f"slack:sw:{session_id}"
        return f"slack:user:{user_id}"

    def _route_from_handle(self, to_handle: str) -> Dict[str, Any]:
        """Parse to_handle -> channel_id, thread_ts."""
        s = (to_handle or "").strip()
        
        if s.startswith("slack:sw:"):
            session_id = s.replace("slack:sw:", "", 1)
            return {"session_key": session_id}
        
        if s.startswith("slack:channel:"):
            channel_id = s.replace("slack:channel:", "", 1)
            return {"channel_id": channel_id, "thread_ts": None}
        
        if s.startswith("slack:user:"):
            user_id = s.replace("slack:user:", "", 1)
            return {"user_id": user_id}
        
        # Direct channel ID
        if s.startswith("C") or s.startswith("D"):
            return {"channel_id": s, "thread_ts": None}
        
        return {"channel_id": s, "thread_ts": None}

    # ==================== Channel Store (for proactive send) ====================

    def _channel_store_path(self) -> Path:
        """Path to persist channel mapping."""
        return get_config_path().parent / "slack_channels.json"

    def _load_channel_store_from_disk(self) -> None:
        """Load channel store from disk."""
        path = self._channel_store_path()
        if not path.is_file():
            return
        try:
            import json
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self._channel_store.update(data)
        except Exception:
            logger.debug("slack load channel store failed", exc_info=True)

    def _save_channel_store_to_disk(self) -> None:
        """Persist channel store to disk."""
        path = self._channel_store_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            import json
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._channel_store, f, indent=2, ensure_ascii=False)
        except Exception:
            logger.debug("slack save channel store failed", exc_info=True)

    async def _save_channel_info(
        self,
        session_key: str,
        channel_id: str,
        thread_ts: Optional[str] = None,
    ) -> None:
        """Save channel info for proactive send."""
        async with self._channel_store_lock:
            self._channel_store[session_key] = (channel_id, thread_ts)
            self._save_channel_store_to_disk()

    async def _load_channel_info(
        self,
        session_key: str,
    ) -> Optional[Tuple[str, Optional[str]]]:
        """Load channel info for proactive send."""
        async with self._channel_store_lock:
            out = self._channel_store.get(session_key)
            if out is not None:
                return out
            self._load_channel_store_from_disk()
            return self._channel_store.get(session_key)

    # ==================== User/Channel Cache ====================

    async def _get_user_name(self, user_id: str) -> Optional[str]:
        """Get user display name from cache or Slack API."""
        if not user_id:
            return None
        
        async with self._user_cache_lock:
            if user_id in self._user_cache:
                return self._user_cache[user_id]
        
        try:
            # Try to get from Slack API
            user_info = await self._api_call("users.info", {"user": user_id})
            if user_info and user_info.get("ok"):
                user = user_info.get("user", {})
                name = (
                    user.get("display_name")
                    or user.get("real_name")
                    or user.get("name", "")
                )
                if name:
                    async with self._user_cache_lock:
                        if len(self._user_cache) >= SLACK_USER_CACHE_MAX:
                            self._user_cache.popitem(last=False)
                        self._user_cache[user_id] = name
                    return name
        except Exception:
            logger.debug("slack get user name failed: %s", user_id[:16])
        
        return None

    async def _get_channel_name(self, channel_id: str) -> Optional[str]:
        """Get channel name from cache or Slack API."""
        if not channel_id:
            return None
        
        async with self._channel_cache_lock:
            if channel_id in self._channel_cache:
                return self._channel_cache[channel_id].get("name")
        
        try:
            channel_info = await self._api_call(
                "conversations.info",
                {"channel": channel_id},
            )
            if channel_info and channel_info.get("ok"):
                channel = channel_info.get("channel", {})
                name = channel.get("name") or channel.get("purpose", {}).get("value", "")
                if name:
                    async with self._channel_cache_lock:
                        if len(self._channel_cache) >= SLACK_USER_CACHE_MAX:
                            self._channel_cache.popitem(last=False)
                        self._channel_cache[channel_id] = channel
                    return name
        except Exception:
            logger.debug("slack get channel name failed: %s", channel_id[:16])
        
        return None

    # ==================== Slack API ====================

    async def _api_call(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Call Slack Web API."""
        if not self._http:
            return None
        
        url = f"https://slack.com/api/{method}"
        headers = {"Authorization": f"Bearer {self.bot_token}"}
        
        try:
            async with self._http.post(
                url,
                data=params or {},
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=SLACK_API_TIMEOUT),
            ) as resp:
                result = await resp.json()
                if not result.get("ok"):
                    logger.warning(
                        "slack api %s error: %s",
                        method,
                        result.get("error"),
                    )
                return result
        except Exception:
            logger.exception("slack api call failed: %s", method)
            return None

    async def _download_slack_file(
        self,
        file_url: str,
        filename: str,
    ) -> Optional[str]:
        """Download file from Slack and save to media_dir."""
        if not self._http:
            return None
        
        try:
            headers = {"Authorization": f"Bearer {self.bot_token}"}
            async with self._http.get(
                file_url,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=SLACK_API_TIMEOUT),
            ) as resp:
                if resp.status >= 400:
                    logger.warning(
                        "slack download failed: status=%s",
                        resp.status,
                    )
                    return None
                
                self._media_dir.mkdir(parents=True, exist_ok=True)
                local_path = self._media_dir / filename
                
                data = await resp.read()
                await asyncio.to_thread(local_path.write_bytes, data)
                
                logger.info(
                    "slack download ok: size=%s path=%s",
                    len(data),
                    local_path,
                )
                return str(local_path)
        except Exception:
            logger.exception("slack download failed: %s", file_url[:80])
            return None

    async def _upload_file(
        self,
        file_path: str,
        channel_id: str,
        thread_ts: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Upload file to Slack."""
        try:
            loop = asyncio.get_running_loop()
            file_data = await loop.run_in_executor(
                None,
                Path(file_path).read_bytes,
            )
            
            if len(file_data) > SLACK_FILE_MAX_BYTES:
                logger.warning(
                    "slack upload file too large: %s bytes",
                    len(file_data),
                )
                return None
            
            form = aiohttp.FormData()
            form.add_field(
                "channels",
                channel_id,
                content_type="text/plain",
            )
            form.add_field(
                "file",
                file_data,
                filename=Path(file_path).name,
                content_type="application/octet-stream",
            )
            if thread_ts:
                form.add_field(
                    "thread_ts",
                    thread_ts,
                    content_type="text/plain",
                )
            
            headers = {"Authorization": f"Bearer {self.bot_token}"}
            async with self._http.post(
                "https://slack.com/api/files.upload",
                data=form,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=SLACK_API_TIMEOUT),
            ) as resp:
                result = await resp.json()
                if not result.get("ok"):
                    logger.warning(
                        "slack upload failed: %s",
                        result.get("error"),
                    )
                    return None
                return result
        except Exception:
            logger.exception("slack upload failed: %s", file_path)
            return None

    async def _send_message(
        self,
        channel_id: str,
        text: str,
        thread_ts: Optional[str] = None,
    ) -> bool:
        """Send text message to Slack."""
        params = {
            "channel": channel_id,
            "text": text,
        }
        if thread_ts:
            params["thread_ts"] = thread_ts
        
        result = await self._api_call("chat.postMessage", params)
        return bool(result and result.get("ok"))

    # ==================== Lifecycle ====================

    async def start(self) -> None:
        """Start Slack Socket Mode connection."""
        if not self.enabled:
            logger.info("slack channel disabled, skip start")
            return
        
        if not SLACK_BOLT_AVAILABLE:
            logger.warning(
                "slack_bolt not installed. Install with: pip install slack-bolt slack_sdk",
            )
            return
        
        if not self.bot_token or not self.app_token:
            logger.warning("slack bot_token or app_token not configured")
            return
        
        self._loop = asyncio.get_running_loop()
        
        # Create aiohttp session
        self._http = aiohttp.ClientSession()
        
        # Create Slack app and handler
        self._app = App(token=self.bot_token)
        self._handler = SlackChannelHandler(
            main_loop=self._loop,
            enqueue_callback=self._enqueue,
            bot_prefix=self.bot_prefix,
            channel_ref=self,
        )
        
        # Register event handlers
        @self._app.event("app_mention")
        def handle_app_mention(body: dict, say: callable, client: Any):
            event = body.get("event", {})
            self._handler.handle_app_mention(
                client=client,
                event=event,
                event_id=event.get("event_id", ""),
                event_time=event.get("ts", 0),
            )
        
        @self._app.event("message")
        def handle_message(body: dict, say: callable, client: Any):
            event = body.get("event", {})
            # Skip messages with subtype (e.g. bot_message, message_changed)
            if event.get("subtype"):
                return
            self._handler.handle_message(
                client=client,
                event=event,
                event_id=event.get("event_id", ""),
                event_time=event.get("ts", 0),
            )
        
        # Start Socket Mode
        self._socket_handler = SocketModeHandler(
            app=self._app,
            app_token=self.app_token,
        )
        
        # Start in background thread
        self._stop_event.clear()
        self._socket_thread = threading.Thread(
            target=self._run_socket_mode,
            daemon=True,
        )
        self._socket_thread.start()
        
        logger.info("slack channel started (Socket Mode)")

    def _run_socket_mode(self) -> None:
        """Run Socket Mode in background thread."""
        try:
            self._socket_handler.start()
        except Exception:
            logger.exception("slack socket mode error")
        finally:
            if not self._stop_event.is_set():
                logger.info("slack socket mode stopped")

    async def stop(self) -> None:
        """Stop Slack channel."""
        self._stop_event.set()
        
        if self._socket_handler:
            try:
                self._socket_handler.stop()
            except Exception:
                pass
        
        if self._http:
            await self._http.close()
            self._http = None
        
        logger.info("slack channel stopped")

    # ==================== Send ====================

    async def _get_channel_for_send(
        self,
        to_handle: str,
        meta: Optional[Dict[str, Any]],
    ) -> Optional[Tuple[str, Optional[str]]]:
        """Resolve channel_id and thread_ts for sending."""
        m = meta or {}
        channel_id = m.get("slack_channel_id")
        thread_ts = m.get("slack_thread_ts")
        
        if channel_id:
            return (channel_id, thread_ts)
        
        route = self._route_from_handle(to_handle)
        session_key = route.get("session_key")
        if session_key:
            info = await self._load_channel_info(session_key)
            if info:
                return info
        
        channel_id = route.get("channel_id")
        if channel_id:
            return (channel_id, route.get("thread_ts"))
        
        return None

    async def send(
        self,
        to_handle: str,
        text: str,
        meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Send text message to Slack."""
        channel_info = await self._get_channel_for_send(to_handle, meta)
        if not channel_info:
            logger.warning("slack send: no channel for to_handle=%s", to_handle)
            return
        
        channel_id, thread_ts = channel_info
        full_text = (self.bot_prefix + text) if text else self.bot_prefix
        
        success = await self._send_message(
            channel_id=channel_id,
            text=full_text,
            thread_ts=thread_ts,
        )
        
        if success:
            logger.info(
                "slack send ok: channel=%s text_len=%s",
                channel_id[:20],
                len(text),
            )
        else:
            logger.warning(
                "slack send failed: channel=%s",
                channel_id[:20],
            )

    async def send_media(
        self,
        to_handle: str,
        part: OutgoingContentPart,
        meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Send media (image/file) to Slack."""
        channel_info = await self._get_channel_for_send(to_handle, meta)
        if not channel_info:
            logger.warning("slack send_media: no channel for to_handle=%s", to_handle)
            return
        
        channel_id, thread_ts = channel_info
        ptype = getattr(part, "type", None)
        
        # Get file path
        file_path = None
        if ptype == ContentType.IMAGE:
            image_url = getattr(part, "image_url", None)
            if image_url:
                file_path = file_url_to_local_path(image_url)
        elif ptype == ContentType.FILE:
            file_url = getattr(part, "file_url", None)
            if file_url:
                file_path = file_url_to_local_path(file_url)
        
        if not file_path:
            return
        
        result = await self._upload_file(
            file_path=file_path,
            channel_id=channel_id,
            thread_ts=thread_ts,
        )
        
        if result:
            logger.info(
                "slack send_media ok: channel=%s file=%s",
                channel_id[:20],
                file_path,
            )
        else:
            logger.warning(
                "slack send_media failed: channel=%s",
                channel_id[:20],
            )

    # ==================== Consume ====================

    async def _before_consume_process(self, request: "AgentRequest") -> None:
        """Save channel info before processing (for proactive send)."""
        meta = getattr(request, "channel_meta", None) or {}
        channel_id = meta.get("slack_channel_id")
        thread_ts = meta.get("slack_thread_ts")
        session_id = getattr(request, "session_id", "")
        
        if channel_id and session_id:
            session_key = f"slack:sw:{session_id}"
            await self._save_channel_info(session_key, channel_id, thread_ts)

    def get_to_handle_from_request(self, request: "AgentRequest") -> str:
        """Resolve send target from request (use session_id for threads)."""
        session_id = getattr(request, "session_id", "")
        if session_id:
            return self.to_handle_from_target(
                user_id=getattr(request, "user_id", ""),
                session_id=session_id,
            )
        return getattr(request, "user_id", "") or ""

    def get_on_reply_sent_args(
        self,
        request: "AgentRequest",
        to_handle: str,
    ) -> tuple:
        """Args for _on_reply_sent callback."""
        session_id = getattr(request, "session_id", "")
        return (to_handle, session_id)
