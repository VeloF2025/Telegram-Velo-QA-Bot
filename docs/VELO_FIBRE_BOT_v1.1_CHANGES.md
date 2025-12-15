# Velo Fibre Bot v1.1 - Changes Since v1.0 Release

**Date:** 2025-12-09
**Previous Milestone:** v1.0 - Session Persistence + Progress Tracking

---

## Summary of Changes

This document tracks all changes made to the Velo Fibre Bot since the v1.0 milestone release.

---

## Issue 1: Step 8 Serial Number Extraction Failing

### Problem
- Step 8 (ONT Serial) was auto-advancing after 3 failed attempts
- The Nokia ONT photo showing serial `ALCLB47CEB41` was not being extracted
- Vision AI returned `accepted=true` but `serial_number=null`

### Root Cause
The `claude_vision_agent.py` had a generic prompt that didn't emphasize **MANDATORY** serial extraction for Steps 8 & 9.

### Fix Applied
**File:** `services/vision_agent/claude_vision_agent.py`

Added explicit Step 8 & 9 serial extraction instructions (lines ~328-358):

```python
# CRITICAL: Step 8 and 9 require MANDATORY serial number extraction
serial_extraction_section = ""
if step_number == 8:
    serial_extraction_section = """
**🔴 MANDATORY SERIAL NUMBER EXTRACTION (Step 8 - ONT Serial):**
This step REQUIRES you to extract and return the actual serial number text.
- Look for labels: "S/N:", "Serial Number:", "SN:", or barcode text
- Valid ONT serial prefixes: ALCLB (Alcatel-Lucent/Nokia), HWTC (Huawei), ZTE, FH (Fiberhome)
- Example serials: ALCLB47CEB41, HWTC12345678, ZTE87654321
- You MUST read the actual alphanumeric characters and return them
- If serial is visible but hard to read, try your best - partial is better than null
- The "serial_number" field in your response is REQUIRED - do NOT leave it null if visible
- REJECT (accepted=false) if you cannot read any serial number at all
"""
```

Similar section added for Step 9 (UPS Serial).

---

## Issue 2: Step 10 Rejecting Photos with UPS Behind ONT

### Problem
- Step 10 (Final Installation) was rejecting photos where UPS is mounted behind/beside the ONT
- User reported: "this is an issue, we need to adjust this, the UPS is installed in the photo at the back of the ont against the wall"
- The GIZZU UPS (black device with green LED battery indicators) was not recognized

### Root Cause
1. Generic prompt didn't understand that UPS is often mounted behind ONT
2. Model didn't recognize "GIZZU" as a UPS brand
3. Model confused power strip with UPS

### Fix Applied
**File:** `services/vision_agent/claude_vision_agent.py`

Added comprehensive Step 10 lenient UPS rules (lines ~360-393):

```python
# Step 10: Be VERY lenient about UPS visibility
step10_section = ""
if step_number == 10:
    step10_section = """
**🚨 CRITICAL OVERRIDE FOR STEP 10 - READ THIS FIRST! 🚨**

**KNOWN UPS BRANDS IN FIBER INSTALLATIONS:**
- **GIZZU** - Black device with green LED battery indicators (VERY COMMON!)
- **Mecer** - UPS/inverter units
- **RCT** - Power backup devices
- **Ellies** - Battery backup units
- Any black rectangular device with LED indicators near the ONT

**🟢 YOU MUST ACCEPT THE PHOTO IF ANY OF THESE ARE TRUE:**
1. You see a **GIZZU** branded device (black box with green LEDs) - THIS IS THE UPS!
2. You see ANY black device mounted above/behind/beside the ONT with LED indicators
3. You see a device with battery level indicators (green lights showing charge level)
4. You see the ONT mounted on a board/bracket with another device nearby
5. The installation shows ONT + Router + any additional black device = COMPLETE

**🔴 ONLY REJECT IF:**
- There is ONLY the ONT visible with bare wall (no other devices)
- You can confirm NO UPS/battery backup device exists anywhere in frame
"""
```

Also added Step 10 criteria to evaluation section:
```python
7. **For Step 10: Is the UPS visible OR is there a black device behind/beside the ONT? If YES, ACCEPT!**
```

---

## Issue 3: Session Completion Message Too Brief

### Problem
- After completing all 11 steps, the bot only showed: "✅ All steps complete! Session ended."
- No celebration for 11/11 perfect scores
- Weak feedback for technicians

### Root Cause
1. Missing `await` on `_complete_session()` call - may have caused response issues
2. Completion message was minimal and not encouraging

### Fix Applied
**File:** `services/remote_gateway/dr_qa_bot.py`

1. **Fixed missing `await`** (line ~4230):
```python
# Before:
return self._complete_session(chat_id)

# After:
return await self._complete_session(chat_id)
```

2. **Enhanced completion messages** based on score:

**Perfect Score (11/11):**
```
🏆🎉 *PERFECT SCORE!* 🎉🏆

━━━━━━━━━━━━━━━━━━━━━
*DR:* `{dr_number}`
*Project:* {project}
━━━━━━━━━━━━━━━━━━━━━

✅ *11/11 Steps Verified!*

🌟 *Excellent work!* All photos passed QA verification on the first submission.

This DR is now cleared for processing.

Thank you for your attention to quality! 👏
```

**Good Score (9-10/11):**
```
🎉 *Verification Complete!*
...
Great work! Most steps verified successfully.
⚠️ *Steps for manual review:* {steps}
```

**Lower Score (<9/11):**
```
📋 *Verification Complete*
...
⚠️ *Steps flagged for manual review:* {steps}
💡 *Tip:* Review the photo requirements for flagged steps...
```

---

## Issue 4: Symlink Handling in Docker Container

### Problem
- Bot container failed to start with `FileExistsError` on `/app/data/dr_photos`
- The `dr_photos` directory is a symlink on the VPS pointing to a Docker volume

### Root Cause
- `Path.mkdir(exist_ok=True)` fails on symlinks even though target exists
- Container couldn't follow symlink because target path wasn't mounted

### Fix Applied
**File:** `services/remote_gateway/dr_qa_bot.py` (line ~436-439):

```python
# Before:
self.dr_photos_dir = project_root / "data" / "dr_photos"
self.dr_photos_dir.mkdir(parents=True, exist_ok=True)

# After:
self.dr_photos_dir = project_root / "data" / "dr_photos"
# Handle symlinks gracefully - only mkdir if it doesn't exist as dir/symlink
if not self.dr_photos_dir.exists():
    self.dr_photos_dir.mkdir(parents=True, exist_ok=True)
```

**Docker run command updated** to mount volume directly:
```bash
docker run -d --name velo-fibre-bot \
  --network host \
  --env-file /opt/boss/.env \
  -v /opt/boss/data:/app/data \
  -v /var/lib/docker/volumes/boss-vps_dr_photos/_data:/app/data/dr_photos \
  -u root \
  boss-velo-fibre-bot:latest
```

---

## Files Modified

| File | Changes |
|------|---------|
| `services/vision_agent/claude_vision_agent.py` | Step 8/9 serial extraction, Step 10 UPS rules, **Step 11 DR sticker verification** |
| `services/remote_gateway/dr_qa_bot.py` | Completion messages, await fix, symlink handling, **pass dr_number to vision agent** |

---

## Deployment Commands

### Vision Agent
```bash
# Build
docker build -f infrastructure/Dockerfile.claude-vision-agent -t boss-claude-vision-agent:latest .

# Transfer
docker save boss-claude-vision-agent:latest -o /tmp/boss-claude-vision-agent.tar
scp /tmp/boss-claude-vision-agent.tar root@72.61.197.178:/tmp/

# Deploy
ssh root@72.61.197.178 "docker load -i /tmp/boss-claude-vision-agent.tar && \
  docker rm -f claude-vision-agent && \
  docker run -d --name claude-vision-agent --network host \
  -e GEMINI_API_KEY=<key> \
  boss-claude-vision-agent:latest"
```

### Velo Fibre Bot
```bash
# Build
docker build --no-cache -f infrastructure/Dockerfile.velo-fibre-bot -t boss-velo-fibre-bot:latest .

# Transfer
docker save boss-velo-fibre-bot:latest -o /tmp/boss-velo-fibre-bot.tar
scp /tmp/boss-velo-fibre-bot.tar root@72.61.197.178:/tmp/

# Deploy
ssh root@72.61.197.178 "docker load -i /tmp/boss-velo-fibre-bot.tar && \
  docker rm -f velo-fibre-bot && \
  docker run -d --name velo-fibre-bot --network host \
  --env-file /opt/boss/.env \
  -v /opt/boss/data:/app/data \
  -v /var/lib/docker/volumes/boss-vps_dr_photos/_data:/app/data/dr_photos \
  -u root \
  boss-velo-fibre-bot:latest"
```

---

## Testing Checklist

- [ ] Step 8 extracts Nokia ONT serial numbers (ALCLB prefix)
- [ ] Step 9 extracts UPS serial numbers
- [ ] Step 10 accepts photos with GIZZU UPS behind/beside ONT
- [ ] Step 10 accepts photos with UPS partially visible
- [ ] Step 11 verifies DR sticker is present on ONT
- [ ] Step 11 extracts DR number from sticker
- [ ] Step 11 rejects if DR number doesn't match session DR
- [ ] Step 11 rejects if no DR sticker visible
- [ ] 11/11 completion shows PERFECT SCORE message
- [ ] 9-10/11 completion shows "Great work" message
- [ ] <9/11 completion shows tip for improvement
- [ ] Menu keyboard appears (🆕 New DR, 📊 Status, etc.)
- [ ] No 409 Telegram polling conflicts

---

## Issue 5: Menu Keyboard Disappeared

### Problem
- User reported: "now the menu system is gone?"
- The keyboard buttons (🆕 New DR, 📊 Status, ❓ Help, etc.) were not appearing

### Root Cause
1. **409 Polling Conflicts** - Multiple getUpdates requests competing for updates
2. Messages received by "ghost" polling requests from previous container instances
3. Telegram's reply_markup wasn't being applied because updates were stolen

### Fix Applied
**Resolution Steps:**

1. **Stop existing container**:
```bash
docker stop velo-fibre-bot && docker rm velo-fibre-bot
```

2. **Clear webhook with pending updates**:
```bash
curl -s 'https://api.telegram.org/bot<TOKEN>/deleteWebhook?drop_pending_updates=true'
```

3. **Wait 3-5 seconds** for Telegram to clear all pending long-poll connections

4. **Restart container**:
```bash
docker run -d --name velo-fibre-bot --network host \
  --env-file /opt/boss/.env \
  -v /opt/boss/data:/app/data \
  -v /var/lib/docker/volumes/boss-vps_dr_photos/_data:/app/data/dr_photos \
  -u root \
  boss-velo-fibre-bot:latest
```

### Prevention
The menu keyboard IS properly implemented in `scripts/start_velo_fibre_bot_standalone.py`:
- `_get_reply_keyboard()` defines the keyboard at lines 80-102
- `send_message()` attaches keyboard to every message at lines 131-133

The issue was **not code** - it was **409 conflicts** from rapid container restarts stealing updates.

**Best Practice**: Always run `deleteWebhook?drop_pending_updates=true` before starting a new bot instance.

---

## Issue 6: Step 11 DR Sticker Verification

### Problem
- Step 11 (Green Lights / Final Check) did not verify that the DR sticker was placed on the ONT
- The DR number on the sticker must match the DR number being verified
- Without this check, technicians could submit photos from wrong installations

### Requirement
User requested: "I want to add in step 11 that the bot must check if the DR sticker has been placed on the ONT. This DR number must correspond with the DR number we are working on currently."

### Fix Applied
**File:** `services/vision_agent/claude_vision_agent.py`

1. **Added `dr_number` to EvaluationRequest model:**
```python
class EvaluationRequest(BaseModel):
    # ... existing fields ...
    dr_number: Optional[str] = None  # DR number for Step 11 verification
```

2. **Added DR sticker verification fields to EvaluationResponse:**
```python
class EvaluationResponse(BaseModel):
    # ... existing fields ...
    dr_number_found: Optional[str] = None  # DR number extracted from sticker (Step 11)
    dr_match: Optional[bool] = None  # Whether DR sticker matches expected DR (Step 11)
```

3. **Added Step 11 DR sticker verification prompt section:**
```python
step11_section = ""
if step_number == 11 and dr_number:
    step11_section = f"""
**🔴 MANDATORY DR STICKER VERIFICATION (Step 11 - Green Lights / Final Check):**

**EXPECTED DR NUMBER: {dr_number}**

**WHAT TO LOOK FOR:**
1. **DR Sticker Location**: Orange/yellow sticker placed ON the ONT device
2. **Sticker Text**: Below "fibertime" branding, text says "Quote the below DR number for assistance:"
3. **DR Number Format**: "DR" followed by 7 digits (e.g., DR1733368)
4. **The DR number MUST be: {dr_number}**

**🟢 ACCEPT IF:**
- DR sticker is visible on the ONT
- DR number on sticker matches {dr_number}
- Green lights are visible (4+ lights on)

**🔴 REJECT IF:**
- No DR sticker visible on the ONT → rejected, reason: "No DR sticker visible on ONT"
- DR sticker present but number doesn't match {dr_number} → rejected, reason: "DR number mismatch: found [X], expected {dr_number}"
- DR sticker present but unreadable → rejected, reason: "DR sticker present but number not readable"
- Less than 4 green lights visible → rejected, reason: "Insufficient green lights"
"""
```

**File:** `services/remote_gateway/dr_qa_bot.py`

4. **Updated `_evaluate_photo` to pass dr_number:**
```python
result = await self._evaluate_with_claude_agent(
    photo_data,
    step_number,
    step_info,
    sub_step=sub_step,
    dr_number=session.get("dr_number")  # Pass DR number for Step 11
)
```

5. **Updated `_evaluate_with_claude_agent` method signature:**
```python
async def _evaluate_with_claude_agent(
    self,
    photo_data: bytes,
    step_number: int,
    step_info: Dict[str, Any],
    sub_step: Optional[str] = None,
    service_url: str = "http://localhost:8092",
    dr_number: Optional[str] = None  # Added parameter
) -> Dict[str, Any]:
```

---

## Known Issues

1. **409 Polling Conflicts** - Can occur if bot container is rapidly restarted.
   - **Solution**: Always run `deleteWebhook?drop_pending_updates=true` and wait 3-5s before starting new instance
   - **Prevention Script**:
   ```bash
   docker stop velo-fibre-bot 2>/dev/null
   docker rm velo-fibre-bot 2>/dev/null
   curl -s 'https://api.telegram.org/bot<TOKEN>/deleteWebhook?drop_pending_updates=true'
   sleep 5
   docker run -d --name velo-fibre-bot ...
   ```

---

## Version History

| Version | Date | Changes |
|---------|------|---------|
| v1.0 | 2025-12-08 | Session persistence, progress tracking |
| v1.1 | 2025-12-09 | Serial extraction fix, Step 10 UPS rules, completion messages, menu fix, **Step 11 DR sticker verification** |
