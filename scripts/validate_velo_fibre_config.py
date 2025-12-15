#!/usr/bin/env python3
"""
Velo Fibre Bot - Configuration Validator
Validates all configuration and dependencies before deployment
"""

import os
import sys
import requests
from pathlib import Path
from typing import Dict, List, Tuple

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from dotenv import load_dotenv

# Load environment
env_file = project_root / ".env"
if not env_file.exists():
    env_file = Path("/opt/boss/infrastructure/.env")

load_dotenv(env_file)


class Colors:
    RED = '\033[0;31m'
    GREEN = '\033[0;32m'
    YELLOW = '\033[1;33m'
    NC = '\033[0m'


def print_status(passed: bool, message: str):
    """Print colored status message."""
    if passed:
        print(f"{Colors.GREEN}✓{Colors.NC} {message}")
    else:
        print(f"{Colors.RED}✗{Colors.NC} {message}")


def validate_bot_token() -> Tuple[bool, str]:
    """Validate Telegram bot token."""
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")

    if not bot_token:
        return False, "TELEGRAM_BOT_TOKEN not found in environment"

    # Validate format (should be like: 1234567890:ABCdefGHIjklMNOpqrsTUVwxyz)
    parts = bot_token.split(":")
    if len(parts) != 2 or not parts[0].isdigit() or len(parts[1]) < 30:
        return False, f"Invalid token format: {bot_token[:20]}..."

    # Test with Telegram API
    try:
        response = requests.get(
            f"https://api.telegram.org/bot{bot_token}/getMe",
            timeout=10
        )
        result = response.json()

        if not result.get("ok"):
            return False, f"Telegram API error: {result}"

        username = result["result"]["username"]

        # Verify it's the correct bot
        if username != "velo_fibre_bot":
            return False, f"Wrong bot! Expected @velo_fibre_bot, got @{username}"

        return True, f"Bot token valid: @{username}"

    except Exception as e:
        return False, f"Failed to validate with Telegram API: {e}"


def validate_database_config() -> Tuple[bool, str]:
    """Validate database configuration."""
    required_vars = [
        "POSTGRES_HOST",
        "POSTGRES_PORT",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_DB"
    ]

    missing = [var for var in required_vars if not os.getenv(var)]

    if missing:
        return False, f"Missing database config: {', '.join(missing)}"

    return True, "Database configuration present"


def validate_neon_database() -> Tuple[bool, str]:
    """Validate Neon database connection string."""
    neon_url = os.getenv("NEON_DATABASE_URL")

    if not neon_url:
        return False, "NEON_DATABASE_URL not found (required for DR validation)"

    # Basic validation
    if not neon_url.startswith("postgresql://"):
        return False, "Invalid Neon URL format"

    if "neon.tech" not in neon_url:
        return False, "Not a valid Neon database URL"

    return True, "Neon database URL configured"


def validate_vision_endpoint() -> Tuple[bool, str]:
    """Validate Claude Vision Agent endpoint."""
    vision_url = os.getenv("CLAUDE_VISION_AGENT_URL", "http://claude-vision-agent:5001")

    # Just check if configured - can't test from localhost
    if vision_url:
        return True, f"Vision endpoint configured: {vision_url}"
    else:
        return False, "CLAUDE_VISION_AGENT_URL not configured"


def validate_docker_setup() -> Tuple[bool, str]:
    """Validate Docker image and network exist."""
    import subprocess

    try:
        # Check if Docker is available
        result = subprocess.run(
            ["docker", "version"],
            capture_output=True,
            timeout=5
        )
        if result.returncode != 0:
            return False, "Docker not available or not running"

        # Check if image exists
        result = subprocess.run(
            ["docker", "image", "inspect", "boss-velo-fibre-bot:latest"],
            capture_output=True,
            timeout=5
        )
        if result.returncode != 0:
            return False, "Docker image 'boss-velo-fibre-bot:latest' not found"

        # Check if network exists
        result = subprocess.run(
            ["docker", "network", "inspect", "boss-vps-network"],
            capture_output=True,
            timeout=5
        )
        if result.returncode != 0:
            return False, "Docker network 'boss-vps-network' not found"

        return True, "Docker setup validated"

    except Exception as e:
        return False, f"Docker validation failed: {e}"


def main():
    """Run all validation checks."""
    print("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    print("  Velo Fibre Bot - Configuration Validation")
    print("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    print()

    checks = [
        ("Bot Token", validate_bot_token),
        ("Database Config", validate_database_config),
        ("Neon Database", validate_neon_database),
        ("Vision Endpoint", validate_vision_endpoint),
        ("Docker Setup", validate_docker_setup),
    ]

    results: List[Tuple[str, bool, str]] = []

    for check_name, check_func in checks:
        try:
            passed, message = check_func()
            results.append((check_name, passed, message))
            print_status(passed, f"{check_name}: {message}")
        except Exception as e:
            results.append((check_name, False, str(e)))
            print_status(False, f"{check_name}: ERROR - {e}")

    print()
    print("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")

    # Summary
    passed_count = sum(1 for _, passed, _ in results if passed)
    total_count = len(results)

    if passed_count == total_count:
        print(f"{Colors.GREEN}✓ ALL CHECKS PASSED ({passed_count}/{total_count}){Colors.NC}")
        print("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
        print()
        print("✅ Configuration is valid - ready to deploy!")
        print()
        print("Deploy with:")
        print("  bash scripts/deploy_velo_fibre_bot.sh")
        sys.exit(0)
    else:
        print(f"{Colors.RED}✗ VALIDATION FAILED ({passed_count}/{total_count} passed){Colors.NC}")
        print("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
        print()
        print("❌ Configuration is invalid - fix errors before deploying")
        print()
        print("Failed checks:")
        for name, passed, message in results:
            if not passed:
                print(f"  • {name}: {message}")
        sys.exit(1)


if __name__ == "__main__":
    main()
