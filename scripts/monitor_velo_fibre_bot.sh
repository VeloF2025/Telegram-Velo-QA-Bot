#!/bin/bash
# Velo Fibre Bot - Health Monitoring Script
# Continuously monitors bot health and auto-restarts if needed

set -e

CONTAINER_NAME="velo-fibre-bot"
CHECK_INTERVAL=60  # Check every 60 seconds
LOG_FILE="/var/log/velo-fibre-bot-monitor.log"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}

log "🚀 Starting Velo Fibre Bot Monitor"

while true; do
    # Check if container is running
    if ! docker ps --format '{{.Names}}' | grep -q "^${CONTAINER_NAME}$"; then
        log "❌ CRITICAL: Container not running - attempting restart"

        # Try to restart
        if docker start "$CONTAINER_NAME" &>/dev/null; then
            log "✅ Container restarted successfully"
        else
            log "❌ CRITICAL: Could not restart container - manual intervention required"
            # Send alert (implement notification system here)
        fi

        sleep 30
        continue
    fi

    # Check for errors in recent logs
    RECENT_LOGS=$(docker logs --tail 50 "$CONTAINER_NAME" 2>&1)

    # Count errors in last minute
    ERROR_COUNT=$(echo "$RECENT_LOGS" | grep -c "ERROR\|CRITICAL\|Exception" || echo "0")

    if [ "$ERROR_COUNT" -gt 10 ]; then
        log "⚠️ WARNING: High error rate detected ($ERROR_COUNT errors) - may need restart"
    fi

    # Check if bot is polling
    if ! echo "$RECENT_LOGS" | grep -q "Polling Telegram API"; then
        log "⚠️ WARNING: Bot not polling - may be stuck"
    fi

    # Check memory usage
    MEM_USAGE=$(docker stats --no-stream --format "{{.MemPerc}}" "$CONTAINER_NAME" | sed 's/%//')
    if [ "${MEM_USAGE%.*}" -gt 80 ]; then
        log "⚠️ WARNING: High memory usage: ${MEM_USAGE}%"
    fi

    sleep "$CHECK_INTERVAL"
done
