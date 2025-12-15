#!/usr/bin/env python3
"""
Start Velo Fibre Bot (@velo_fibre_bot)

Telegram bot for DR (Delivery Report) photo verification with AI-powered QA.

12-Step Verification Process:
    1. House Photo
    2. Cable from Pole
    3. Cable Entry Outside
    4. Cable Entry Inside
    5. Wall for Installation
    6. ONT Back After Install
    7. Power Meter Reading (CRITICAL - must be -24 dBm or better)
    8. ONT Barcode/Serial (CRITICAL - text extraction)
    9. UPS Serial Number (CRITICAL - text extraction)
    10. Final Installation
    11. Green Lights (CRITICAL - must have 4+ lights on)
    12. Customer Signature

Features:
    - AI-powered photo verification using Gemma 3 4B Vision via LM Studio
    - 3-strike system with auto-advance
    - Training data collection for model improvement
    - Session management per user
    - Test routing for DRs containing "test"

Usage:
    python scripts/start_velo_fibre_bot.py [--port 8090] [--host 0.0.0.0]

Environment Variables Required:
    TELEGRAM_BOT_TOKEN: Bot token (default: 8506942640:AAH9HNcK5ZydiFDy6VWyB5c1TcxspLyY4lg)
    TELEGRAM_USER_ID: Authorized user ID
    VISION_ENDPOINT: LM Studio endpoint (default: http://localhost:1234)

Optional:
    REDIS_URL: Redis connection URL (default: redis://localhost:6380)
    DATABASE_URL: PostgreSQL connection URL
"""

import os
import sys
import argparse
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from dotenv import load_dotenv
load_dotenv(project_root / ".env", override=False)

from loguru import logger


def check_requirements():
    """Check that required environment variables are set."""
    # Default bot token for @velo_fibre_bot
    default_token = "8506942640:AAH9HNcK5ZydiFDy6VWyB5c1TcxspLyY4lg"

    # Set default if not provided
    if not os.getenv("TELEGRAM_BOT_TOKEN"):
        os.environ["TELEGRAM_BOT_TOKEN"] = default_token
        logger.info("Using default bot token for @velo_fibre_bot")

    required = [
        ("TELEGRAM_BOT_TOKEN", "Get from @BotFather on Telegram"),
        ("TELEGRAM_USER_ID", "Your Telegram user ID (use @userinfobot)")
    ]

    missing = []
    for var, hint in required:
        if not os.getenv(var):
            missing.append(f"  - {var}: {hint}")

    if missing:
        logger.error("Missing required environment variables:")
        for m in missing:
            logger.error(m)
        logger.info("\nAdd these to your .env file or set them in your environment.")
        return False

    return True


def main():
    parser = argparse.ArgumentParser(description="Start Velo Fibre Bot (@velo_fibre_bot)")
    parser.add_argument("--host", default="0.0.0.0", help="Host to bind to")
    parser.add_argument("--port", type=int, default=8090, help="Port to listen on")
    parser.add_argument("--no-check", action="store_true", help="Skip requirement checks")
    parser.add_argument("--polling", action="store_true", help="Use polling instead of webhook")

    args = parser.parse_args()

    # Banner
    logger.info("""
╔═══════════════════════════════════════════════════════════╗
║         Velo Fibre Bot - DR Photo QA System               ║
║         12-Step AI-Powered Verification                   ║
╚═══════════════════════════════════════════════════════════╝
    """)

    # Check requirements
    if not args.no_check and not check_requirements():
        sys.exit(1)

    # Get configuration
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    user_id = os.getenv("TELEGRAM_USER_ID")
    vision_endpoint = os.getenv("VISION_ENDPOINT", "http://localhost:1234")

    logger.info(f"Bot: @velo_fibre_bot")
    logger.info(f"Bot Token: {bot_token[:10]}...{bot_token[-5:]}")
    logger.info(f"Authorized User ID: {user_id}")
    logger.info(f"Vision Endpoint: {vision_endpoint}")
    logger.info(f"Mode: {'Polling' if args.polling else 'Webhook'}")

    # Import and start server
    try:
        from services.remote_gateway.gateway_server import RemoteGatewayServer, GatewayConfig
        from services.remote_gateway.telegram_adapter import TelegramAdapter, TelegramConfig
        from services.remote_gateway.dr_qa_bot import register_dr_qa_commands

        # Create configuration
        config = GatewayConfig(
            telegram_bot_token=bot_token,
            telegram_user_id=user_id,
            webhook_secret="",  # No webhook secret for polling mode
            host=args.host,
            port=args.port
        )

        # Initialize server
        server = RemoteGatewayServer(config)

        # Initialize Telegram adapter
        telegram_config = TelegramConfig(
            bot_token=bot_token,
            user_id=user_id
        )
        adapter = TelegramAdapter(telegram_config, server)
        server.set_telegram_adapter(adapter)

        # Register DR QA Bot
        dr_qa_bot = register_dr_qa_commands(adapter, vision_endpoint)
        logger.info(f"✅ DR QA Bot registered")

        logger.info(f"\n🚀 Starting server on {args.host}:{args.port}")
        logger.info("\n📋 Available Commands:")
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

        logger.info("\n🌐 API Endpoints:")
        logger.info(f"  GET  /health       - Health check")
        logger.info(f"  GET  /api/status   - System status")
        logger.info(f"  POST /webhook      - Telegram webhook")

        logger.info("\n🎯 12-Step Verification Process:")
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
            "11. Green Lights (CRITICAL: 4+ lights on)",
            "12. Customer Signature"
        ]
        for step in steps:
            logger.info(f"  {step}")

        logger.info("\n✅ Bot ready!\n")

        # Run server
        server.run()

    except ImportError as e:
        logger.error(f"Import error: {e}")
        logger.info("Install requirements: pip install -r infrastructure/requirements-velo-fibre-bot.txt")
        sys.exit(1)

    except Exception as e:
        logger.error(f"Startup error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
