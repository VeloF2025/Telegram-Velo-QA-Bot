# Velo Fibre Bot - Operations Guide

**Last Updated:** 2025-12-09
**Status:** Production
**Bot:** @velo_fibre_bot

---

## 🚀 Quick Start

### Deploy Bot
```bash
# 1. Validate configuration
python scripts/validate_velo_fibre_config.py

# 2. Deploy bot
bash scripts/deploy_velo_fibre_bot.sh

# 3. Monitor logs
docker logs -f velo-fibre-bot
```

### Health Check
```bash
# Check if bot is running
docker ps | grep velo-fibre-bot

# Check recent logs for errors
docker logs --tail 50 velo-fibre-bot 2>&1 | grep -i error

# Check bot status with Telegram API
curl -s "https://api.telegram.org/bot$(grep TELEGRAM_BOT_TOKEN /opt/boss/infrastructure/.env | cut -d'=' -f2)/getMe" | python -m json.tool
```

---

## 📋 Configuration Reference

### Required Environment Variables

**Location:** `/opt/boss/infrastructure/.env`

```bash
# Telegram Configuration
TELEGRAM_BOT_TOKEN=8506942640:AAEHqwM1A0NUruhY4koNjFxbsbNe_I1aSYo  # @velo_fibre_bot
TELEGRAM_USER_ID=331729090  # Hein van Vuuren

# VPS PostgreSQL (for session persistence)
POSTGRES_HOST=postgres
POSTGRES_PORT=5432
POSTGRES_USER=boss_admin
POSTGRES_PASSWORD=bossadmin123
POSTGRES_DB=boss_vps

# Neon PostgreSQL (for DR validation)
NEON_DATABASE_URL=postgresql://neondb_owner:npg_aRNLhZc1G2CD@ep-dry-night-a9qyh4sj-pooler.gwc.azure.neon.tech/neondb?sslmode=require&channel_binding=require

# Vision Agent (for photo AI verification)
CLAUDE_VISION_AGENT_URL=http://claude-vision-agent:5001
VISION_ENDPOINT=http://localhost:1234  # LM Studio fallback
```

### Docker Configuration

**Container Name:** `velo-fibre-bot`
**Image:** `boss-velo-fibre-bot:latest`
**Network:** `boss-vps-network`
**Restart Policy:** `unless-stopped`

**Volumes:**
- `/root/dr_photos:/app/data/dr_photos` - Photo storage
- `/root/dr_sessions:/app/data/dr_sessions` - Session persistence

---

## 🔧 Troubleshooting Guide

### Issue: Bot Not Responding to Commands

**Symptoms:**
- /start command gets no response
- Bot shows as online but doesn't reply

**Diagnosis:**
```bash
# Check if container is running
docker ps | grep velo-fibre-bot

# Check recent logs
docker logs --tail 100 velo-fibre-bot

# Look for polling activity
docker logs velo-fibre-bot 2>&1 | grep "Polling Telegram API"

# Verify bot token
curl -s "https://api.telegram.org/bot$(grep TELEGRAM_BOT_TOKEN /opt/boss/infrastructure/.env | cut -d'=' -f2)/getMe"
```

**Common Causes:**

1. **Wrong Bot Token**
   - **Check:** Bot username should be @velo_fibre_bot
   - **Fix:** Update TELEGRAM_BOT_TOKEN in .env and redeploy

2. **Webhook Conflict**
   - **Symptom:** "409 Conflict" in logs
   - **Fix:** Clear webhook before starting:
     ```bash
     curl "https://api.telegram.org/bot<TOKEN>/deleteWebhook"
     ```

3. **Container Not Running**
   - **Fix:** Restart container:
     ```bash
     docker restart velo-fibre-bot
     ```

---

### Issue: Database Connection Failures

**Symptoms:**
- "password authentication failed for user 'boss_admin'" in logs
- Session persistence not working

**Diagnosis:**
```bash
# Check database connection
docker run --rm --network boss-vps-network postgres:15-alpine \
  pg_isready -h postgres -p 5432 -U boss_admin

# Check if PostgreSQL container is running
docker ps | grep postgres

# Check network connectivity
docker network inspect boss-vps-network
```

**Common Causes:**

1. **Wrong Network**
   - **Check:** Container must be on `boss-vps-network`
   - **Fix:** Redeploy with correct network:
     ```bash
     bash scripts/deploy_velo_fibre_bot.sh
     ```

2. **PostgreSQL Not Running**
   - **Check:** `docker ps | grep postgres`
   - **Fix:** Start PostgreSQL container

3. **Wrong Credentials**
   - **Check:** POSTGRES_PASSWORD in .env
   - **Fix:** Update .env and restart bot

---

### Issue: DR Validation Not Working

**Symptoms:**
- Bot rejects all DR numbers
- "DR not found" for valid DRs

**Diagnosis:**
```bash
# Test Neon database connection
docker exec -it velo-fibre-bot python3 -c "
import asyncpg
import asyncio

async def test():
    conn = await asyncpg.connect('postgresql://neondb_owner:npg_aRNLhZc1G2CD@ep-dry-night-a9qyh4sj-pooler.gwc.azure.neon.tech/neondb?sslmode=require')
    result = await conn.fetch('SELECT drop_number, project FROM valid_drop_numbers LIMIT 5')
    print(result)
    await conn.close()

asyncio.run(test())
"
```

**Common Causes:**

1. **Missing NEON_DATABASE_URL**
   - **Fix:** Add to .env and redeploy

2. **Invalid Neon Credentials**
   - **Fix:** Update credentials in .env

3. **Network Issue**
   - **Check:** Container can reach external URLs
   - **Fix:** Check firewall/network settings

---

### Issue: High Error Rate

**Symptoms:**
- Many errors in logs
- Bot slow or unresponsive

**Diagnosis:**
```bash
# Count errors in last 100 lines
docker logs --tail 100 velo-fibre-bot 2>&1 | grep -c "ERROR\|Exception"

# Check memory usage
docker stats --no-stream velo-fibre-bot

# Check for specific error patterns
docker logs velo-fibre-bot 2>&1 | grep -i "timeout\|connection\|refused"
```

**Common Causes:**

1. **Memory Leak**
   - **Fix:** Restart bot regularly (cron job)

2. **Network Timeouts**
   - **Fix:** Increase timeout values in code

3. **Too Many Requests**
   - **Fix:** Add rate limiting

---

## 🔄 Common Operations

### Restart Bot
```bash
docker restart velo-fibre-bot
```

### Redeploy Bot
```bash
# Full redeployment with validation
bash scripts/deploy_velo_fibre_bot.sh
```

### View Logs
```bash
# Last 100 lines
docker logs --tail 100 velo-fibre-bot

# Follow live logs
docker logs -f velo-fibre-bot

# Search for errors
docker logs velo-fibre-bot 2>&1 | grep -i error
```

### Clear Telegram Webhook
```bash
BOT_TOKEN=$(grep TELEGRAM_BOT_TOKEN /opt/boss/infrastructure/.env | cut -d'=' -f2)
curl "https://api.telegram.org/bot${BOT_TOKEN}/deleteWebhook"
```

### Rebuild Image
```bash
cd /opt/boss
docker build -f infrastructure/Dockerfile.velo-fibre-bot -t boss-velo-fibre-bot:latest .
```

---

## 📊 Monitoring

### Key Metrics to Monitor

1. **Container Status**
   - Should always be "Up"
   - Restart count should be low

2. **Log Error Rate**
   - <5 errors per hour is normal
   - >20 errors per hour needs investigation

3. **Memory Usage**
   - Should stay <200MB
   - Growing memory = possible leak

4. **Response Time**
   - Bot should respond to /start in <2 seconds
   - Delays >5 seconds indicate issues

### Automated Monitoring

**Setup Health Monitor:**
```bash
# Copy monitor script to VPS
scp scripts/monitor_velo_fibre_bot.sh root@72.61.197.178:/root/

# Run in background
ssh root@72.61.197.178 "nohup bash /root/monitor_velo_fibre_bot.sh &"
```

---

## 🚨 Emergency Procedures

### Bot Completely Down

```bash
# 1. Check if container exists
docker ps -a | grep velo-fibre-bot

# 2. Try restarting
docker restart velo-fibre-bot

# 3. If restart fails, redeploy
bash scripts/deploy_velo_fibre_bot.sh

# 4. If deployment fails, rebuild and redeploy
cd /opt/boss
docker build -f infrastructure/Dockerfile.velo-fibre-bot -t boss-velo-fibre-bot:latest .
bash scripts/deploy_velo_fibre_bot.sh
```

### Bot Responding But Broken

```bash
# 1. Check logs for errors
docker logs --tail 200 velo-fibre-bot 2>&1 | grep -i "error\|exception\|traceback"

# 2. Test specific functionality
# Send /start to bot on Telegram

# 3. If database issues, check PostgreSQL
docker ps | grep postgres
docker logs --tail 50 postgres

# 4. Restart bot
docker restart velo-fibre-bot
```

### Token Compromised

```bash
# 1. Update token in .env immediately
nano /opt/boss/infrastructure/.env

# 2. Revoke old token via BotFather
# Contact @BotFather on Telegram

# 3. Redeploy with new token
bash scripts/deploy_velo_fibre_bot.sh
```

---

## 📞 Support Contacts

**Bot Username:** @velo_fibre_bot
**Bot Token (masked):** 8506942640:AAE...aSYo
**Authorized User:** Hein van Vuuren (331729090)

**VPS:** 72.61.197.178
**SSH:** `ssh root@72.61.197.178`

---

## 📝 Change Log

### 2025-12-09
- ✅ Fixed bot token (now @velo_fibre_bot)
- ✅ Fixed database network (boss-vps-network)
- ✅ Created deployment automation scripts
- ✅ Created configuration validation
- ✅ Created operations documentation

---

## 🔗 Related Documentation

- [DR Photo Verification Requirements](./DR_PHOTO_VERIFICATION_VISUAL_GUIDE.md)
- [GPS Location Feature](./GPS_LOCATION_FEATURE_COMPLETION_SUMMARY.md)
- [Velo Fibre Bot Deployment](./VELO_FIBRE_BOT_DEPLOYMENT.md)
- [Docker Architecture](./DOCKER_ARCHITECTURE.md)
