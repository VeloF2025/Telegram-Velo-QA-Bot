#!/bin/bash
# Velo Fibre Bot - Production Deployment Script
# Validates configuration, deploys container, and verifies operation

set -e  # Exit on any error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Configuration
CONTAINER_NAME="velo-fibre-bot"
IMAGE_NAME="boss-velo-fibre-bot:latest"
NETWORK="boss-vps-network"
ENV_FILE="/opt/boss/infrastructure/.env"
HEALTH_CHECK_ATTEMPTS=10
HEALTH_CHECK_DELAY=3

echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  Velo Fibre Bot - Production Deployment"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""

# ============================================================================
# STEP 1: PRE-DEPLOYMENT VALIDATION
# ============================================================================
echo -e "${YELLOW}[1/7] Pre-Deployment Validation${NC}"

# Check if .env file exists
if [ ! -f "$ENV_FILE" ]; then
    echo -e "${RED}✗ FAIL: .env file not found at $ENV_FILE${NC}"
    exit 1
fi
echo -e "${GREEN}✓${NC} .env file exists"

# Extract and validate bot token
BOT_TOKEN=$(grep TELEGRAM_BOT_TOKEN "$ENV_FILE" | cut -d'=' -f2 | tr -d '"' | tr -d "'")
if [ -z "$BOT_TOKEN" ]; then
    echo -e "${RED}✗ FAIL: TELEGRAM_BOT_TOKEN not found in .env${NC}"
    exit 1
fi
echo -e "${GREEN}✓${NC} Bot token found: ${BOT_TOKEN:0:10}...${BOT_TOKEN: -5}"

# Validate bot token with Telegram API
echo "  Validating bot token with Telegram..."
BOT_INFO=$(curl -s "https://api.telegram.org/bot${BOT_TOKEN}/getMe")
BOT_OK=$(echo "$BOT_INFO" | grep -o '"ok":true' || echo "")

if [ -z "$BOT_OK" ]; then
    echo -e "${RED}✗ FAIL: Invalid bot token - Telegram API returned error${NC}"
    echo "  Response: $BOT_INFO"
    exit 1
fi

BOT_USERNAME=$(echo "$BOT_INFO" | grep -o '"username":"[^"]*"' | cut -d'"' -f4)
echo -e "${GREEN}✓${NC} Bot token valid: @$BOT_USERNAME"

# Verify it's the correct bot
if [ "$BOT_USERNAME" != "velo_fibre_bot" ]; then
    echo -e "${RED}✗ FAIL: Wrong bot! Expected @velo_fibre_bot, got @$BOT_USERNAME${NC}"
    exit 1
fi
echo -e "${GREEN}✓${NC} Correct bot verified"

# Check Docker network exists
if ! docker network inspect "$NETWORK" &>/dev/null; then
    echo -e "${RED}✗ FAIL: Docker network '$NETWORK' does not exist${NC}"
    exit 1
fi
echo -e "${GREEN}✓${NC} Docker network exists: $NETWORK"

# Check Docker image exists
if ! docker image inspect "$IMAGE_NAME" &>/dev/null; then
    echo -e "${RED}✗ FAIL: Docker image '$IMAGE_NAME' not found${NC}"
    echo "  Run: docker build -f infrastructure/Dockerfile.velo-fibre-bot -t $IMAGE_NAME ."
    exit 1
fi
echo -e "${GREEN}✓${NC} Docker image exists: $IMAGE_NAME"

# Check PostgreSQL is reachable
echo "  Checking PostgreSQL connection..."
POSTGRES_CHECK=$(docker run --rm --network "$NETWORK" postgres:15-alpine \
    pg_isready -h postgres -p 5432 -U boss_admin 2>&1 || echo "FAIL")

if echo "$POSTGRES_CHECK" | grep -q "accepting connections"; then
    echo -e "${GREEN}✓${NC} PostgreSQL is reachable"
else
    echo -e "${YELLOW}⚠${NC} PostgreSQL connection check failed (may still work)"
fi

echo ""

# ============================================================================
# STEP 2: STOP AND REMOVE OLD CONTAINER
# ============================================================================
echo -e "${YELLOW}[2/7] Removing Old Container${NC}"

if docker ps -a --format '{{.Names}}' | grep -q "^${CONTAINER_NAME}$"; then
    echo "  Stopping old container..."
    docker stop "$CONTAINER_NAME" &>/dev/null || true
    echo "  Removing old container..."
    docker rm "$CONTAINER_NAME" &>/dev/null || true
    echo -e "${GREEN}✓${NC} Old container removed"
else
    echo -e "${GREEN}✓${NC} No old container to remove"
fi

echo ""

# ============================================================================
# STEP 3: CLEAR TELEGRAM WEBHOOK
# ============================================================================
echo -e "${YELLOW}[3/7] Clearing Telegram Webhook${NC}"

WEBHOOK_DELETE=$(curl -s "https://api.telegram.org/bot${BOT_TOKEN}/deleteWebhook")
WEBHOOK_OK=$(echo "$WEBHOOK_DELETE" | grep -o '"ok":true' || echo "")

if [ -n "$WEBHOOK_OK" ]; then
    echo -e "${GREEN}✓${NC} Telegram webhook cleared"
else
    echo -e "${YELLOW}⚠${NC} Could not clear webhook (may not be critical)"
fi

echo ""

# ============================================================================
# STEP 4: START NEW CONTAINER
# ============================================================================
echo -e "${YELLOW}[4/7] Starting New Container${NC}"

CONTAINER_ID=$(docker run -d \
    --name "$CONTAINER_NAME" \
    --network "$NETWORK" \
    --restart unless-stopped \
    --env-file "$ENV_FILE" \
    -e POSTGRES_HOST=postgres \
    -e POSTGRES_PORT=5432 \
    -e POSTGRES_USER=boss_admin \
    -e POSTGRES_PASSWORD=bossadmin123 \
    -e POSTGRES_DB=boss_vps \
    -e CLAUDE_VISION_AGENT_URL=http://claude-vision-agent:5001 \
    -v /root/dr_photos:/app/data/dr_photos \
    -v /root/dr_sessions:/app/data/dr_sessions \
    "$IMAGE_NAME")

if [ -z "$CONTAINER_ID" ]; then
    echo -e "${RED}✗ FAIL: Could not start container${NC}"
    exit 1
fi

echo -e "${GREEN}✓${NC} Container started: ${CONTAINER_ID:0:12}"

echo ""

# ============================================================================
# STEP 5: WAIT FOR STARTUP
# ============================================================================
echo -e "${YELLOW}[5/7] Waiting for Bot Startup${NC}"

echo "  Waiting for initialization (15 seconds)..."
sleep 15

# Check if container is still running
if ! docker ps --format '{{.Names}}' | grep -q "^${CONTAINER_NAME}$"; then
    echo -e "${RED}✗ FAIL: Container stopped unexpectedly${NC}"
    echo ""
    echo "Last 50 lines of logs:"
    docker logs --tail 50 "$CONTAINER_NAME"
    exit 1
fi

echo -e "${GREEN}✓${NC} Container is running"

echo ""

# ============================================================================
# STEP 6: VALIDATE BOT OPERATION
# ============================================================================
echo -e "${YELLOW}[6/7] Validating Bot Operation${NC}"

# Check logs for successful startup
echo "  Checking startup logs..."
STARTUP_LOGS=$(docker logs --tail 100 "$CONTAINER_NAME" 2>&1)

# Check for critical errors
if echo "$STARTUP_LOGS" | grep -qi "error.*failed to initialize\|exception\|traceback"; then
    echo -e "${YELLOW}⚠${NC} Possible errors detected in logs:"
    echo "$STARTUP_LOGS" | grep -i "error\|exception" | tail -5
fi

# Check for successful polling start
if echo "$STARTUP_LOGS" | grep -q "Starting Telegram polling mode\|Polling for messages"; then
    echo -e "${GREEN}✓${NC} Bot started polling successfully"
else
    echo -e "${RED}✗ FAIL: Bot did not start polling${NC}"
    echo ""
    echo "Recent logs:"
    echo "$STARTUP_LOGS" | tail -20
    exit 1
fi

# Check for database connection
if echo "$STARTUP_LOGS" | grep -q "password authentication failed"; then
    echo -e "${YELLOW}⚠${NC} Database authentication issue detected (session persistence may fail)"
else
    echo -e "${GREEN}✓${NC} No database authentication errors"
fi

# Verify bot is responding to Telegram API
echo "  Testing Telegram API connectivity..."
sleep 2

RECENT_LOGS=$(docker logs --tail 50 "$CONTAINER_NAME" 2>&1)
if echo "$RECENT_LOGS" | grep -q "Polling Telegram API\|Response: status=200"; then
    echo -e "${GREEN}✓${NC} Bot is communicating with Telegram API"
else
    echo -e "${RED}✗ FAIL: No Telegram API communication detected${NC}"
    exit 1
fi

echo ""

# ============================================================================
# STEP 7: DEPLOYMENT SUMMARY
# ============================================================================
echo -e "${YELLOW}[7/7] Deployment Summary${NC}"

echo ""
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo -e "${GREEN}✓ DEPLOYMENT SUCCESSFUL${NC}"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""
echo "Bot Details:"
echo "  • Username: @$BOT_USERNAME"
echo "  • Container: $CONTAINER_NAME (${CONTAINER_ID:0:12})"
echo "  • Network: $NETWORK"
echo "  • Status: Running"
echo ""
echo "Next Steps:"
echo "  1. Test with: /start command to @velo_fibre_bot"
echo "  2. Test DR: /dr 1729500 (Lawley project)"
echo "  3. Monitor: docker logs -f $CONTAINER_NAME"
echo ""
echo "Troubleshooting Commands:"
echo "  • View logs:    docker logs -f $CONTAINER_NAME"
echo "  • Check status: docker ps | grep $CONTAINER_NAME"
echo "  • Restart bot:  docker restart $CONTAINER_NAME"
echo "  • Redeploy:     bash $0"
echo ""
