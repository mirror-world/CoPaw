# -*- coding: utf-8 -*-
"""Slack Socket Mode event handler: message -> native dict -> enqueue."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Dict, List, Optional

from agentscope_runtime.engine.schemas.agent_schemas import (
    TextContent,
    ImageContent,
    FileContent,
)

from ..base import ContentType
from .constants import SLACK_PROCESSED_IDS_MAX
from .utils import (
    extract_text_from_slack_blocks,
    extract_text_from_attachments,
    sender_display_string,
    short_session_id_from_channel_id,
)

logger = logging.getLogger(__name__)


class SlackChannelHandler:
    """Internal handler: convert Slack message to native dict, enqueue via
    manager (thread-safe). Uses Socket Mode to receive events.
    """

    def __init__(
        self,
        main_loop: asyncio.AbstractEventLoop,
        enqueue_callback: Optional[Callable[[Any], None]],
        bot_prefix: str,
        channel_ref: Any,
    ):
        """
        Args:
            main_loop: Main asyncio event loop
            enqueue_callback: Callback to enqueue message to manager
            bot_prefix: Prefix for bot messages
            channel_ref: Reference to SlackChannel instance for API calls
        """
        self._main_loop = main_loop
        self._enqueue_callback = enqueue_callback
        self._bot_prefix = bot_prefix
        self._channel_ref = channel_ref
        
        # Processed message IDs for deduplication
        self._processed_message_ids: Dict[str, float] = {}

    def _emit_native_threadsafe(self, native: dict) -> None:
        """Enqueue native payload to manager (thread-safe)."""
        if self._enqueue_callback:
            self._main_loop.call_soon_threadsafe(
                self._enqueue_callback,
                native,
            )

    def _is_duplicate_message(self, event_id: str) -> bool:
        """Check if message was already processed (deduplication)."""
        import time
        now = time.time()
        
        # Clean old entries
        if len(self._processed_message_ids) > SLACK_PROCESSED_IDS_MAX:
            cutoff = now - 3600  # Keep 1 hour
            self._processed_message_ids = {
                k: v for k, v in self._processed_message_ids.items()
                if v > cutoff
            }
        
        if event_id in self._processed_message_ids:
            return True
        
        self._processed_message_ids[event_id] = now
        return False

    async def _download_file(
        self,
        file_info: dict,
    ) -> Optional[str]:
        """Download file from Slack and return local path or URL."""
        if not self._channel_ref:
            return None
        
        file_url = file_info.get("url_private")
        if not file_url:
            return None
        
        try:
            # Use channel's download method
            local_path = await self._channel_ref._download_slack_file(
                file_url=file_url,
                filename=file_info.get("name", "file"),
            )
            return local_path
        except Exception:
            logger.exception("failed to download slack file")
            return None

    async def _download_image(
        self,
        file_info: dict,
    ) -> Optional[str]:
        """Download image from Slack and return local path or URL."""
        return await self._download_file(file_info)

    def _parse_message_event(self, event: dict) -> Dict[str, Any]:
        """Parse Slack message event into content parts."""
        content_parts: List[Any] = []
        text_parts: List[str] = []
        
        # Extract text from message
        text = (event.get("text") or "").strip()
        
        # Parse blocks if present (block kit messages)
        blocks = event.get("blocks", [])
        if blocks:
            block_text = extract_text_from_slack_blocks(blocks)
            if block_text:
                text_parts.append(block_text)
        
        # Parse attachments
        attachments = event.get("attachments", [])
        if attachments:
            attachment_text = extract_text_from_attachments(attachments)
            if attachment_text:
                text_parts.append(attachment_text)
        
        # Add plain text if present
        if text:
            text_parts.append(text)
        
        # Combine text
        combined_text = "\n".join(filter(None, text_parts))
        if combined_text:
            content_parts.append(
                TextContent(type=ContentType.TEXT, text=combined_text)
            )
        
        # Parse files
        files = event.get("files", [])
        for file_info in files:
            if not isinstance(file_info, dict):
                continue
            
            file_type = file_info.get("filetype", "").lower()
            mimetype = file_info.get("mimetype", "").lower()
            
            # Determine content type
            is_image = (
                file_type in ("png", "jpg", "jpeg", "gif", "webp") or
                mimetype.startswith("image/")
            )
            
            if is_image:
                # TODO: Use ImageContent when async download is supported
                content_parts.append(
                    FileContent(
                        type=ContentType.FILE,
                        file_url=file_info.get("url_private", ""),
                    )
                )
            else:
                content_parts.append(
                    FileContent(
                        type=ContentType.FILE,
                        file_url=file_info.get("url_private", ""),
                    )
                )
        
        return {"content_parts": content_parts}

    async def handle_message_event(
        self,
        client: Any,
        event: dict,
        event_id: str,
        event_time: int,
    ) -> None:
        """Handle Slack message event (app_mention or message)."""
        try:
            # Deduplication
            if self._is_duplicate_message(event_id):
                logger.debug("slack: duplicate message ignored: %s", event_id)
                return
            
            # Get channel info
            channel_id = event.get("channel") or event.get("channel_id", "")
            if not channel_id:
                logger.warning("slack: no channel in event")
                return
            
            # Get user info
            user_id = event.get("user") or event.get("user_id", "")
            if not user_id:
                logger.debug("slack: no user in event (possibly bot)")
                return
            
            # Skip bot messages
            bot_id = event.get("bot_id")
            bot_profile = event.get("bot_profile", {})
            if bot_id or (bot_profile and bot_profile.get("id")):
                logger.debug("slack: skip bot message: %s", bot_id or "unknown")
                return
            
            # Get user display name
            user_name = ""
            if hasattr(self._channel_ref, '_get_user_name'):
                user_name = await self._channel_ref._get_user_name(user_id)
            
            # Build sender display string
            sender_display = sender_display_string(user_name, user_id)
            
            # Parse message content
            parsed = self._parse_message_event(event)
            content_parts = parsed.get("content_parts", [])
            
            if not content_parts:
                logger.debug("slack: no content in message, skip")
                return
            
            # Build session_id from channel_id
            session_id = short_session_id_from_channel_id(channel_id)
            
            # Build meta
            meta: Dict[str, Any] = {
                "slack_channel_id": channel_id,
                "slack_user_id": user_id,
                "slack_event_id": event_id,
                "slack_event_time": event_time,
                "slack_thread_ts": event.get("thread_ts"),
            }
            
            # Build native payload
            native = {
                "channel_id": "slack",
                "sender_id": sender_display,
                "user_id": user_id,
                "session_id": session_id,
                "content_parts": content_parts,
                "meta": meta,
            }
            
            logger.info(
                "slack recv: from=%s channel=%s text_len=%s",
                sender_display[:40],
                channel_id[:20] if channel_id else "",
                len((event.get("text") or "")),
            )
            
            # Enqueue to manager
            self._emit_native_threadsafe(native)
            
        except Exception:
            logger.exception("slack handle_message_event failed")

    def handle_app_mention(
        self,
        client: Any,
        event: dict,
        event_id: str,
        event_time: int,
    ) -> None:
        """Handle app_mention event (sync wrapper)."""
        asyncio.run_coroutine_threadsafe(
            self.handle_message_event(
                client=client,
                event=event,
                event_id=event_id,
                event_time=event_time,
            ),
            self._main_loop,
        )

    def handle_message(
        self,
        client: Any,
        event: dict,
        event_id: str,
        event_time: int,
    ) -> None:
        """Handle message event (sync wrapper)."""
        asyncio.run_coroutine_threadsafe(
            self.handle_message_event(
                client=client,
                event=event,
                event_id=event_id,
                event_time=event_time,
            ),
            self._main_loop,
        )
