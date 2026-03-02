# -*- coding: utf-8 -*-
"""Slack channel utility functions."""

from __future__ import annotations

import re
from typing import Any, Optional


def sender_display_string(
    display_name: str,
    user_id: str,
) -> str:
    """Build sender display string as nickname#last4(user_id).
    
    Example: "John#1234"
    """
    display_name = (display_name or "").strip()
    user_id = str(user_id or "").strip()
    
    if not display_name and not user_id:
        return "unknown_????"
    
    suffix = user_id[-4:] if len(user_id) >= 4 else (user_id or "????")
    return f"{(display_name or 'unknown')}#{suffix}"


def short_session_id_from_channel_id(channel_id: str) -> str:
    """Use last N chars of channel_id as session_id for cron lookup."""
    from .constants import SLACK_SESSION_ID_SUFFIX_LEN
    n = SLACK_SESSION_ID_SUFFIX_LEN
    return channel_id[-n:] if len(channel_id) >= n else channel_id


def extract_text_from_slack_blocks(blocks: list) -> str:
    """Extract plain text from Slack block kit message blocks.
    
    Slack messages use block kit format. This function extracts
    text from text blocks, section blocks, etc.
    """
    text_parts = []
    
    if not isinstance(blocks, list):
        return ""
    
    for block in blocks:
        if not isinstance(block, dict):
            continue
        
        block_type = block.get("type", "")
        
        if block_type == "section":
            # Section block can have text, fields, or accessory
            text_obj = block.get("text")
            if isinstance(text_obj, dict):
                text_parts.append(text_obj.get("text", ""))
            
            # Fields
            fields = block.get("fields", [])
            for field in fields:
                if isinstance(field, dict):
                    text_parts.append(field.get("text", ""))
        
        elif block_type == "header":
            text_obj = block.get("text")
            if isinstance(text_obj, dict):
                text_parts.append(text_obj.get("text", ""))
        
        elif block_type == "context":
            elements = block.get("elements", [])
            for elem in elements:
                if isinstance(elem, dict) and elem.get("type") == "mrkdwn":
                    text_parts.append(elem.get("text", ""))
        
        elif block_type == "rich_text":
            # Rich text blocks (from Slack editor)
            elements = block.get("elements", [])
            for elem in elements:
                if isinstance(elem, dict):
                    elem_type = elem.get("type", "")
                    if elem_type == "rich_text_section":
                        inner_elements = elem.get("elements", [])
                        for inner in inner_elements:
                            if isinstance(inner, dict):
                                text_parts.append(inner.get("text", ""))
                    elif elem_type in ("rich_text_list", "rich_text_quote"):
                        inner_elements = elem.get("elements", [])
                        for inner in inner_elements:
                            if isinstance(inner, dict):
                                text_parts.append(inner.get("text", ""))
    
    return "\n".join(filter(None, text_parts))


def extract_text_from_attachments(attachments: list) -> str:
    """Extract text from Slack message attachments."""
    text_parts = []
    
    if not isinstance(attachments, list):
        return ""
    
    for attachment in attachments:
        if not isinstance(attachment, dict):
            continue
        
        # Pretext, text, footer
        if attachment.get("pretext"):
            text_parts.append(attachment["pretext"])
        if attachment.get("text"):
            text_parts.append(attachment["text"])
        if attachment.get("footer"):
            text_parts.append(f"[{attachment['footer']}]")
        
        # Fields
        fields = attachment.get("fields", [])
        for field in fields:
            if isinstance(field, dict):
                title = field.get("title", "")
                value = field.get("value", "")
                if title:
                    text_parts.append(f"**{title}**")
                if value:
                    text_parts.append(str(value))
    
    return "\n".join(filter(None, text_parts))


def parse_slack_user_mention(text: str) -> str:
    """Parse Slack user mention like <@U123456> to user ID.
    
    Returns the user ID if found, otherwise original text.
    """
    # Pattern for user mentions: <@USER_ID> or <@USER_ID|display_name>
    mention_pattern = r"<@([A-Z0-9]+)(?:\|[^>]*)?>"
    match = re.search(mention_pattern, text)
    if match:
        return match.group(1)
    return text


def parse_slack_channel_mention(text: str) -> Optional[str]:
    """Parse Slack channel mention like <#C123456|channel-name>.
    
    Returns the channel ID if found, otherwise None.
    """
    # Pattern for channel mentions: <#CHANNEL_ID|channel-name>
    mention_pattern = r"<#([A-Z0-9]+)(?:\|[^>]*)?>"
    match = re.search(mention_pattern, text)
    if match:
        return match.group(1)
    return None


def get_type_mapping() -> dict:
    """Return Slack type mapping (for handler use)."""
    from .constants import SLACK_TYPE_MAPPING
    return dict(SLACK_TYPE_MAPPING)
