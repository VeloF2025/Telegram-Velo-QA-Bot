#!/usr/bin/env python3
"""
Velo Fibre Bot - Standalone DR Photo QA Bot

A dedicated Telegram bot for the 11-step DR (Delivery Report) photo verification
workflow with AI-powered quality assurance.

This is a STANDALONE implementation that does NOT use RemoteGatewayServer or
the full TelegramAdapter. It ONLY has DR QA functionality.

Features:
    - 11-step photo verification workflow
    - AI-powered photo evaluation using Gemma 3 4B Vision via LM Studio
    - 3-strike system with auto-advance
    - Test routing (DRs containing "test" → TEST project)
    - Training data collection for model improvement
    - Session management per user

Commands:
    /start - Welcome message
    /help - Show help
    /dr <number> - Start DR verification
    /dr status - Check current session
    /dr skip - Skip current step
    /dr end - End session
    [Send Photo] - Submit photo for current step

Usage:
    python scripts/start_velo_fibre_bot_standalone.py --port 8091
"""

import os
import sys
import asyncio
import argparse
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from dotenv import load_dotenv
load_dotenv(project_root / ".env", override=False)

from loguru import logger
import httpx
import re
from typing import Dict, Any, Optional


def sanitize_markdown(text: str) -> str:
    """
    Sanitize text for Telegram Markdown parsing.
    Ensures all markdown entities are properly closed.
    """
    # Count occurrences of markdown characters
    # If odd number, escape the last one
    for char in ['*', '_', '`']:
        count = text.count(char)
        if count % 2 != 0:
            # Find and escape the last occurrence
            last_idx = text.rfind(char)
            text = text[:last_idx] + '\\' + text[last_idx:]

    # Escape problematic characters in the middle of words
    # But preserve intentional markdown like *bold* or _italic_
    # This handles cases like cable_run=true where _ might break markdown
    text = re.sub(r'(\w)_(\w)', r'\1\_\2', text)

    return text


class MinimalTelegramAdapter:
    """
    Minimal Telegram adapter for DR QA Bot ONLY.

    Does NOT include BOSS commands (status, pending, approve, reject, query).
    Only handles DR QA workflow.
    """

    def __init__(self, bot_token: str, user_id: str):
        self.bot_token = bot_token
        self.user_id = user_id
        self.api_url = f"https://api.telegram.org/bot{bot_token}"
        self.http_client = httpx.AsyncClient(timeout=30.0)
        self._polling = False

        # DR QA Bot will set these
        self.photo_handler = None
        self.location_handler = None
        self.text_handler = None
        self.callback_handler = None
        self.command_handlers = {}

        # Deduplication: track recently processed message IDs
        self._processed_messages = set()
        self._max_processed_cache = 100  # Keep last 100 message IDs

        # Configuration object (needed by DRQABot)
        self.config = type('Config', (), {
            'bot_token': bot_token,
            'user_id': user_id
        })()

        logger.info("MinimalTelegramAdapter initialized (DR QA only)")

    def _get_reply_keyboard(self) -> Dict[str, Any]:
        """
        Get persistent reply keyboard with quick action buttons.

        Returns:
            Reply keyboard markup
        """
        return {
            "keyboard": [
                [
                    {"text": "🆕 New DR"},
                    {"text": "📊 Status"},
                    {"text": "❓ Help"}
                ],
                [
                    {"text": "📋 Sessions"},
                    {"text": "⬅️ Back"},
                    {"text": "⏭️ Skip"},
                    {"text": "❌ End"}
                ]
            ],
            "resize_keyboard": True,
            "persistent": True
        }

    async def send_message(
        self,
        text: str,
        chat_id: Optional[str] = None,
        parse_mode: str = "Markdown",
        reply_markup: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Send message to user with optional custom keyboard.

        Args:
            text: Message text
            chat_id: Target chat ID
            parse_mode: Markdown or HTML
            reply_markup: Custom keyboard (uses default if None)

        Returns:
            API response
        """
        chat_id = chat_id or self.user_id

        # Sanitize text for markdown parsing
        sanitized_text = sanitize_markdown(text)

        payload = {
            "chat_id": chat_id,
            "text": sanitized_text,
            "parse_mode": parse_mode
        }

        # Add default reply keyboard if no custom markup provided
        if reply_markup is None:
            payload["reply_markup"] = self._get_reply_keyboard()
        elif reply_markup:
            payload["reply_markup"] = reply_markup

        try:
            response = await self.http_client.post(
                f"{self.api_url}/sendMessage",
                json=payload
            )
            result = response.json()

            if not result.get("ok"):
                # If markdown parsing failed, retry without parse_mode
                if "can't parse entities" in str(result.get("description", "")):
                    logger.warning(f"Markdown parsing failed, retrying without parse_mode")
                    payload["text"] = text  # Use original text
                    del payload["parse_mode"]
                    response = await self.http_client.post(
                        f"{self.api_url}/sendMessage",
                        json=payload
                    )
                    result = response.json()
                    if result.get("ok"):
                        return result

                logger.error(f"Telegram API error: {result}")

            return result

        except Exception as e:
            logger.error(f"Send message error: {e}")
            return {"ok": False, "error": str(e)}

    async def handle_update(self, update: Dict[str, Any]):
        """Handle incoming Telegram update."""
        try:
            update_id = update.get('update_id')
            logger.debug(f"📥 Received update: {update_id}")

            # Deduplicate: skip if we've already processed this update
            if update_id in self._processed_messages:
                logger.debug(f"⏭️ Skipping duplicate update: {update_id}")
                return

            # Mark as processed
            self._processed_messages.add(update_id)

            # Keep cache size bounded
            if len(self._processed_messages) > self._max_processed_cache:
                # Remove oldest entries (convert to sorted list, remove first 20)
                sorted_ids = sorted(self._processed_messages)
                for old_id in sorted_ids[:20]:
                    self._processed_messages.discard(old_id)

            # Handle messages
            if "message" in update and update["message"]:
                msg = update["message"]
                from_user = msg.get("from", {})
                text = msg.get("text", "")
                has_photo = "photo" in msg
                has_location = "location" in msg

                # Debug: Log all message keys to trace location handling
                logger.info(f"📋 Message keys: {list(msg.keys())}")

                logger.info(
                    f"💬 Message from {from_user.get('first_name')} ({from_user.get('id')}): "
                    f"{'[PHOTO]' if has_photo else '[LOCATION]' if has_location else text[:50]}"
                )

                await self._handle_message(msg)
                return

            # Handle callback queries (inline keyboard button presses)
            if "callback_query" in update and update["callback_query"]:
                await self._handle_callback_query(update["callback_query"])
                return

        except Exception as e:
            logger.error(f"Update handling error: {e}")
            # Try to extract chat_id for error response
            error_chat_id = None
            if "message" in update:
                error_chat_id = str(update["message"].get("chat", {}).get("id", ""))
            elif "callback_query" in update:
                error_chat_id = str(update["callback_query"].get("message", {}).get("chat", {}).get("id", ""))
            await self.send_message(f"❌ Error processing request: {str(e)}", chat_id=error_chat_id)

    async def _handle_message(self, message: Dict[str, Any]):
        """Handle incoming message (text, photo, or location)."""
        # Extract chat_id FIRST - used for ALL responses
        chat_id = str(message.get("chat", {}).get("id", ""))

        # Handle location messages
        if "location" in message and message["location"]:
            await self._handle_location_message(message)
            return

        # Handle photo messages
        if "photo" in message and message["photo"]:
            await self._handle_photo_message(message)
            return

        text = message.get("text", "")

        if not text:
            return

        # CRITICAL FIX: Check if this is a command BEFORE calling text_handler
        # Commands start with "/" or are in the valid command list
        is_command = text.startswith("/") or text.lower() in ["start", "help", "dr"]

        # Also check if it's a DR number pattern (e.g., "dr123456" or "drtest001")
        if not is_command and text.lower().startswith("dr") and len(text) > 2:
            is_command = True

        # Only call text_handler for NON-COMMAND messages
        if not is_command and self.text_handler:
            try:
                result = await self.text_handler(text, chat_id)
                if result:  # text_handler handled it
                    await self.send_message(result, chat_id=chat_id)
                    return
            except Exception as e:
                logger.error(f"Text handler error: {e}")

        # Map button presses to commands
        button_map = {
            "📊 Status": "dr status",
            "❓ Help": "help",
            "📋 Sessions": "dr list",
            "⬅️ Back": "dr back",
            "⏭️ Skip": "dr skip",
            "❌ End": "dr end"
        }

        # Check if this is a button press
        if text in button_map:
            text = button_map[text]
        elif text == "🆕 New DR":
            # Prompt for DR number and project
            await self.send_message(
                "🆕 *Start New DR Verification*\n\n"
                "Please enter DR number with project:\n\n"
                "*Format:* `dr <number> <project>`\n\n"
                "*Examples:*\n"
                "• `dr 123456 lawley`\n"
                "• `dr 789012 mohadin`\n"
                "• `dr 555000 mamelodi`\n"
                "• `dr test001` (test mode)\n\n"
                "📋 *Available Projects:*\n"
                "• 🏗️ Lawley\n"
                "• 🏗️ Mohadin\n"
                "• 🏗️ Mamelodi\n"
                "• 🧪 Test",
                chat_id=chat_id
            )
            return

        # Parse command (accept with or without slash)
        # Strip leading slash if present
        command_text = text[1:] if text.startswith("/") else text
        parts = command_text.split(maxsplit=1)
        command = parts[0].lower()
        args = parts[1] if len(parts) > 1 else ""

        # Special handling for DR commands without space (e.g., "dr1733668" or "DR1733668")
        if command.startswith("dr") and len(command) > 2 and command[2:].isdigit():
            # Extract DR number from combined command
            args = command[2:]  # Everything after "dr"
            command = "dr"
        elif command.startswith("dr") and len(command) > 2:
            # Handle cases like "drtest001"
            args = command[2:]
            command = "dr"

        # List of valid commands
        valid_commands = ["start", "help", "dr"]

        # Only process if it's a known command
        if command in valid_commands or command in self.command_handlers:
            # Handle built-in commands
            if command == "start":
                await self._handle_start(message, chat_id)
            elif command == "help":
                await self._handle_help(message, chat_id)
            else:
                # Check DR QA command handlers
                handler = self.command_handlers.get(command)
                if handler:
                    await handler(args, message)
                else:
                    await self.send_message(
                        f"❓ Unknown command: `{command}`\n\n"
                        f"Use `help` or `/help` for available commands.",
                        chat_id=chat_id
                    )
        # Ignore messages that aren't commands (regular chat)

    async def _handle_photo_message(self, message: Dict[str, Any]):
        """Handle incoming photo message for DR QA verification."""
        # Extract chat_id FIRST - used for ALL responses
        chat_id = str(message.get("chat", {}).get("id", ""))

        # Get the largest photo (best quality)
        photos = message.get("photo", [])
        if not photos:
            return

        # Telegram sends multiple sizes, get the largest one
        photo = max(photos, key=lambda p: p.get("file_size", 0))
        file_id = photo.get("file_id")

        if not file_id:
            await self.send_message("❌ Could not process photo. Please try again.", chat_id=chat_id)
            return

        caption = message.get("caption", "")

        # Check if photo handler is registered
        if self.photo_handler:
            try:
                result = await self.photo_handler(file_id, chat_id, caption)
                await self.send_message(result, chat_id=chat_id)
            except Exception as e:
                logger.error(f"Photo handler error: {e}")
                await self.send_message(f"❌ Error processing photo: {str(e)}", chat_id=chat_id)
        else:
            await self.send_message(
                "📷 Photo received but no active DR session.\n\n"
                "Start with: `/dr <number>`\n"
                "Example: `/dr 123456`",
                chat_id=chat_id
            )

    async def _handle_location_message(self, message: Dict[str, Any]):
        """Handle incoming location message for DR site verification."""
        # Extract chat_id FIRST - used for ALL responses
        chat_id = str(message.get("chat", {}).get("id", ""))

        location = message.get("location", {})
        latitude = location.get("latitude")
        longitude = location.get("longitude")

        if not latitude or not longitude:
            await self.send_message("❌ Could not process location. Please try again.", chat_id=chat_id)
            return

        # Check if location handler is registered
        if self.location_handler:
            try:
                result = await self.location_handler(latitude, longitude, chat_id)

                # Handle dictionary response (new format with inline keyboard)
                if isinstance(result, dict):
                    text = result.get("text", "")
                    inline_keyboard = result.get("inline_keyboard")
                    await self.send_message(text, chat_id=chat_id, reply_markup=inline_keyboard)
                else:
                    # Fallback for old string format
                    await self.send_message(result, chat_id=chat_id)

            except Exception as e:
                logger.error(f"Location handler error: {e}")
                await self.send_message(f"❌ Error processing location: {str(e)}", chat_id=chat_id)
        else:
            await self.send_message(
                "📍 Location received but no active DR session.\n\n"
                "Start with: `/dr <number>`\n"
                "Example: `/dr 123456`",
                chat_id=chat_id
            )

    async def _handle_callback_query(self, callback_query: Dict[str, Any]):
        """Handle inline keyboard button presses."""
        callback_id = callback_query.get("id")
        callback_data = callback_query.get("data", "")
        from_user = callback_query.get("from", {})
        message = callback_query.get("message", {})
        chat_id = str(message.get("chat", {}).get("id", ""))
        message_id = message.get("message_id")

        logger.info(f"🔘 Button press from {from_user.get('first_name')} ({from_user.get('id')}): {callback_data}")

        # Answer callback query (removes loading state from button)
        await self.answer_callback_query(callback_id)

        # Check if callback handler is registered
        if self.callback_handler:
            try:
                result = await self.callback_handler(callback_data, chat_id, message_id)

                # Handle dictionary response
                if isinstance(result, dict):
                    text = result.get("text", "")
                    edit_message = result.get("edit_message", False)
                    inline_keyboard = result.get("inline_keyboard")

                    if edit_message and message_id:
                        # Edit the original message
                        await self.edit_message(text, chat_id, message_id, reply_markup=inline_keyboard)
                    else:
                        # Send new message
                        await self.send_message(text, chat_id=chat_id, reply_markup=inline_keyboard)
                else:
                    # Fallback for string response
                    await self.send_message(result, chat_id=chat_id)

            except Exception as e:
                logger.error(f"Callback handler error: {e}")
                await self.send_message(f"❌ Error processing button press: {str(e)}", chat_id=chat_id)
        else:
            await self.send_message("❌ Button functionality not available.", chat_id=chat_id)

    async def answer_callback_query(self, callback_query_id: str, text: str = None):
        """Answer a callback query to remove loading state from button."""
        payload = {"callback_query_id": callback_query_id}

        if text:
            payload["text"] = text

        try:
            response = await self.http_client.post(
                f"{self.api_url}/answerCallbackQuery",
                json=payload
            )
            result = response.json()

            if not result.get("ok"):
                logger.warning(f"answerCallbackQuery failed: {result}")

        except Exception as e:
            logger.error(f"Answer callback query error: {e}")

    async def edit_message(
        self,
        text: str,
        chat_id: str = None,
        message_id: int = None,
        parse_mode: str = "Markdown",
        reply_markup: Optional[Dict[str, Any]] = None
    ):
        """Edit an existing message."""
        chat_id = chat_id or self.user_id

        payload = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": parse_mode
        }

        if reply_markup:
            payload["reply_markup"] = reply_markup

        try:
            response = await self.http_client.post(
                f"{self.api_url}/editMessageText",
                json=payload
            )
            result = response.json()

            if not result.get("ok"):
                logger.error(f"Telegram API error: {result}")
                # If edit fails, send as new message instead
                await self.send_message(text, reply_markup=reply_markup)

            return result

        except Exception as e:
            logger.error(f"Edit message error: {e}")
            # Fallback: send as new message
            await self.send_message(text, reply_markup=reply_markup)

    async def _handle_start(self, message: Dict, chat_id: str = None):
        """Handle /start or start command - DR QA Bot welcome."""
        # Extract chat_id if not provided
        if not chat_id:
            chat_id = str(message.get("chat", {}).get("id", ""))

        welcome = """
🚀 *VELO FIBRE BOT*
━━━━━━━━━━━━━━━━━━━━━━━━━

Welcome! I verify DR photos for fiber installations using AI-powered quality checks.

🎯 *QUICK START*
━━━━━━━━━━━━━━━━
Type: `/dr <number> <project>`
Example: `/dr 1234567 lawley`

📋 *PROJECTS*
━━━━━━━━━━━━━━━━
🏗️ *Lawley* • 🏗️ *Mohadin* • 🏗️ *Mamelodi*
🧪 *Test Mode* - Use `drtest001` for training

📸 *11-STEP PROCESS*
━━━━━━━━━━━━━━━━━━━━━━━
🏠 House → 🔌 Cable → 📍 Entry → 🚪 Inside
🧱 Wall → 📦 ONT → ⚡ Power → 🔖 Serial
🔋 UPS → 🛠️ Final → 💚 Lights + DR Sticker

⚠️ *KEY RULES*
━━━━━━━━━━━━━━━━
• 3 attempts per step
• Auto-advance after 3 failures
• Critical steps need readable text
• Step 11: DR sticker must match

🔘 *USE BUTTONS BELOW*
━━━━━━━━━━━━━━━━━━━━━━━
🆕 New DR • 📊 Status • ❓ Help
📋 Sessions • ⬅️ Back • ⏭️ Skip • ❌ End

Ready? Tap *🆕 New DR* or type `/dr <number>`!
"""
        await self.send_message(welcome, chat_id=chat_id)

    async def _handle_help(self, message: Dict, chat_id: str = None):
        """Handle /help command."""
        # Extract chat_id if not provided
        if not chat_id:
            chat_id = str(message.get("chat", {}).get("id", ""))

        help_text = """
📖 *VELO FIBRE BOT - HELP GUIDE*
━━━━━━━━━━━━━━━━━━━━━━━━━

🎯 *QUICK START*
━━━━━━━━━━━━━━━━
1️⃣ Start a DR: `/dr 1234567 lawley`
2️⃣ Send photos for each step
3️⃣ AI verifies quality automatically
4️⃣ Complete all 11 steps

📋 *COMMANDS*
━━━━━━━━━━━━━━━━

*Starting a DR:*
• `/dr <number>` - Start verification
• `/dr 1234567 lawley` - Lawley project
• `/dr 1234567 mohadin` - Mohadin project
• `/dr 1234567 mamelodi` - Mamelodi project

*During Verification:*
• 📷 *Send Photo* - Submit for current step
• 📊 `/dr status` - View progress
• ⬅️ `/dr back` - Go back to previous step
• ⏭️ `/dr skip` - Skip step (⚠️ counts as failure)
• ❌ `/dr end` - End session early

📸 *11-STEP VERIFICATION*
━━━━━━━━━━━━━━━━━━━━━━━

*Pre-Installation:*
 1️⃣ 🏠 House Photo
 2️⃣ 🔌 Cable from Pole _(multi-photo)_
 3️⃣ 📍 Cable Entry Outside
 4️⃣ 🚪 Cable Entry Inside _(multi-photo)_
 5️⃣ 🧱 Wall for Installation _(multi-photo)_

*Installation:*
 6️⃣ 📦 ONT Back After Install
 7️⃣ ⚡ Power Meter Reading *CRITICAL*
      └ Must show -24 dBm or better

*Serial Numbers:*
 8️⃣ 🔖 ONT Barcode/Serial *CRITICAL*
      └ Text must be readable
 9️⃣ 🔋 UPS Serial Number *CRITICAL*
      └ Text must be readable

*Final Checks:*
 🔟 🛠️ Final Installation (all equipment)
 1️⃣1️⃣ 💚 Green Lights + DR Sticker *CRITICAL*
      └ 4+ lights visible
      └ DR sticker on ONT with matching number

⚠️ *3-STRIKE SYSTEM*
━━━━━━━━━━━━━━━━━━━━━━━
• 3 attempts per step
• After 3 failures → auto-advances
• Auto-advanced = flagged for QA review

🏆 *SCORING*
━━━━━━━━━━━━━━━━
• 11/11 = 🏆 PERFECT SCORE
• 9-10/11 = ✅ Great work
• <9/11 = ⚠️ Needs improvement

💡 *PRO TIPS*
━━━━━━━━━━━━━━━━
• Enable GPS for location accuracy
• Take clear, well-lit photos
• Focus on the required element
• Read instructions for each step
• Multi-photo steps: submit multiple angles

❓ Questions? Contact your supervisor.
"""
        await self.send_message(help_text, chat_id=chat_id)

    async def start_polling(self, poll_interval: float = 1.0):
        """
        Start long-polling mode to receive updates from Telegram.

        Args:
            poll_interval: Seconds between polls (default 1.0)
        """
        logger.info("Starting Telegram polling mode...")

        # Delete any existing webhook first
        try:
            await self.http_client.post(f"{self.api_url}/deleteWebhook")
            logger.info("Cleared existing webhook")
        except Exception as e:
            logger.warning(f"Could not clear webhook: {e}")

        offset = 0
        self._polling = True

        conflict_wait = 1  # Start with 1 second wait on conflict

        while self._polling:
            try:
                # Long polling with 30 second timeout
                logger.debug(f"🔄 Polling Telegram API (offset={offset})...")

                response = await self.http_client.get(
                    f"{self.api_url}/getUpdates",
                    params={
                        "offset": offset,
                        "timeout": 30,
                        "allowed_updates": ["message", "callback_query"]
                    },
                    timeout=35.0  # Slightly longer than Telegram timeout
                )

                logger.debug(f"📡 Response: status={response.status_code}")
                result = response.json()

                # Handle 409 Conflict (another bot instance polling)
                if response.status_code == 409:
                    logger.warning(f"409 Conflict - another instance polling. Waiting {conflict_wait}s...")
                    await asyncio.sleep(conflict_wait)
                    # Exponential backoff up to 60 seconds
                    conflict_wait = min(conflict_wait * 2, 60)
                    continue

                # Reset conflict wait on successful response
                conflict_wait = 1

                if result.get("ok") and result.get("result"):
                    updates = result["result"]
                    logger.info(f"✅ Received {len(updates)} updates from Telegram")

                    for update in updates:
                        # Update offset to acknowledge this update
                        offset = update["update_id"] + 1
                        logger.debug(f"Processing update {update['update_id']}")

                        # Process update
                        try:
                            await self.handle_update(update)
                        except Exception as e:
                            logger.error(f"Error handling update: {e}")
                elif result.get("ok"):
                    # Empty result is normal, continue polling
                    logger.debug("⏳ No new updates (normal)")
                else:
                    # Non-OK response
                    logger.warning(f"Telegram API error: {result}")
                    await asyncio.sleep(poll_interval)

            except httpx.TimeoutException:
                # Normal timeout, continue polling
                logger.debug("⏱️ Polling timeout (normal, continuing)")
            except Exception as e:
                logger.error(f"❌ Polling error: {e}")
                await asyncio.sleep(poll_interval)

        logger.info("Polling stopped")

    def stop_polling(self):
        """Stop the polling loop."""
        self._polling = False
        logger.info("Polling stop requested")

    async def close(self):
        """Close HTTP client."""
        self._polling = False
        await self.http_client.aclose()


async def run_server(host: str, port: int, bot_token: str, user_id: str, vision_endpoint: str):
    """
    Run the standalone DR QA bot server.

    Args:
        host: Host to bind to (unused for polling mode)
        port: Port to listen on (unused for polling mode)
        bot_token: Telegram bot token
        user_id: Authorized Telegram user ID
        vision_endpoint: LM Studio vision API endpoint
    """
    from services.remote_gateway.dr_qa_bot import register_dr_qa_commands

    # Create minimal adapter
    adapter = MinimalTelegramAdapter(bot_token, user_id)

    # Register DR QA bot commands
    dr_qa_bot = register_dr_qa_commands(adapter, vision_endpoint)
    logger.info("✅ DR QA Bot registered")

    # Initialize database connection pool for serial number storage
    await dr_qa_bot.init_db_pool()

    logger.info(f"\n🚀 Velo Fibre Bot started!")
    logger.info(f"Bot: @velo_fibre_bot")
    logger.info(f"Bot Token: {bot_token[:10]}...{bot_token[-5:]}")
    logger.info(f"Authorized User ID: {user_id}")
    logger.info(f"Vision Endpoint: {vision_endpoint}")
    logger.info(f"Mode: Polling\n")

    logger.info("📋 Available Commands:")
    logger.info("  /start             - Welcome message")
    logger.info("  /help              - Show help")
    logger.info("  /dr <number>       - Start DR verification")
    logger.info("  /dr status         - Check current session")
    logger.info("  /dr skip           - Skip current step (counts as failure)")
    logger.info("  /dr end            - End current session")
    logger.info("  [Send Photo]       - Submit photo for current step")

    logger.info("\n🔄 Test Routing:")
    logger.info("  /dr drtest001      → Routes to TEST project (🧪 TEST MODE)")
    logger.info("  /dr DR123456       → Routes to VELOCITY project")

    logger.info("\n🎯 11-Step Verification Process:")
    steps = [
        "1. House Photo",
        "2. Cable from Pole",
        "3. Cable Entry Outside",
        "4. Cable Entry Inside",
        "5. Wall for Installation",
        "6. ONT Back After Install",
        "7. Power Meter Reading (CRITICAL: -24 dBm or better)",
        "8. ONT Barcode/Serial (CRITICAL: text extraction)",
        "9. UPS Serial Number (CRITICAL: text extraction)",
        "10. Final Installation",
        "11. Green Lights (CRITICAL: 4+ lights on)"
    ]
    for step in steps:
        logger.info(f"  {step}")

    logger.info("\n✅ Bot ready! Polling for messages...\n")

    # Start polling
    try:
        await adapter.start_polling()
    except KeyboardInterrupt:
        logger.info("\n⚠️ Shutdown requested")
    finally:
        adapter.stop_polling()
        await adapter.close()
        await dr_qa_bot.close_db_pool()
        logger.info("✅ Bot stopped")


def main():
    parser = argparse.ArgumentParser(
        description="Start Velo Fibre Bot - Standalone DR Photo QA Bot"
    )
    parser.add_argument("--host", default="0.0.0.0", help="Host to bind to (unused in polling mode)")
    parser.add_argument("--port", type=int, default=8091, help="Port to listen on (unused in polling mode)")
    parser.add_argument("--no-check", action="store_true", help="Skip requirement checks")

    args = parser.parse_args()

    # Banner
    logger.info("""
╔═══════════════════════════════════════════════════════════╗
║         Velo Fibre Bot - DR Photo QA System               ║
║         11-Step AI-Powered Verification                   ║
║         Standalone Implementation                         ║
╚═══════════════════════════════════════════════════════════╝
    """)

    # Get configuration
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "8506942640:AAEHqwM1A0NUruhY4koNjFxbsbNe_I1aSYo")
    user_id = os.getenv("TELEGRAM_USER_ID", "331729090")
    vision_endpoint = os.getenv("VISION_ENDPOINT", "http://localhost:1234")

    # Check requirements
    if not args.no_check:
        if not bot_token or not user_id:
            logger.error("Missing required environment variables:")
            logger.error("  - TELEGRAM_BOT_TOKEN")
            logger.error("  - TELEGRAM_USER_ID")
            logger.info("\nAdd these to your .env file or set them in your environment.")
            sys.exit(1)

    # Run server
    try:
        asyncio.run(run_server(args.host, args.port, bot_token, user_id, vision_endpoint))
    except Exception as e:
        logger.error(f"Startup error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
