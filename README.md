# Velo QA Bot - Telegram Photo Verification System

A Telegram-based quality assurance bot for fiber network installation photo verification. Features AI-powered image analysis, GPS verification, and an 11-step guided workflow.

## Overview

The Velo QA Bot guides field technicians through a standardized photo documentation process for fiber drop installations. Each photo is evaluated by AI vision models for quality and compliance.

## Features

- **11-Step Verification Workflow** - Guided photo capture for complete documentation
- **AI-Powered Analysis** - Multi-model cascade (Gemini, OpenAI, Claude) for photo evaluation
- **GPS Verification** - Location validation against project boundaries
- **Real-time Feedback** - Instant QA scoring and suggestions
- **Session Management** - Track progress across multiple DR submissions
- **Offline Queue** - Handle intermittent connectivity

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│              TELEGRAM BOT INTERFACE                      │
│         (start_velo_fibre_bot_standalone.py)            │
└─────────────────────────┬───────────────────────────────┘
                          │
            ┌─────────────▼─────────────┐
            │       DR QA BOT           │
            │     (dr_qa_bot.py)        │
            │   - Session Management    │
            │   - Step Logic            │
            │   - Validation Rules      │
            └─────────────┬─────────────┘
                          │
       ┌──────────────────┼──────────────────┐
       │                  │                  │
┌──────▼──────┐   ┌──────▼──────┐   ┌──────▼──────┐
│ DR Photo API │   │ Validation  │   │    AI       │
│  (Port 8001) │   │    API      │   │  Vision     │
│              │   │ (Port 8090) │   │  Pipeline   │
└──────────────┘   └─────────────┘   └─────────────┘
```

## Verification Steps

| Step | Name | Required Photos | Validation |
|------|------|-----------------|------------|
| 1 | DR Number | 0 | Format validation |
| 2 | Trench | 1+ | Depth, width verification |
| 3 | Conduit in Trench | 1+ | Orange conduit visible |
| 4 | Warning Tape | 1+ | Yellow tape placement |
| 5 | Backfill | 1+ | Proper coverage |
| 6 | Surface Box | 1+ | Box installation |
| 7 | Lid Placement | 1+ | Secure lid |
| 8 | Duct Entry | 1+ | Entry point quality |
| 9 | Splice | 1+ | Fiber splice quality |
| 10 | Coiling | 1+ | Fiber coiling |
| 11 | GPS | 0 | Location coordinates |

## Directory Structure

```
Telegram-Velo-QA-Bot/
├── src/
│   ├── start_velo_fibre_bot_standalone.py  # Main bot entry point
│   └── dr_qa_bot.py                        # Core QA logic
├── api/
│   ├── dr_photos/                          # Photo evaluation API
│   └── dr_dashboard/                       # Dashboard API
├── agents/
│   └── dr_photo_verification_agent.py      # AI verification agent
├── scripts/
│   ├── deploy_velo_fibre_bot.sh           # Deployment script
│   ├── healthcheck_velo_fibre_bot.py      # Health monitoring
│   └── validate_velo_fibre_config.py      # Config validation
├── infrastructure/
│   ├── Dockerfile.velo-fibre-bot          # Docker image
│   ├── docker-compose.velo-fibre-bot.yml  # Compose config
│   └── requirements-velo-fibre-bot.txt    # Python dependencies
└── docs/
    ├── VELO_FIBRE_BOT_OPERATIONS.md       # Operations guide
    ├── VELO_FIBRE_BOT_QUICK_REFERENCE.md  # Quick reference
    └── SKILL_REFERENCE.md                  # Complete skill documentation
```

## Quick Start

### Prerequisites

- Python 3.10+
- Telegram Bot Token (from @BotFather)
- PostgreSQL database
- API keys for AI models (Gemini, OpenAI, or Anthropic)

### Installation

1. Clone the repository:
```bash
git clone https://github.com/VeloF2025/Telegram-Velo-QA-Bot.git
cd Telegram-Velo-QA-Bot
```

2. Install dependencies:
```bash
pip install -r infrastructure/requirements-velo-fibre-bot.txt
```

3. Configure environment:
```bash
cp .env.example .env
# Edit .env with your credentials
```

4. Run the bot:
```bash
python src/start_velo_fibre_bot_standalone.py
```

### Docker Deployment

```bash
cd infrastructure
docker-compose -f docker-compose.velo-fibre-bot.yml up -d
```

## Configuration

See `.env.example` for all configuration options:

| Variable | Description | Required |
|----------|-------------|----------|
| `TELEGRAM_BOT_TOKEN` | Bot token from @BotFather | Yes |
| `DATABASE_URL` | PostgreSQL connection string | Yes |
| `GEMINI_API_KEY` | Google Gemini API key | Yes |
| `OPENAI_API_KEY` | OpenAI API key | Optional |
| `ANTHROPIC_API_KEY` | Anthropic API key | Optional |

## QA Scoring

Photos are evaluated on a 0-100 scale:

| Score | Status | Action |
|-------|--------|--------|
| 80-100 | **Pass** | Photo accepted |
| 50-79 | **Warning** | Suggestions provided |
| 0-49 | **Fail** | Retake required |

## API Endpoints

### DR Photo API (Port 8001)

- `POST /api/dr-photos/evaluate` - Submit photo for AI evaluation
- `GET /api/dr-photos/{dr_number}` - Get photos for DR
- `GET /api/dr-photos/session/{session_id}` - Get session photos

### Dashboard API (Port 8090)

- `GET /api/dashboard/stats` - QA statistics
- `GET /api/dashboard/sessions` - Active sessions
- `GET /api/dashboard/drops/{dr_number}` - DR details

## Documentation

- [Operations Guide](docs/VELO_FIBRE_BOT_OPERATIONS.md)
- [Quick Reference](docs/VELO_FIBRE_BOT_QUICK_REFERENCE.md)
- [Mobile App Recommendation](docs/VELO_QA_BOT_MOBILE_APP_RECOMMENDATION.md)
- [Complete Skill Reference](docs/SKILL_REFERENCE.md)

## Mobile App Development

For converting this Telegram bot to native Android/iOS apps, see:
[Mobile App Recommendation](docs/VELO_QA_BOT_MOBILE_APP_RECOMMENDATION.md)

## License

MIT License - see [LICENSE](LICENSE) for details.

## Support

For issues or questions, contact the development team or open a GitHub issue.
