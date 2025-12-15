# Velo Fibre Bot Management Skill

**Status:** Production v1.2.21
**Bot:** @velo_fibre_bot
**VPS:** 72.61.197.178
**Last Updated:** 2025-12-14

---

## Overview

This skill manages the Velo Fibre Bot - a Telegram-based DR (Delivery Report) photo verification system for fiber network installations. The bot guides field technicians through an 11-step photo verification workflow with AI-powered quality assurance.

**Purpose:** Ensure consistent, high-quality documentation of fiber installations through automated photo verification with strict validation rules.

---

## Quick Reference

### Bot Identity
| Property | Value |
|----------|-------|
| Username | @velo_fibre_bot |
| Token | `8506942640:AAEHqwM1A0NUruhY4koNjFxbsbNe_I1aSYo` |
| Multi-User Support | ✅ Yes (v1.2.21+) - All users receive responses in their own chat |
| Admin User | 331729090 (Hein van Vuuren) |

### Infrastructure
| Component | Value |
|-----------|-------|
| VPS | 72.61.197.178 |
| Container | `velo-fibre-bot` |
| Network | `boss-vps-network` |
| Image | `boss-velo-fibre-bot:latest` |
| Mode | Long-polling (no webhook) |
| DR Validation API | `http://72.61.197.178:8090` |

### DR Photo API (QA & Dashboard)

REST API for DR photo verification, QA evaluation, and dashboard integration.

**Base URL:** `http://72.61.197.178:8001`
**Container:** `boss-vps-dr-photo-api-1`

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/qa/status/{dr_number}` | GET | Get QA status with recalculated scores |
| `/api/qa/evaluate/{dr_number}` | POST | Run AI QA evaluation on DR photos |
| `/api/sessions` | GET | List all DR sessions |
| `/api/sessions/{dr_number}` | GET | Get specific session details |
| `/api/stats` | GET | Dashboard statistics |
| `/api/photos/{dr_number}` | GET | List photos for a DR |
| `/ws` | WS | WebSocket for real-time updates |

**QA Score Classification (v1.2.19):**
```
Score ≥80  → PASS (passed_count++)
Score 50-79 → NEEDS REVIEW (needs_review_count++)
Score <50  → FAIL (failed_count++)
```

**Example Usage:**
```bash
# Get QA status with corrected counts
curl "http://72.61.197.178:8001/api/qa/status/DR1734990?project=LAW"
# Response:
# {
#   "status": "failed",
#   "summary": {"passed_count": 0, "failed_count": 5, "needs_review_count": 2},
#   "results": [...7 photo evaluations with scores...],
#   "source": "file"
# }
```

### Drop Number Validation API (v1.0.0)

REST API for querying valid drop numbers from VPS PostgreSQL.

**Base URL:** `http://72.61.197.178:8090`

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/` | GET | Service info / health check |
| `/health` | GET | Database connection status |
| `/validate/{drop_number}` | GET | Validate single DR number |
| `/search?q={query}` | GET | Search DRs by partial match |
| `/project/{project}` | GET | Get all DRs for a project |
| `/stats` | GET | Statistics (totals by project) |

**Example Usage:**
```bash
# Validate a DR
curl http://72.61.197.178:8090/validate/DR1734014
# {"valid":true,"drop_number":"DR1734014","project":"Lawley","message":"Valid DR for Lawley project"}

# Search DRs
curl "http://72.61.197.178:8090/search?q=1734&limit=10"
# {"count":10,"results":[{"drop_number":"DR1734000","project":"Lawley","valid":true},...]}

# Get stats
curl http://72.61.197.178:8090/stats
# {"total_drops":64040,"by_project":{"Lawley":23707,"Mohadin":22140,"Mamelodi":18183,"Velo Test":10}}
```

**Container:** `drop-number-api` on port 8090

### Key Files
| File | Purpose |
|------|---------|
| `scripts/start_velo_fibre_bot_standalone.py` | Main bot entry point (850 lines) |
| `services/remote_gateway/dr_qa_bot.py` | Core DR QA logic (5000+ lines) |
| `infrastructure/docker-compose.velo-fibre-bot.yml` | Docker deployment config |
| `scripts/deploy_velo_fibre_bot.sh` | Automated deployment script |
| `scripts/validate_velo_fibre_config.py` | Pre-deployment validation |

---

## The Complete Verification Workflow

### Workflow Overview

The complete workflow has **12 stages**: 1 Location Stage + 11 Photo Steps.

```
┌─────────────────────────────────────────────────────────────┐
│                    DR VERIFICATION FLOW                      │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  /dr <number>  ──►  Location Stage  ──►  Steps 1-11         │
│                     (GPS or Address)     (Photo Verification)│
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

### Location Stage (BEFORE Step 1)

**Purpose:** Verify technician is at the correct DR site before photo submission.

**Flow:**
```
1. User sends: /dr 1729500
2. Bot validates DR against Neon database
3. Bot requests location:
   - Option A: Share GPS location (📎 → Location)
   - Option B: Enter address manually (/address <full address>)
4. Bot validates proximity (25m radius for real DRs)
5. If valid → Proceed to Step 1
```

**Project Differences:**

| Project Type | Location Required | 25m Proximity Check | Can Skip |
|--------------|-------------------|---------------------|----------|
| **Real DR** (Lawley, Mohadin, Mamelodi) | ✅ YES | ✅ YES (blocks if too far) | ❌ NO |
| **Test DR** (drtest0000) | ✅ YES (shown) | ❌ NO | ✅ YES |

**Real Project Flow:**
```
/dr 1729500
↓
"📍 Location Verification Required"
↓
User shares GPS location
↓
Bot checks: Is user within 25m of expected DR site?
├── YES → "✅ Location verified" → Proceed to Step 1
└── NO → "❌ Location mismatch (Xkm away)" → BLOCKED
         User must: Retry GPS | Enter address manually | Cancel
```

**Test Project Flow:**
```
/dr drtest0000
↓
"📍 Location Step (Optional for Test)"
↓
User can either:
├── Share location → "✅ Location Verified (Test Mode)" → Step 1
└── Send photo directly → Auto-skip location → Step 1
```

**Manual Address Entry:**
```
/address 123 Main Street, Pretoria, 0001
```
Used when:
- GPS signal weak (accuracy >25m)
- Camera doesn't include GPS in EXIF
- User prefers manual entry

---

### The 11 Photo Steps

Each photo step has:

1. **Required Elements** - What MUST be visible in the photo
2. **Validation Rules** - How the AI evaluates the photo
3. **Common Mistakes** - What causes rejection
4. **3-Strike System** - Auto-advance after 3 failed attempts

---

## Step 1: House Photo

**Type:** Single Photo
**Critical:** No

### Purpose
Property identification - verify we're at the correct location.

### Required Elements
- Full house front visible
- Property exterior clearly shown
- Street/unit number if visible
- Good lighting

### Validation Rules
```
ACCEPT if:
- Physical house, building, or property exterior is visible
- House/building is the primary subject

REJECT if:
- Indoor photo
- Close-up of equipment
- UPS, ONT, router visible instead of house
- Unrelated subject
```

### Instructions to Technician
```
📋 Instructions:
• Stand back to capture the full house front
• Show clear view of the property exterior
• Take photo in good lighting for best clarity
• Include street number if visible, or gate/unit number
• Any identifying features help (fence, gate, unique characteristics)
```

---

## Step 2: Cable from Pole (MULTI-PHOTO)

**Type:** Multi-Photo (2-3 photos)
**Critical:** No

### Purpose
Document the aerial fiber drop from utility pole to house.

### Required Elements (ALL must be captured across sub-steps)
1. `pole` - Utility pole (telephone/electric)
2. `dome_joint` - Fiber splice enclosure on pole
3. `cable_run` - Thin fiber cable running through air
4. `connection_point` - Where cable attaches to house

### Sub-Step 2A: Pole + Dome Joint

**Required:** pole, dome_joint

```
ACCEPT if BOTH visible:
- Utility pole clearly visible
- Dome joint (fiber splice enclosure) on or near pole

REJECT if:
- Pole NOT visible
- Dome joint NOT visible
- Ground-level equipment shown
- Indoor cabling shown
```

### Sub-Step 2B: Cable Run + Connection

**Required:** cable_run, connection_point

```
FIBER DROP CABLES:
- THIN black/gray cable (2-4mm diameter)
- Much thinner than power lines
- Runs from pole diagonally to house
- Connected via hook, bracket, or ring anchor

ACCEPT if BOTH visible:
- Cable running through air toward building
- Connection/attachment point on house

REJECT if:
- NO aerial cable visible
- Indoor photo
- Ground-level equipment only
```

### Sub-Step 2C: Missing Elements (Flexible)

**Purpose:** Capture any elements missed in 2A or 2B

```
ACCEPT if ANY element is clearly visible:
- pole, dome_joint, cable_run, OR connection_point

This is the final attempt - be generous in detection.
After 2C, proceed to Step 3 regardless of outcome.
```

### Instructions to Technician
```
📋 Multi-Photo Step:
This step may require 2-3 photos to capture all required elements:
• 2A: Pole + Dome Joint on pole
• 2B: Cable running to house + Connection point
• 2C: Any missing elements (if needed)

Submit your first photo showing as many elements as possible.
```

---

## Step 3: Cable Entry Outside

**Type:** Single Photo
**Critical:** YES - 70% field failure rate

### Purpose
Document WHERE the fiber cable enters the building exterior.

### Required Elements
- Cable entry point (conduit/hole/pipe) as MAIN FOCUS
- Close-up shot (not distant)
- Entry hardware clearly visible
- Exterior of building

### Validation Rules
```
⚠️ 70% OF FIELD PHOTOS FAIL THIS STEP

ACCEPT ONLY if ALL true:
- Cable entry point IS the main subject (not background)
- Entry point hardware (conduit/grommet/bracket) CLEARLY visible
- Close enough to IDENTIFY how cable enters building

IMMEDIATE REJECT:
- No cable entry point visible
- Entry point not clearly visible
- Photo too distant to see entry point
- Main focus is sky/clouds, not entry point
- Interior photo
- Only showing cable on wall WITHOUT showing where it enters
```

### Common Mistakes
```
❌ Taking photo of exterior wall WITHOUT showing where cable enters
❌ Distance shot where entry point is a speck
❌ Photo of sky with barely visible cables
❌ Cable running on wall but entry point cut off
```

### Instructions to Technician
```
📋 Instructions:
• ⚠️ CRITICAL: Must clearly show WHERE cable enters the building wall
• Get CLOSE to the cable entry point (not distant wall shot)
• Show the entry point hardware/conduit/grommet clearly visible
• Frame the shot so entry point is the main focus
• Include cable running from drop to entry point
• Ensure cable is properly secured and protected
• Capture any weatherproofing or sealing

❌ Common Mistake: Taking photo of exterior wall WITHOUT showing where cable enters
```

---

## Step 4: Cable Entry Inside (MULTI-PHOTO)

**Type:** Multi-Photo (1-2 photos)
**Critical:** No
**Context:** ONT NOT YET INSTALLED

### Purpose
Document internal cable routing from entry point to planned ONT mounting area.

### Required Elements (ALL must be captured)
1. `cable_entry_inside` - Where cable comes through wall from inside
2. `cable_routing` - Cable path toward ONT mounting area
3. `ont_location` - Wall area where ONT will be mounted

### Sub-Step 4A: Cable Entry Point Inside

**Required:** cable_entry_inside, cable_routing (ideally)

```
CONTEXT: ONT has NOT been installed yet.

ACCEPT if:
- Cable entry point through wall/ceiling visible from inside
- Cable routing toward planned ONT area (bonus)

REJECT if:
- Exterior photo
- No cable entry point visible
- Just equipment without entry point
```

### Sub-Step 4B: Cable Routing to Planned ONT Location

**Required:** cable_routing, ont_location

```
CONTEXT: ONT has NOT been installed yet.

ACCEPT if:
- Cable routing path visible from entry to planned mounting area
- Wall area where ONT will be mounted is visible (empty wall or bracket)

REJECT if:
- No cable routing visible
- Planned ONT mounting area not visible
- Exterior photo
```

### Instructions to Technician
```
📋 Multi-Photo Step:
This step may require 2 photos to capture all required elements:
• 4A: Cable entry point from inside (where it comes through wall)
• 4B: Cable routing to planned ONT mounting area (if not visible in 4A)

Submit your first photo showing as many elements as possible.

Note: ONT not yet installed at this step - show where it will be mounted.
```

---

## Step 5: Wall for Installation (MULTI-PHOTO)

**Type:** Multi-Photo (1-2 photos)
**Critical:** No
**Context:** BEFORE ONT installation

### Purpose
Document the prepared installation area with mounting bracket and power outlet.

### Required Elements
1. `mounting_bracket` - ANY of: plastic bracket, wooden board, metal plate, prepared surface
2. `wall_plug` - ANY of: electrical socket, power outlet, extension cord, power strip

### Sub-Step 5A: Mounting Bracket AND Wall Plug

```
BE LENIENT - field conditions vary

WHAT COUNTS AS mounting_bracket:
- White plastic ONT bracket on wall
- Wooden mounting board attached to wall
- Metal mounting plate
- ANY surface prepared for ONT installation

WHAT COUNTS AS wall_plug:
- Standard electrical socket (SA 3-pin, 2-pin, any type)
- Power outlet visible in photo
- Extension cord plugged into outlet
- Power strip visible

PASS (confidence ≥0.80):
- BOTH mounting bracket AND wall plug visible
- Installation area clearly shown

PARTIAL PASS (confidence 0.60-0.79):
- ONLY mounting bracket visible → request 5B
- ONLY wall plug visible → request 5B

REJECT ONLY IF:
- NO mounting bracket visible at all
- NO wall plug visible at all
- Photo blurry or unusable
- Wrong subject entirely

DO NOT REJECT FOR:
- ONT already installed (just note it)
- Cable management issues
- Lighting conditions
```

### Sub-Step 5B: Missing Element

**Purpose:** Show the element missing from 5A (either bracket or plug)

### Instructions to Technician
```
📋 Multi-Photo Step:
This step may require 2 photos to capture both required elements:
• 5A: Mounting bracket AND wall plug (both required)
• 5B: Missing element (if one not visible in 5A)

Submit your first photo showing both elements if possible.

Note: ONT not yet installed - show mounting bracket and power outlet only.
```

---

## Step 6: ONT Back After Install

**Type:** Single Photo
**Critical:** No

### Purpose
Document ONT rear panel showing fiber and power connections.

### Required Elements
- ONT device back/rear panel
- Fiber optic cable connected (small green/blue SC/LC connector)
- Power cable connected
- Port labels readable if possible

### Validation Rules
```
MUST BE:
- ONT device (Optical Network Terminal)
- BACK/REAR panel showing connections
- Fiber cable connected

REJECT IF:
- UPS/battery backup device (has battery indicators)
- Router/WiFi device without fiber connection
- Fiber cable NOT visible
- Front panel instead of back
```

### Instructions to Technician
```
📋 Instructions:
• Clear photo of ONT back panel
• Show fiber cable connection (should be secure)
• Show power cable connection
• Ensure all port labels are readable if possible
• Photo should show proper cable management
```

---

## Step 7: Power Meter Reading

**Type:** Single Photo
**Critical:** YES

### Purpose
Verify fiber signal strength is within acceptable range.

### Required Elements
- Power meter display showing dBm reading
- Wavelength must be 1490nm
- Reading must be UNDER -24 dBm (e.g., -23, -20, -18)

### Validation Rules
```
PASS if:
- Reading is -24 dBm or better (-20, -18, -15 are GOOD)
- Wavelength shown is 1490nm

FAIL if:
- Reading worse than -24 (e.g., -25, -26, -30)
- Wavelength not at 1490nm
- Display not readable
```

### Instructions to Technician
```
📋 CRITICAL Instructions:
• Meter MUST be set to 1490nm wavelength (check display)
• Reading MUST be UNDER -24 dBm (e.g., -23, -20, -18)
• Better readings: -20, -18, -15 (closer to 0)
• Worse readings: -25, -28, -30 (further from 0)
• Take photo straight-on to avoid glare on screen
• Ensure BOTH wavelength (1490) and dBm are clearly readable
• Wait for reading to stabilize before photo
```

---

## Step 8: ONT Barcode/Serial

**Type:** Single Photo
**Critical:** YES - 44% field failure rate
**AI Extraction:** Serial number stored in database

### Purpose
Capture ONT serial number for asset tracking.

### Required Elements
- Barcode/serial LABEL (on BACK or SIDE of ONT)
- Serial number clearly readable
- NOT the front panel with LED lights

### Validation Rules
```
⚠️ 44% FAIL because they photograph ONT FRONT PANEL instead of BARCODE LABEL

WHAT TO PHOTOGRAPH:
✅ BARCODE LABEL with serial number (BACK or SIDE of ONT)
✅ Manufacturer label with model/serial info

WHAT NOT TO PHOTOGRAPH:
❌ ONT FRONT PANEL with LED indicator lights
❌ Front face with Fibertime branding

VALID ONT SERIALS - MUST start with "ALCL":
- ✅ ALCL... (Alcatel-Lucent ONT - the ONLY valid prefix)

🚨 MANDATORY REJECTION RULE - NON-NEGOTIABLE:
If serial does NOT start with "ALCL" → PHOTO MUST BE REJECTED!
- Do NOT accept the photo
- Do NOT proceed to next step
- AI MUST respond: "❌ REJECTED - This is NOT an ONT serial. ONT serials MUST start with 'ALCL'. The serial [X] appears to be a UPS/Gizzu serial. Please photograph the ONT barcode label."

REJECT IMMEDIATELY - These are NOT ONT serials:
- ❌ N... (e.g., N2211005384 - this is a Gizzu/UPS serial!)
- ❌ GU, GZ, GIZZU... (UPS serials)
- ❌ Any prefix other than ALCL

⚠️ The extracted ONT serial will be verified again in Step 11 - it MUST match!
```

### Common Mistakes
```
❌ Photographing ONT front with LED lights instead of barcode label
❌ Blurry serial number
❌ Photographing UPS serial instead of ONT serial
```

### Instructions to Technician
```
📋 CRITICAL Instructions:
• ⚠️ IMPORTANT: Photograph the BARCODE/SERIAL LABEL (usually on BACK or SIDE of ONT)
• ❌ DO NOT photograph the ONT FRONT panel with LED lights - this is WRONG!
• ✅ DO photograph the barcode sticker with serial number/model info
• Serial number must be clearly readable
• Take close-up photo - fill the frame with the label
• Ensure good focus (tap screen to focus if needed)
• Avoid glare or shadows on the label
• Hold camera steady to prevent blur
• All characters must be sharp and legible

❌ Common Mistake: Photographing ONT front with lights instead of barcode label
```

---

## Step 9: UPS Serial Number

**Type:** Single Photo
**Critical:** YES
**AI Extraction:** Serial number stored in database

### Purpose
Capture UPS/Gizzu serial number for asset tracking.

### Required Elements
- UPS serial number label/sticker
- Serial number clearly readable
- Full serial number visible

### Validation Rules
```
PASS if:
- Serial number CLEARLY readable
- Full serial captured

FAIL if:
- Blurry
- Partially visible
- Unreadable
```

### Instructions to Technician
```
📋 CRITICAL Instructions:
• Serial number must be clearly readable
• Find the UPS serial label (usually on side or bottom)
• Take close-up photo of the complete label
• Ensure all text is in focus and legible
• Avoid reflections or glare on the label
• Include full serial number in frame
```

---

## Step 10: Final Installation

**Type:** Single Photo
**Critical:** YES - 80% field failure rate (UPS missing)

### Purpose
Document the complete, finished installation with ALL equipment.

### Required Elements (v1.2.10 - ONLY 3 REQUIRED)
1. **ONT** mounted on wall - REQUIRED (reject if missing)
2. **GIZZU/Router** device connected - REQUIRED (reject if missing)
3. **Cable management** functional - REQUIRED (reject if messy)
4. **Drop label** - DOCUMENTATION ONLY (report visibility, NEVER reject)

**v1.2.10 Note:** Drop label is checked in Step 11, not Step 10. The AI prompt has an explicit exception: "drop_label is NOT a required element - you can set accepted=true even if drop_label_visible=false"

### GIZZU IS THE UPS
**CRITICAL:** GIZZU devices ARE UPS units - The black GIZZU router with antennas IS a Mini DC UPS with built-in router combined in one device.

If you see a GIZZU device (black box, "GIZZU" branding, usually on top of ONT), the UPS requirement IS MET.

### Validation Rules (v1.2.10)
```
STEP 10 VALIDATION - 3 REQUIRED ELEMENTS:

1. ONT - REQUIRED
   - REJECT if ONT not visible

2. GIZZU/UPS - REQUIRED
   - GIZZU devices ARE UPS units (Mini DC UPS + Router combo)
   - If GIZZU visible (black box with antennas) = UPS + Router MET
   - REJECT if NO UPS/GIZZU visible at all
   - ACCEPT if UPS/GIZZU partially visible

3. CABLE MANAGEMENT - REQUIRED
   - REJECT if cables messy or disorganized

4. DROP LABEL - DOCUMENTATION ONLY (v1.2.10)
   - AI reports drop_label_visible=true/false
   - NEVER reject based on drop_label visibility
   - Drop label is checked in Step 11 instead
   - Explicit prompt exception added in v1.2.10

Look for UPS signs:
- Part of UPS device visible behind/beside ONT
- GIZZU device (black with antennas) = UPS!
- UPS power cable visible

ONLY REJECT if:
- ONT not visible (critical)
- NO router/UPS/GIZZU device visible at all (critical)
- Cables messy/disorganized (critical)
- Installation appears incomplete

NEVER REJECT for:
- Drop label not visible (documentation only)
- Drop label unclear/obscured (documentation only)
```

### Fibertime Standards (Document but don't reject)
```
1. DROP LABEL: Black text on yellow label - extract DR number if visible
2. CABLE MANAGEMENT: Cables reasonably organized, fiber not kinked
3. FIBER COIL: Slack loop ~300mm diameter (if visible)
```

### Common Mistakes
```
❌ Taking photo BEFORE UPS is installed (most common!)
❌ UPS completely out of frame
❌ Installation still in progress
```

### Instructions to Technician
```
📋 CRITICAL Instructions:
• ⚠️ WAIT FOR INSTALLATION TO BE 100% COMPLETE - DO NOT take photo early!
• ⚠️ MUST INCLUDE: ONT mounted + Router + UPS/Power backup + ALL cables connected
• ❌ CRITICAL ERROR: 80% of field photos are missing UPS/power backup!
• ✅ Verify ALL equipment is installed BEFORE taking photo:
  - ✅ ONT mounted on wall
  - ✅ Router/modem connected
  - ✅ UPS/battery backup installed and visible (CRITICAL!)
  - ✅ All cables connected and managed
  - ✅ Cable ties and professional cable management complete
• Show the entire installation area
• Demonstrate professional, tidy finish
• Capture wall mounting and cable organization

❌ Common Mistake: Taking photo before UPS/power backup is installed - WAIT until everything is done!
```

---

## Step 11: Green Lights

**Type:** Single Photo
**Critical:** YES

### Purpose
Verify ONT/Router is powered and operational.

### Required Elements
- At least 4 lights ON (any color: green, yellow, blue)
- Front panel with all indicators visible
- Lights clearly distinguishable

### Validation Rules
```
PASS if:
- 4 or more lights illuminated
- Any color counts (green, yellow, etc.)
- DR label matches the DR being tested (MANDATORY)
- ONT serial matches Step 8 serial (MANDATORY)

FAIL if:
- Fewer than 4 lights on

🚨 CROSS-VALIDATION REQUIREMENTS (MANDATORY):

1. DR LABEL MUST MATCH:
   - Extract the DR number from the yellow label in the photo
   - Compare with the DR being tested (e.g., DRTEST12343)
   - If mismatch → FLAG: "DR on label (DR1733472) does not match expected DR (DRTEST12343)"
   - In TEST MODE: Flag but allow to continue
   - In PRODUCTION: REJECT and request correct photo

2. ONT SERIAL MUST MATCH STEP 8:
   - If ONT serial is visible on the label, extract it
   - Compare with the serial recorded in Step 8
   - If mismatch → FLAG: "ONT serial on label does not match Step 8 serial"
   - This ensures the same ONT was photographed in both steps

Document (don't reject):
- Antennas upright vs folded
- Fibertime sticker centered
- Which specific lights are on
```

### Fibertime Standards (Document but don't reject)
```
1. ANTENNAS: WiFi antennas upright (not folded down)
2. FIBERTIME STICKER: Centered on device
3. DR LABEL: Black text on yellow background
4. LIGHTS: Identify POWER, LINK, LAN, 2.4GHz, 5GHz, INTERNET status
```

### Instructions to Technician
```
📋 CRITICAL Instructions:
• Must show at least 4 lights ON
• Lights can be any color (green, yellow, blue)
• Take photo close enough to see individual lights clearly
• If room is bright, cup hand around device to make lights visible
• Show the full front panel with all indicators
• Wait for all lights to stabilize before photo
```

---

## 3-Strike System

Each step/sub-step has a 3-strike system:

| Strike | Result |
|--------|--------|
| Strike 1 | Photo rejected, feedback given, retry allowed |
| Strike 2 | Photo rejected again, stronger feedback, retry allowed |
| Strike 3 | Auto-advance to next step, photo saved as "failed" for training |

This prevents technicians from getting stuck indefinitely on one step.

---

## Navigation Commands

### Skip Current Step (`/dr skip`)
- Skips the current step (counts as 3 failed attempts)
- Step is marked as "auto-advanced" for manual review
- **Cannot skip Step 1** (GPS verification is mandatory)
- Useful when a specific photo cannot be taken

### Go Back to Previous Step (`/dr back`)
- Returns to the previous step
- Clears attempt counts for both current and previous step
- Allows re-submission of photos
- **Cannot go back from Step 1** (already at first step)
- For multi-photo steps (2, 4, 5), returns to sub-step A

**Use cases for Back:**
- Photo submitted to wrong step
- Need to retake a previous photo
- Realized mistake in earlier submission

---

## Operations Commands

### Deploy Bot
```bash
# Quick deploy (copies files + restarts container)
scp services/remote_gateway/dr_qa_bot.py root@72.61.197.178:/opt/boss/services/remote_gateway/
scp scripts/start_velo_fibre_bot_standalone.py root@72.61.197.178:/opt/boss/scripts/
ssh root@72.61.197.178 "cd /opt/boss && docker build -f infrastructure/Dockerfile.velo-fibre-bot -t boss-velo-fibre-bot:latest ."
ssh root@72.61.197.178 "docker stop velo-fibre-bot && docker rm velo-fibre-bot"
ssh root@72.61.197.178 "docker run -d --name velo-fibre-bot --restart unless-stopped --network boss-vps-network --env-file /opt/boss/infrastructure/.env -v /opt/boss/data/dr_sessions:/app/data/dr_sessions -v /opt/boss/data/dr_photos:/app/data/dr_photos boss-velo-fibre-bot:latest"

# Verify deployment
ssh root@72.61.197.178 "docker logs --tail 20 velo-fibre-bot"
```

**Important:** The bot runs from a Docker image, not mounted volumes. Changes to source files require rebuilding the image.

### Restart Bot
```bash
ssh root@72.61.197.178 "docker restart velo-fibre-bot"
```

### View Logs
```bash
# Live logs
ssh root@72.61.197.178 "docker logs -f velo-fibre-bot"

# Recent errors
ssh root@72.61.197.178 "docker logs --tail 100 velo-fibre-bot 2>&1 | grep -i 'error\|exception'"

# Check polling activity
ssh root@72.61.197.178 "docker logs --tail 50 velo-fibre-bot 2>&1 | grep -i polling"
```

### Check Status
```bash
# Container status
ssh root@72.61.197.178 "docker ps | grep velo-fibre-bot"

# Health check
ssh root@72.61.197.178 "docker logs --tail 20 velo-fibre-bot 2>&1 | grep -E 'polling|started|error'"
```

### Clear Webhook (Fix 409 Conflicts)
```bash
curl "https://api.telegram.org/bot8506942640:AAEHqwM1A0NUruhY4koNjFxbsbNe_I1aSYo/deleteWebhook?drop_pending_updates=true"
```

### Verify Bot Token
```bash
curl -s "https://api.telegram.org/bot8506942640:AAEHqwM1A0NUruhY4koNjFxbsbNe_I1aSYo/getMe" | python -m json.tool
```

---

## Troubleshooting

### Issue: Other Users Don't See Bot Responses (Admin Sees Their Messages)

**Symptoms:**
- Other users type /start, see no response
- Admin receives their messages in his own Telegram chat
- Admin can see full conversation but user sees nothing

**Cause (Fixed in v1.2.21):** `send_message()` calls missing `chat_id` parameter, defaulting to admin's ID

**Verification:**
```bash
# Check that chat_id=chat_id is present in all send_message calls
ssh root@72.61.197.178 "docker exec velo-fibre-bot grep -c 'chat_id=chat_id' /app/scripts/start_velo_fibre_bot_standalone.py"
# Should return 18+

ssh root@72.61.197.178 "docker exec velo-fibre-bot grep -c 'chat_id=chat_id' /app/services/remote_gateway/dr_qa_bot.py"
# Should return 2+
```

**Fix:** Update to v1.2.21 or later. All `send_message()` calls must include `chat_id=chat_id`.

---

### Issue: Bot Not Responding

**Symptoms:** /start gets no response, bot shows online but silent

**Diagnosis:**
```bash
# Check container running
ssh root@72.61.197.178 "docker ps -a | grep velo-fibre-bot"

# Check for polling activity
ssh root@72.61.197.178 "docker logs --tail 50 velo-fibre-bot 2>&1 | grep -i polling"

# Check for errors
ssh root@72.61.197.178 "docker logs --tail 100 velo-fibre-bot 2>&1 | grep -i error"
```

**Fixes (in order):**
1. Restart: `ssh root@72.61.197.178 "docker restart velo-fibre-bot"`
2. Clear webhook: `curl "https://api.telegram.org/bot<TOKEN>/deleteWebhook?drop_pending_updates=true"`
3. Full redeploy: `ssh root@72.61.197.178 "cd /opt/boss && bash scripts/deploy_velo_fibre_bot.sh"`

### Issue: 409 Conflict Errors

**Cause:** Another instance polling the same bot token

**Fix:**
```bash
# Clear webhook and pending updates
curl "https://api.telegram.org/bot8506942640:AAEHqwM1A0NUruhY4koNjFxbsbNe_I1aSYo/deleteWebhook?drop_pending_updates=true"

# Restart bot
ssh root@72.61.197.178 "docker restart velo-fibre-bot"
```

### Issue: DR Validation Fails

**Symptoms:** All DR numbers rejected, "DR not found"

**Diagnosis:**
```bash
# Test Neon database connection
ssh root@72.61.197.178 "docker exec velo-fibre-bot python3 -c \"
import asyncpg
import asyncio
async def test():
    conn = await asyncpg.connect('postgresql://neondb_owner:npg_aRNLhZc1G2CD@ep-dry-night-a9qyh4sj-pooler.gwc.azure.neon.tech/neondb?sslmode=require')
    result = await conn.fetch('SELECT drop_number, project FROM valid_drop_numbers LIMIT 5')
    print(result)
    await conn.close()
asyncio.run(test())
\""
```

**Fixes:**
1. Check NEON_DATABASE_URL in `/opt/boss/infrastructure/.env`
2. Verify network connectivity to Neon
3. Check valid_drop_numbers table has data

### Issue: Serial Number Extraction Failing (Steps 8, 9)

**Cause:** Vision model not extracting serial numbers from photos

**Check:** Ensure prompts include "CRITICAL SERIAL NUMBER EXTRACTION" section

The vision prompt MUST include guidance for:
- ONT serials starting with ALCLB, HWTC, ZTE, FH
- Rejection of UPS serials starting with GU, GZ, GIZZU

### Issue: QA Shows Wrong Pass/Fail/Review Counts

**Symptoms:** Dashboard shows "0 passed, 0 failed, 7 review" when photos have actual scores

**Cause (Fixed in v1.2.19):** Code was checking `status` field (returns "completed") instead of `scores.overall`

**Verification:**
```bash
# Check QA results file
ssh root@72.61.197.178 "docker exec boss-vps-dr-photo-api-1 cat /app/data/dr_photos/DR1734990/qa_results.json | python3 -c \"import sys,json; d=json.load(sys.stdin); print(f'Status: {d.get(\\\"status\\\")}'); [print(f'{r.get(\\\"photo_type\\\")}: {r.get(\\\"scores\\\",{}).get(\\\"overall\\\",0)}') for r in d.get('results',[])]\""

# Test API endpoint (correct port is 8001)
curl "http://72.61.197.178:8001/api/qa/status/DR1734990?project=LAW"
```

**Expected Result After Fix:**
- Status: "failed" (not "needs_review")
- Summary: `{"passed_count": 0, "failed_count": 5, "needs_review_count": 2}`

### Issue: Dashboard Shows "No AI Analysis Available"

**Symptoms:** Each step shows "PENDING - No AI analysis available for this step"

**Cause (Fixed in v1.2.19):** Photo type mismatch - API returns `"wall"`, dashboard expects `"ph_wall"`

**Fix Applied:** Added normalization in `renderExistingQAResults()`:
```javascript
if (photoType && !photoType.startsWith('ph_')) {
    photoType = 'ph_' + photoType;
}
```

**Verification:**
```bash
# Check dashboard file has the fix
ssh root@72.61.197.178 "grep -A5 'Normalize: add ph_ prefix' /opt/boss/apps/dr-dashboard/index.html"
```

### Issue: Step 10 Rejecting Photos with UPS Present

**Cause:** UPS partially obscured or model too strict

**v1.1 Fix:** Added lenient rules:
- UPS can be partially behind ONT
- GIZZU brand UPS accepted
- Look for UPS LED indicators, power cables

### Issue: Menu Keyboard Disappeared

**Cause:** Bot restart without proper cleanup caused 409 conflicts

**Fix:**
```bash
# Clear webhook with drop_pending_updates
curl "https://api.telegram.org/bot8506942640:AAEHqwM1A0NUruhY4koNjFxbsbNe_I1aSYo/deleteWebhook?drop_pending_updates=true"

# Restart to re-register keyboard
ssh root@72.61.197.178 "docker restart velo-fibre-bot"
```

### Issue: Database Connection Failing

**Symptoms:** Logs show `"Temporary failure in name resolution"` or `"Failed to initialize database pool"`

**Common Causes:**
1. `boss-vps-postgres-1` container stopped
2. Wrong `POSTGRES_HOST` in .env (must be `postgres`, not `boss-postgres`)
3. Containers on different Docker networks

**Fix:**
```bash
# 1. Check if postgres is running
ssh root@72.61.197.178 "docker ps | grep boss-vps-postgres"

# 2. Start postgres if stopped
ssh root@72.61.197.178 "docker start boss-vps-postgres-1"

# 3. Verify POSTGRES_HOST is correct
ssh root@72.61.197.178 "grep POSTGRES_HOST /opt/boss/infrastructure/.env"
# Should show: POSTGRES_HOST=postgres

# 4. If wrong, fix it
ssh root@72.61.197.178 "sed -i 's/POSTGRES_HOST=boss-postgres/POSTGRES_HOST=postgres/' /opt/boss/infrastructure/.env"

# 5. Recreate container (restart alone won't pick up env changes!)
ssh root@72.61.197.178 "docker stop velo-fibre-bot && docker rm velo-fibre-bot"
ssh root@72.61.197.178 "docker run -d --name velo-fibre-bot --restart unless-stopped --network boss-vps-network --env-file /opt/boss/infrastructure/.env -v /opt/boss/data/dr_sessions:/app/data/dr_sessions -v /opt/boss/data/dr_photos:/app/data/dr_photos boss-velo-fibre-bot:latest"

# 6. Verify connection works
ssh root@72.61.197.178 "docker logs --tail 10 velo-fibre-bot 2>&1 | grep -E 'Database|pool'"
# Should show: "✅ Database connection pool initialized successfully"
```

**Note:** The disk-based JSON persistence continues to work as fallback if database fails.

---

## Database Schema

### VPS PostgreSQL (Session Persistence) - ✅ WORKING

**Container:** `boss-vps-postgres-1` (pgvector/pgvector:pg16)
**Network:** `boss-vps-network`
**Hostname:** `postgres` (DNS alias)

**CRITICAL:** The `POSTGRES_HOST` must be set to `postgres` (not `boss-postgres`). The container has DNS aliases `postgres` and `boss-vps-postgres-1`.

**Existing Tables:**
- `valid_drop_numbers` - **64,035 valid DRs** (synced from FibreFlow, ~0.24ms lookup)
- `dr_verification_sessions` - Session state and progress
- `dr_verification_steps` - Step-by-step results
- `dr_photo_downloads` - Photo metadata
- `dr_photo_submissions` - Submitted photos
- `dr_qa_verifications` - QA verification records

**Performance (v1.2.0+):** DR validation now uses VPS PostgreSQL (0.24ms avg) instead of Neon (50-150ms). This is **200-600x faster** and critical for 500-1000 DRs/day scale.

```sql
-- Example: dr_verification_sessions table
CREATE TABLE IF NOT EXISTS dr_verification_sessions (
    id SERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL,
    dr_number VARCHAR(50) NOT NULL,
    project VARCHAR(100),
    current_step INTEGER DEFAULT 1,
    step_attempts JSONB DEFAULT '{}',
    completed_steps JSONB DEFAULT '[]',
    serial_numbers JSONB DEFAULT '{}',
    status VARCHAR(20) DEFAULT 'in_progress',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

### Verify Database Connection
```bash
# Check postgres is running
ssh root@72.61.197.178 "docker ps | grep boss-vps-postgres"

# Test connection from bot container
ssh root@72.61.197.178 'docker exec velo-fibre-bot python3 -c "
import asyncio, asyncpg
async def test():
    conn = await asyncpg.connect(host=\"postgres\", port=5432, user=\"boss_admin\", password=\"boss_dev_password_2025\", database=\"boss_vps\")
    print(await conn.fetchval(\"SELECT version()\"))
    await conn.close()
asyncio.run(test())
"'
```

### Data Sync: FibreFlow → VPS PostgreSQL

The `valid_drop_numbers` table is synced from FibreFlow Neon to VPS PostgreSQL every 6 hours via `scripts/sync_ff_to_boss_incremental.py`.

**Sync Details:**
- **Source:** FibreFlow Neon (`ep-dry-night-a9qyh4sj-pooler.gwc.azure.neon.tech`)
- **Destination:** VPS PostgreSQL (local to bot)
- **Frequency:** Every 6 hours (or manual via `python scripts/sync_ff_to_boss_incremental.py`)
- **Records:** ~64,000 valid DR numbers across Lawley, Mohadin, Mamelodi projects

```sql
-- valid_drop_numbers table (VPS PostgreSQL)
CREATE TABLE IF NOT EXISTS valid_drop_numbers (
    id SERIAL PRIMARY KEY,
    drop_number VARCHAR(50) UNIQUE NOT NULL,
    project VARCHAR(100) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_valid_drop_numbers_drop ON valid_drop_numbers(drop_number);
```

**Manual Sync:**
```bash
# Run sync from local machine
python scripts/sync_ff_to_boss_incremental.py --table valid_drop_numbers -v
```

---

## Environment Variables

Required in `/opt/boss/infrastructure/.env`:

```bash
# Telegram
TELEGRAM_BOT_TOKEN=8506942640:AAEHqwM1A0NUruhY4koNjFxbsbNe_I1aSYo
TELEGRAM_USER_ID=331729090

# VPS PostgreSQL (session persistence) - MUST use 'postgres' hostname
POSTGRES_HOST=postgres
POSTGRES_PORT=5432
POSTGRES_USER=boss_admin
POSTGRES_PASSWORD=boss_dev_password_2025
POSTGRES_DB=boss_vps

# Neon PostgreSQL (DR validation)
NEON_DATABASE_URL=postgresql://neondb_owner:npg_aRNLhZc1G2CD@ep-dry-night-a9qyh4sj-pooler.gwc.azure.neon.tech/neondb?sslmode=require&channel_binding=require

# Vision Agent (cascade: Gemini → OpenAI → Claude Vision Agent)
GEMINI_API_KEY=<your-gemini-key>
OPENAI_API_KEY=<your-openai-key>
CLAUDE_VISION_URL=http://localhost:8092
VISION_ENDPOINT=http://localhost:1234
```

---

## Vision Model Cascade

The bot uses a cascade approach for photo evaluation:

1. **Gemini Vision API** (Primary) - Fast, reliable
2. **OpenAI Vision API** (Secondary) - GPT-4o fallback
3. **Claude Vision Agent** (Tertiary) - Local fallback

---

## Test Commands

### Telegram Commands
```
/start              - Welcome message + keyboard
/help               - Show help guide
/dr 1729500         - Start Lawley project DR
/dr test001         - Start test DR (bypasses validation)
/dr status          - Check current session status
/dr skip            - Skip current step (uses strike)
/dr back            - Go back to previous step
/dr end             - End current session
/dr resume <number> - Resume previous session
/dr list            - List all your sessions
/address <address>  - Manual address entry (Step 1 fallback)
```

### Keyboard Buttons
```
🆕 New DR           - Prompt for DR number
📊 Status           - Show session status
❓ Help             - Show help
📋 Sessions         - List recent sessions
⏭️ Skip             - Skip current step
⬅️ Back             - Go back to previous step
❌ End              - End session
```

---

## Data Persistence

### Session Storage

DR verification sessions are persisted to disk as JSON files, allowing:
- **Resume on bot restart** - All in-progress sessions automatically restored
- **Resume by user** - `/dr resume <number>` command
- **Progress tracking** - Current step, attempts, results all preserved

**Location:** `/opt/boss/data/dr_sessions/`

**Filename pattern:** `{DR_NUMBER}_{CHAT_ID}.json`

**Example session file:** `DR1856823_331729090.json`
```json
{
  "dr_number": "DR1856823",
  "project": "Mohadin",
  "chat_id": "331729090",
  "current_step": 5,
  "step_attempts": {"1": 1, "2": 2, "3": 1, "4": 1},
  "step_results": {"1": "pass", "2": "partial", "3": "pass", "4": "pass"},
  "started_at": "2025-12-10T09:13:20.782718",
  "last_activity": "2025-12-10T09:14:00.443550",
  "auto_advanced_steps": [],
  "location_verified": true,
  "expected_latitude": -28.647942049,
  "expected_longitude": 24.587548659
}
```

### Photo Storage

Photos are saved locally in a hierarchical folder structure:

**Location:** `/opt/boss/data/dr_photos/`

**Structure:**
```
data/dr_photos/
├── Lawley/
│   ├── DR1729500/
│   │   ├── step1_house_20251210_091320.jpg
│   │   ├── step2a_pole_20251210_091445.jpg
│   │   └── ...
│   └── DR1729501/
├── Mohadin/
│   ├── DR1855533/
│   │   └── ...
│   └── DR1857743/
├── Mamelodi/
└── Test/
```

**Filename pattern:** `step{N}_{step_name}_{serial}_{timestamp}.jpg`

### Session Lifecycle

```
Start DR (/dr 1729500)
    ↓
Create session file
    ↓
Save after each step completion
    ↓
On bot restart: Load all sessions
    ↓
On /dr resume: Restore specific session
    ↓
On completion: Keep file for audit trail
```

### Docker Volume Mounts

The bot container mounts these volumes for persistence:
```bash
-v /opt/boss/data/dr_sessions:/app/data/dr_sessions
-v /opt/boss/data/dr_photos:/app/data/dr_photos
```

### Check Session Status
```bash
# List all sessions
ssh root@72.61.197.178 "ls -la /opt/boss/data/dr_sessions/"

# View specific session
ssh root@72.61.197.178 "cat /opt/boss/data/dr_sessions/DR1856823_331729090.json | python3 -m json.tool"

# Count sessions by project
ssh root@72.61.197.178 "grep -l 'Mohadin' /opt/boss/data/dr_sessions/*.json | wc -l"
```

---

## SharePoint Sync

### Overview

DR photos are automatically synced to SharePoint for backup and team access.

**Target folder:** `https://blitzfibre.sharepoint.com/:f:/s/Velocity_Manco/IgBo9K7bs90BR780pi9bvc8IASKiojMpIYqoaIerTsEKvhY`

**SharePoint path:** `Service Delivery/Photos Telegram/DR Verification/{Project}/{DR}/`

### Sync Script

**File:** `scripts/sync_dr_photos_to_sharepoint.py`

**Features:**
- MS Graph API with client credentials OAuth2
- Incremental sync (tracks synced files via hash)
- Creates folder structure automatically
- State file tracks what's been uploaded

### Manual Sync
```bash
# Run sync manually
ssh root@72.61.197.178 "cd /opt/boss && python3 scripts/sync_dr_photos_to_sharepoint.py"

# Check sync state
ssh root@72.61.197.178 "cat /opt/boss/data/dr_photos/.sharepoint_sync_state.json | python3 -m json.tool"
```

### Cron Job (Hourly Sync)

**Schedule:** Every hour at minute 0

**Cron entry:**
```bash
0 * * * * cd /opt/boss && /usr/bin/python3 scripts/sync_dr_photos_to_sharepoint.py >> /var/log/boss/sharepoint_photo_sync.log 2>&1
```

**Check cron job:**
```bash
ssh root@72.61.197.178 "crontab -l | grep sharepoint"
```

**View sync logs:**
```bash
ssh root@72.61.197.178 "tail -50 /var/log/boss/sharepoint_photo_sync.log"
```

### Environment Variables

Required in `/opt/boss/infrastructure/.env`:
```bash
# MS Graph API credentials (for SharePoint sync)
MS_GRAPH_TENANT_ID=f22e6344-a35d-43b0-ad8c-a247f513c1ee
MS_GRAPH_CLIENT_ID=<app-client-id>
MS_GRAPH_CLIENT_SECRET=<app-client-secret>
```

### Sync State File

**Location:** `/opt/boss/data/dr_photos/.sharepoint_sync_state.json`

**Contents:**
```json
{
  "synced_files": [
    "Mohadin/DR1855533/DR1855533_ph_after_3850420.jpg:abc123hash",
    "Mohadin/DR1855533/DR1855533_ph_conn1_3850447.jpg:def456hash"
  ],
  "last_sync": "2025-12-10T09:32:47.123456",
  "total_synced": 45
}
```

### Troubleshooting Sync

**Sync not running:**
```bash
# Check if cron daemon running
ssh root@72.61.197.178 "systemctl status cron"

# Test MS Graph authentication
ssh root@72.61.197.178 "cd /opt/boss && python3 -c \"
from scripts.sync_dr_photos_to_sharepoint import SharePointSyncer
import asyncio
syncer = SharePointSyncer()
asyncio.run(syncer.sync_all())
\""
```

**Reset sync state (re-upload all):**
```bash
ssh root@72.61.197.178 "rm /opt/boss/data/dr_photos/.sharepoint_sync_state.json"
```

---

## Version History

### v1.2.21 (Current) - 2025-12-14
- **Multi-User Chat Routing Fix:** Critical bug fix for multi-user support
  - **Root Cause:** All `send_message()` calls were missing the `chat_id` parameter
  - When `chat_id` not passed, it defaulted to `self.user_id` (admin's Telegram ID)
  - This caused ALL bot responses to go to admin instead of the actual sender
  - **Symptom:** Other users type `/start`, see no response; admin sees their messages in his chat
- **Files Fixed:**
  - `scripts/start_velo_fibre_bot_standalone.py` - 18 locations fixed:
    - `_handle_message()`: Extract chat_id, pass to text_handler
    - `_handle_photo_message()`: Extract chat_id, pass to all send_message calls
    - `_handle_location_message()`: Extract chat_id, pass to all send_message calls
    - `_handle_callback_query()`: Pass chat_id to all send_message calls
    - `_handle_start()`: Accept and use chat_id parameter
    - `_handle_help()`: Accept and use chat_id parameter
    - Error handler: Extract chat_id from update, pass to error message
    - Keyboard button handlers: Pass chat_id to responses
  - `services/remote_gateway/dr_qa_bot.py` - 2 locations fixed:
    - `handle_dr_command()`: Line 5668 now passes `chat_id=chat_id`
    - `handle_address_command()`: Line 5677 now passes `chat_id=chat_id`
- **Pattern Applied:**
  ```python
  # Before (broken):
  await self.send_message(response)

  # After (fixed):
  chat_id = str(message.get("chat", {}).get("id", ""))
  await self.send_message(response, chat_id=chat_id)
  ```
- **Result:** Bot now correctly routes all responses to the user who sent the message

### v1.2.20 - 2025-12-13
- **Step-Specific AI Prompts Fix:** Complete rewrite of `_get_evaluation_prompt()` method
  - **Root Cause:** Generic "fiber optic installation" prompt was wrong for non-installation photos
  - **Example Bug:** Step 1 (House Photo) was being evaluated for "cable routing, connections, terminations" when it should just check if the house/property is visible
- **Step 1 (Property Photo):** Now correctly checks for house visibility, address visible, good framing - NOT installation quality
- **Step 2 (Cable Route):** Fixed ph_cbl_r and ph_pole prompts for aerial cable documentation
- **Step 3 (Cable Entry Outside):** Fixed ph_hm_ln - now correctly checks EXTERIOR view of cable entry
- **Step 4 (Cable Entry Inside):** Fixed ph_hm_en - now correctly checks INTERIOR view of cable entry
- **Step 5-11:** All prompts now match SKILL.md requirements exactly
- **Extended Photo Type Support:** Added fallback prompts for all photo type variations:
  - ph_hh1, ph_hh2, ph_ont, ph_ont_back, ph_entry_out, ph_entry_in
  - ph_cbl, ph_powm, ph_power, ph_barcode, ph_label, ph_final, ph_led, ph_ont_led
- **Photo Type Mapping Fix:** Corrected swapped ph_hm_ln (Step 3) and ph_hm_en (Step 4) assignments
- **API File:** `dr_photo_api.py` - `_get_evaluation_prompt()` method completely rewritten

### v1.2.19 - 2025-12-13
- **QA Stats Classification Fix:** QA results now correctly classified by score thresholds
  - Score ≥80 → PASS (green)
  - Score 50-79 → NEEDS REVIEW (yellow)
  - Score <50 → FAIL (red)
- **Root Cause Fixed:** `run_qa_evaluation_task()` was checking `status` field (returns "completed") instead of `overall_score`
- **Dashboard Photo Type Fix:** Added `ph_` prefix normalization for photo type mapping
  - API returns `photo_type: "wall"` but dashboard `PHOTO_TYPE_TO_STEP` expects `"ph_wall"`
  - Now auto-normalizes in `renderExistingQAResults()`
- **In-Memory Job Recalculation:** QA status endpoint now recalculates from scores for live jobs
- **Helper Functions Added:**
  - `_classify_qa_result(result)` - Classifies single result by score threshold
  - `_recalculate_qa_summary(results)` - Recalculates passed/failed/review counts from scores
- **DR Photo API Port:** Confirmed running on port 8001 (not 8100)

### v1.2.18 - 2025-12-11
- **Step 11 Light Counting Fix:** Improved prompt to accurately count only ILLUMINATED lights
- Nokia ONT has 7 indicator POSITIONS (POWER, LINK, LAN, WPS, 2.4GHz, 5GHz, INTERNET)
- AI now correctly counts only lights that are glowing/lit, not all positions
- Expected response format: "4 lights are ON: POWER, LINK, 2.4GHz, 5GHz"
- Pass/Fail criteria: 4+ lights illuminated = PASS, fewer than 4 = FAIL
- **Drop Number Validation API v1.0:** REST API deployed on port 8090 for DR lookups
- **FibreFlow Sync Fix:** 64,040 valid DRs now synced to VPS PostgreSQL
- **Database Credentials Fix:** Corrected POSTGRES_HOST and POSTGRES_PASSWORD in .env

### v1.2.17
- **Step 11 Session Undefined Fix:** Fixed `NameError: name 'session' is not defined` in evaluation
- Added `project` and `dr_number` parameters through entire evaluation chain
- `_evaluate_photo()`, `_evaluate_with_gemini()`, `_evaluate_with_openai()`, `_evaluate_with_lmstudio()` updated
- Step 11 DR label verification now works correctly for both test and real projects

### v1.2.16
- **Session Resume for Incomplete DRs:** Completed sessions with skipped/failed steps can now be resumed
- Checks `/completed/` folder and moves session back to active if incomplete steps exist
- **Passed Steps Locked:** Already-verified steps cannot be re-submitted
- Photo upload shows "🔒 Step X Already Passed" if attempting to re-upload to passed step
- **Smart Step Navigation:** `_advance_to_next_step()` skips over already-passed steps automatically
- `/dr back` only navigates to incomplete steps (passed steps are locked)
- `/dr skip` jumps to next incomplete step, not just sequential
- **Session Resume Message:** Shows clear breakdown of incomplete steps needing photos
- **Helper Methods Added:**
  - `_get_incomplete_steps(session)` - Returns list of steps not yet passed
  - `_build_resume_message(session, incomplete_steps)` - Builds detailed resume UI

### v1.2.15
- **Step 11 DR Label Verification:** AI extracts DR number from label and compares to session DR
- **Project-aware blocking:** DR mismatch REJECTS for real projects (Lawley, Mohadin, Mamelodi)
- **Test mode exception:** DR mismatch only documented (not blocking) for Test project
- **Enhanced Completion Summary:** Shows detailed step-by-step results after all 11 steps
- Shows serial numbers from Steps 8 & 9, DR label match status with ✓ or ⚠️
- Shows elapsed time for entire submission
- DR label note prominently displayed (Match! or Mismatch warning)
- JSON response fields added: `dr_number_on_label`, `dr_mismatch`

### v1.2.14
- **Step Progress Summary:** Added visual progress display when navigating steps
- Shows ✅ Passed / ⏭️ Skipped / 📍 Current / ⬜ Pending for each step
- **`/dr back`:** Now shows detailed progress summary with completion status
- **`/dr skip`:** Now shows progress summary after skipping to next step
- **`/dr status`:** Enhanced with detailed per-step progress summary
- Helper method `_get_progress_summary()` added at line 2233
- Used in: status command (line 2065), back (line 2219), skip/advance (line 5111)

### v1.2.13
- **Python Bug Fix in Contradiction Check:** Lines 4275 and 4279 had Python logic error
- `"cable entry point" and "not"` evaluated to just `"not"` due to Python string truthiness
- `"required element" and "not"` also evaluated to just `"not"`
- This caused ANY response containing "not" (like "is **not** a UPS") to trigger rejection
- **FIX:** Changed to proper phrases: `"cable entry point is not visible"`, `"required element is not"`
- Example rejected incorrectly: "barcode label clearly visible... is not a UPS/battery backup" → fixed

### v1.2.12
- **Session Persistence Fix:** Sessions now persist when users switch between DRs
- **Root Cause:** Sessions dictionary keyed by `chat_id` meant only ONE session per user in memory
- When user switched DRs (e.g., started DRTEST12345 then returned to DRTEST22334455), old session was lost from memory
- **FIX:** Before starting fresh session, bot now checks for saved session FILE on disk
- If session file exists, it reloads the session and shows "📂 Session Resumed" message
- Prevents "🆕 FRESH SUBMISSION" when user had previous progress on a DR
- Code change: Added disk session check at lines 1039-1085 after in-memory check

### v1.2.11
- **Location Stage Separation:** Location verification is now clearly separate from Step 1 (first photo)
- **Test DR Skip:** Test DRs (DRTEST*) can now skip Location Stage with `/dr skip`
- **UI Messages:** Updated all messages to say "Location Stage" instead of "Step 1" for GPS/address
- **Manual Address Fix:** Manual address entry now properly clears `waiting_for_location` flag
- Workflow: Location Stage → Step 1 (House Photo) → Steps 2-11

### v1.2.10
- **Step 10 Generic Prompt Fix:** Added explicit exception to generic prompt rule at line 3924
- Generic rule at line 3921 said "If you say ANY required element is 'not visible'... MUST set accepted=false"
- This was causing AI to return `accepted=false` BEFORE the post-processing contradiction check could help
- **FIX:** Added `**EXCEPTION FOR STEP 10**: drop_label is NOT a required element - you can set accepted=true even if drop_label_visible=false`
- This tells the AI at prompt level (before response) that Step 10 drop_label is documentation only

### v1.2.9
- **Step 10 Context Window Fix:** Changed contradiction check to look BEFORE phrase only (the subject)
- Previous: `response_text[phrase_idx-50:phrase_idx+len(phrase)+10]` → included text after phrase
- Fixed: `response_text[max(0, phrase_idx-30):phrase_idx]` → only looks at 30 chars before phrase
- Prevents "Cable management" from next sentence triggering false positives
- Example: "Drop label is not visible. Cable management is functional." → "cable" no longer in context

### v1.2.8
- **Step 10 Requirements Finalized:** Drop label DOCUMENTED but NOT a failing condition
- User clarification: "we can check if the label is there, but it should not be a failing aspect"
- Step 10 now checks ONLY: ONT (required), GIZZU (required), Cable management (required)
- Drop label: Reported in response (`drop_label_visible=true/false`) but never causes rejection
- User: "take the label requirement out for step 10. we check it in step 11 again"

### v1.2.7
- **Step 10 Strict Mode:** Made ALL 4 elements required (per initial user feedback)
- This was later superseded by v1.2.8 after user clarified drop label should NOT be a failing aspect

### v1.2.6
- **Step 10 Skip Logic:** Skip contradiction check if ONT+GIZZU both confirmed
- Intermediate version, superseded by v1.2.7/v1.2.8

### v1.2.5
- **Context-Aware Check:** Attempted context-aware exception logic
- Had syntax error initially, fixed same day
- Superseded by v1.2.8/v1.2.9 with cleaner approach

### v1.2.4
- **Step 10 GIZZU Fix:** Removed "gizzu" from device contradiction keywords for Steps 9, 10, 11
- GIZZU mentions are EXPECTED in Steps 9-11 (UPS serial, Final Installation, Green Lights)
- "gizzu" keyword only triggers rejection for Step 8 (ONT Serial) where it's the wrong device
- Fixes false "incorrect device type" rejections when AI correctly identifies GIZZU

### v1.2.3
- **Step 10 Fix:** Drop label no longer causes false rejections
- Added exception in contradiction check: `drop_label_visible=false` is allowed for Step 10
- Updated Step 10 prompt to clarify drop_label goes in `fibertime_notes`, not `issues`
- Step 10 is a WIDE SHOT - drop label may be small/distant, which is expected and acceptable
- Only REQUIRED elements (ONT, GIZZU, cables) can cause rejection

### v1.2.2
- **UX Improvement:** Step prompts now clearly show "➡️ Next Step" after photo approval
- Changed `📸 *Step {n}/11:*` to `📸 ➡️ *Next Step {n}/11:*` when advancing after successful photo
- Makes it clear to technicians what step they should submit next

### v1.2.1
- **DR Validation Consolidation:** Migrated `valid_drop_numbers` from Neon to VPS PostgreSQL
- **Performance:** DR validation now 200-600x faster (0.24ms avg vs 50-150ms Neon)
- Updated `_validate_dr()` to use `self.db_pool` instead of separate Neon connection
- Updated sync script to sync `valid_drop_numbers` to VPS PostgreSQL
- Ready for 500-1000 DRs/day scale (saves ~40 min daily latency vs Neon)

### v1.2.0
- Added comprehensive data persistence system (JSON files on disk)
- Added SharePoint sync for DR photos with hourly cron job
- Session persistence: `data/dr_sessions/{DR}_{chat_id}.json`
- Photo storage: `data/dr_photos/{Project}/{DR}/`
- Auto-resume on bot restart
- MS Graph API integration for SharePoint file upload

### v1.1.9
- Added `/dr back` command to go back to previous step
- Added ⬅️ Back keyboard button
- Fixed Step 10 GIZZU recognition - GIZZU IS the UPS (Mini DC UPS + Router combo)
- Updated validation rules to accept GIZZU as UPS device
- Updated deployment docs (Docker image rebuild required for code changes)

### v1.1.8
- Complete element detection for multi-photo steps
- Production hardening with health checks
- Session persistence and progress tracking

### v1.1 Changes
1. Fixed Step 8 serial number extraction (added ONT vs UPS validation)
2. Fixed Step 10 UPS photo rejection (lenient visibility rules)
3. Enhanced session completion messages
4. Fixed symlink handling in Docker
5. Fixed 409 conflict / menu keyboard issues
6. Added Step 11 DR sticker verification

### v1.0
- Initial 11-step workflow
- AI-powered photo verification
- 3-strike system
- Test DR routing

---

## When to Activate This Skill

Activate this skill when:
- Bot not responding to commands
- DR validation issues
- Photo verification problems (specific step failing)
- Deployment or restart needed
- Troubleshooting any Velo Fibre Bot issue
- Understanding what a specific step requires
- Checking why a photo was rejected
- Understanding the multi-photo step logic
- Session/database status issues

---

## Key Files for Code Changes

When modifying the bot:

| Change Type | File |
|------------|------|
| Step definitions/validation | `services/remote_gateway/dr_qa_bot.py:99-239` (VERIFICATION_STEPS) |
| Vision prompts | `services/remote_gateway/dr_qa_bot.py:3394-3833` (_build_evaluation_prompt) |
| Command handlers | `services/remote_gateway/dr_qa_bot.py:930-990` (handle_dr_command) |
| Back/Skip methods | `services/remote_gateway/dr_qa_bot.py:2047-2150` (_skip_current_step, _go_back_step) |
| Session persistence | `services/remote_gateway/dr_qa_bot.py:5074-5134` (_save_step_photo, _save_session) |
| Telegram handling + keyboard | `scripts/start_velo_fibre_bot_standalone.py:107-130` (keyboard), `:283-290` (button_map) |
| SharePoint sync | `scripts/sync_dr_photos_to_sharepoint.py` |
| Docker image | `infrastructure/Dockerfile.velo-fibre-bot` |

**DR Photo API & Dashboard:**

| Change Type | File |
|------------|------|
| QA evaluation endpoint | `api/dr_photo_api.py` - `run_qa_evaluation_task()` |
| QA status endpoint | `api/dr_photo_api.py` - `get_qa_status()` |
| QA score classification | `api/dr_photo_api.py` - `_classify_qa_result()`, `_recalculate_qa_summary()` |
| Dashboard UI | `apps/dr-dashboard/index.html` |
| Dashboard photo type mapping | `apps/dr-dashboard/index.html` - `PHOTO_TYPE_TO_STEP`, `renderExistingQAResults()` |
| Session endpoints | `api/dr_photo_api.py` - `/api/sessions`, `/api/sessions/{dr_number}` |
| Dashboard WebSocket | `api/dr_photo_api.py` - `dashboard_websocket()`, `broadcast_dashboard_update()` |
