#!/usr/bin/env python3
"""
Velo Fibre Bot - Health Check Script

Verifies the bot is running properly:
1. Main process is alive
2. Telegram API is reachable
3. Database connection (optional)
4. Vision agent reachable (optional)

Exit codes:
    0 = Healthy
    1 = Unhealthy
"""

import os
import sys
import subprocess
import urllib.request
import urllib.error
import json
import socket


def check_main_process():
    """Check if the main bot process is running."""
    try:
        # Look for the main bot script process
        result = subprocess.run(
            ["pgrep", "-f", "start_velo_fibre_bot_standalone.py"],
            capture_output=True,
            timeout=5
        )
        if result.returncode == 0:
            return True, "Main process running"
        return False, "Main process not found"
    except Exception as e:
        return False, f"Process check failed: {e}"


def check_telegram_api():
    """Check if Telegram API is reachable."""
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")

    if not bot_token:
        return True, "Bot token not set (skipping)"

    try:
        url = f"https://api.telegram.org/bot{bot_token}/getMe"
        request = urllib.request.Request(url, method="GET")

        with urllib.request.urlopen(request, timeout=10) as response:
            data = json.loads(response.read().decode())

            if data.get("ok"):
                username = data.get("result", {}).get("username", "unknown")
                return True, f"Telegram API OK (@{username})"
            return False, "Telegram API returned error"

    except urllib.error.URLError as e:
        return False, f"Telegram API unreachable: {e.reason}"
    except socket.timeout:
        return False, "Telegram API timeout"
    except Exception as e:
        return False, f"Telegram API check failed: {e}"


def check_database():
    """Check if PostgreSQL is reachable (optional)."""
    pg_host = os.getenv("POSTGRES_HOST")
    pg_port = os.getenv("POSTGRES_PORT", "5432")

    if not pg_host:
        return True, "Database not configured (skipping)"

    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(5)
        result = sock.connect_ex((pg_host, int(pg_port)))
        sock.close()

        if result == 0:
            return True, f"Database reachable ({pg_host}:{pg_port})"
        return False, f"Database unreachable ({pg_host}:{pg_port})"

    except Exception as e:
        return False, f"Database check failed: {e}"


def check_vision_agent():
    """Check if Claude Vision Agent is reachable (optional)."""
    vision_url = os.getenv("CLAUDE_VISION_AGENT_URL")

    if not vision_url:
        return True, "Vision agent not configured (skipping)"

    try:
        # Try to reach the health endpoint
        health_url = f"{vision_url}/health"
        request = urllib.request.Request(health_url, method="GET")

        with urllib.request.urlopen(request, timeout=10) as response:
            if response.status == 200:
                return True, f"Vision agent reachable ({vision_url})"
            return False, f"Vision agent unhealthy (status {response.status})"

    except urllib.error.URLError:
        # Vision agent might not be critical for bot operation
        return True, f"Vision agent offline (non-critical)"
    except Exception as e:
        return True, f"Vision agent check skipped: {e}"


def main():
    """Run all health checks."""
    checks = [
        ("Process", check_main_process),
        ("Telegram", check_telegram_api),
        ("Database", check_database),
        ("Vision", check_vision_agent),
    ]

    all_passed = True
    critical_failed = False

    for name, check_func in checks:
        try:
            passed, message = check_func()
            status = "OK" if passed else "FAIL"

            if not passed:
                all_passed = False
                # Process and Telegram are critical
                if name in ["Process", "Telegram"]:
                    critical_failed = True

        except Exception as e:
            status = "ERROR"
            message = str(e)
            all_passed = False
            if name in ["Process", "Telegram"]:
                critical_failed = True

    # Exit with appropriate code
    # Critical failures = unhealthy
    # Non-critical failures = still healthy
    if critical_failed:
        sys.exit(1)

    sys.exit(0)


if __name__ == "__main__":
    main()
