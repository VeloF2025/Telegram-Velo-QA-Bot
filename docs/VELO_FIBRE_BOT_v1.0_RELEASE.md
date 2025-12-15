# Velo Fibre Bot v1.0 - Release Notes

**Release Date:** 2025-12-09 00:30 UTC+2
**Git Tag:** `velo-fibre-bot-v1.0`
**Git Commit:** `0c0e31b`

---

## Deployment Details

| Item | Value |
|------|-------|
| VPS | 72.61.197.178 |
| Container | `velo-fibre-bot` |
| Bot | @velo_fibre_bot |
| Port | 8091 |
| Vision AI | Gemini 2.0 Flash (Experimental) |

---

## Features

### Core Workflow
- **11-step photo verification** for fiber installations
- **GPS location verification** with 25m threshold
- **3-strike auto-advance** system for failed steps
- **Serial number extraction** (Steps 8 & 9)

### Session Management
- ✅ **Session persistence** across bot restarts
- ✅ **In-memory session check** before database (prevents session loss)
- ✅ **Progress tracking** from session files (not just DB)
- ✅ Sessions stored at `/root/boss_data/dr_sessions/`

### Multi-Photo Steps
- **Step 2**: Pole + Dome Joint → Cable Run + Connection (2-3 photos)
- **Step 4**: Cable Entry Inside → Routing to ONT location (2 photos)
- **Step 5**: Mounting Bracket + Wall Plug (2 photos)

### Step-Specific Fixes
- **Step 4**: "where ONT will be" language (not installed yet)
- **Step 5**: Multi-photo for mounting bracket AND wall plug
- **Step 10**: Lenient UPS visibility (accepts partial/behind ONT)
- **Markdown escaping** for element names with underscores

---

## How to Restore This Version

```bash
# From local machine
cd "C:\Jarvis\AI Workspace\BOSS"
git checkout velo-fibre-bot-v1.0

# Redeploy
scripts\deploy_velo_fibre_bot.bat
```

---

## Session File Location

**VPS:** `/root/boss_data/dr_sessions/`
**Format:** `{DR_NUMBER}_{CHAT_ID}.json`

Example: `DRTEST333424_331729090.json`

---

## Key Commands

```bash
# Check bot status
ssh root@72.61.197.178 "docker ps | grep velo-fibre-bot"

# View logs
ssh root@72.61.197.178 "docker logs velo-fibre-bot --tail 100"

# Restart bot
ssh root@72.61.197.178 "docker restart velo-fibre-bot"

# Check sessions
ssh root@72.61.197.178 "ls -la /root/boss_data/dr_sessions/"
```

---

## Tested & Verified
- Session persistence across restarts ✅
- Progress calculation from session files ✅
- Multi-photo step workflows ✅
- GPS location verification ✅
