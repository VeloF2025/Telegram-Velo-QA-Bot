# Velo Fibre Bot - Quick Reference Card

**Bot:** @velo_fibre_bot | **VPS:** 72.61.197.178

---

## 🚀 One-Line Operations

### Deploy/Redeploy Bot
```bash
ssh root@72.61.197.178 "cd /opt/boss && bash scripts/deploy_velo_fibre_bot.sh"
```

### Validate Configuration
```bash
ssh root@72.61.197.178 "cd /opt/boss && python3 scripts/validate_velo_fibre_config.py"
```

### Restart Bot
```bash
ssh root@72.61.197.178 "docker restart velo-fibre-bot"
```

### View Live Logs
```bash
ssh root@72.61.197.178 "docker logs -f velo-fibre-bot"
```

### Check Bot Status
```bash
ssh root@72.61.197.178 "docker ps | grep velo-fibre-bot && docker logs --tail 20 velo-fibre-bot 2>&1 | grep -E 'error|polling|started'"
```

---

## 🔍 Quick Diagnostics

### Is Bot Running?
```bash
ssh root@72.61.197.178 "docker ps --format 'table {{.Names}}\t{{.Status}}' | grep velo-fibre-bot"
```

### Recent Errors?
```bash
ssh root@72.61.197.178 "docker logs --tail 100 velo-fibre-bot 2>&1 | grep -i 'error\|exception' | tail -10"
```

### Bot Token Valid?
```bash
curl -s "https://api.telegram.org/bot8506942640:AAEHqwM1A0NUruhY4koNjFxbsbNe_I1aSYo/getMe" | grep -o '"username":"[^"]*"'
```

### Database Connected?
```bash
ssh root@72.61.197.178 "docker logs --tail 50 velo-fibre-bot 2>&1 | grep -i 'database\|postgres'"
```

---

## 🛠️ Emergency Fixes

### Bot Not Responding
```bash
# Quick restart
ssh root@72.61.197.178 "docker restart velo-fibre-bot"

# If that fails, full redeploy
ssh root@72.61.197.178 "cd /opt/boss && bash scripts/deploy_velo_fibre_bot.sh"
```

### Clear Webhook Conflict
```bash
curl "https://api.telegram.org/bot8506942640:AAEHqwM1A0NUruhY4koNjFxbsbNe_I1aSYo/deleteWebhook"
```

### Rebuild Image
```bash
ssh root@72.61.197.178 "cd /opt/boss && docker build -f infrastructure/Dockerfile.velo-fibre-bot -t boss-velo-fibre-bot:latest . && bash scripts/deploy_velo_fibre_bot.sh"
```

---

## 📊 Key Health Indicators

### ✅ Healthy Bot Shows:
- Container status: `Up X minutes/hours`
- Recent logs: `Polling Telegram API`
- Responds to `/start` in <2 seconds
- No `ERROR` or `Exception` in last 50 log lines

### ⚠️ Unhealthy Bot Shows:
- Container status: `Restarting` or not found
- Logs: Multiple `ERROR` or `Exception` entries
- No `/start` response after 5+ seconds
- Logs show: `409 Conflict` or `password authentication failed`

---

## 📞 Test Commands

### Test on Telegram
```
/start              → Should show welcome message
/help               → Should show help guide
/dr 1729500         → Should start Lawley project DR
/dr test001         → Should start test DR (bypasses validation)
```

### Expected Responses
- `/start` → Full welcome message with project list
- `/dr 1729500` → "✅ DR Validated: Lawley Project"
- `/dr 999999` → "❌ Invalid DR: Not found in database"

---

## 🔐 Credentials Reference

**Telegram:**
- Bot: @velo_fibre_bot
- Token: 8506942640:AAEHqwM1A0NUruhY4koNjFxbsbNe_I1aSYo
- User ID: 331729090 (Hein)

**VPS PostgreSQL:**
- Host: postgres (Docker network)
- Port: 5432
- User: boss_admin
- Password: bossadmin123
- Database: boss_vps

**Neon PostgreSQL:**
- URL: postgresql://neondb_owner:npg_aRNLhZc1G2CD@ep-dry-night-a9qyh4sj-pooler.gwc.azure.neon.tech/neondb
- Purpose: DR validation lookup

---

## 📝 Common Issues & Fixes

| Issue | Quick Fix |
|-------|-----------|
| Bot offline | `ssh root@72.61.197.178 "docker restart velo-fibre-bot"` |
| Wrong bot responding | Check token in `/opt/boss/infrastructure/.env` |
| DR validation fails | Check NEON_DATABASE_URL in .env |
| 409 Conflict | `curl "https://api.telegram.org/bot<TOKEN>/deleteWebhook"` |
| Database errors | Check bot is on `boss-vps-network` |
| High memory usage | Restart bot, consider scheduled restarts |

---

## 📅 Scheduled Maintenance

**Recommended:**
- **Daily:** Review error logs
- **Weekly:** Check memory usage
- **Monthly:** Full redeploy to clear any issues

**Automated Monitoring:**
```bash
# Setup health monitor (runs in background)
ssh root@72.61.197.178 "nohup bash /opt/boss/scripts/monitor_velo_fibre_bot.sh > /var/log/velo-bot-monitor.log 2>&1 &"
```

---

## 🔗 Full Documentation

For detailed troubleshooting and operations, see:
- `docs/VELO_FIBRE_BOT_OPERATIONS.md`
- `docs/DR_PHOTO_VERIFICATION_VISUAL_GUIDE.md`
- `docs/GPS_LOCATION_FEATURE_COMPLETION_SUMMARY.md`

---

**Last Updated:** 2025-12-09
**Version:** 1.0
