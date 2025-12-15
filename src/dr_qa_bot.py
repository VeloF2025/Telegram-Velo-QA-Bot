"""
DR QA Bot - Telegram Photo Verification Handler

Handles incoming photos from field technicians via Telegram for
AI-powered verification using Gemma 3 4B Vision via LM Studio.

Features:
- /dr <number> - Start verification session for DR
- Photo submission - Submit photos for current step
- 3-strike system - Auto-advance after 3 failed attempts
- Training data collection - Save photos and labels for retraining

Phase: Telegram Drop QA Bot Implementation
"""

import os
import sys
import asyncio
import base64
import tempfile
import json
from pathlib import Path
from typing import Optional, Dict, Any, List, Union
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta

import httpx
from io import BytesIO
from loguru import logger

try:
    from PIL import Image
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

try:
    import asyncpg
    ASYNCPG_AVAILABLE = True
except ImportError:
    ASYNCPG_AVAILABLE = False

# Add project root to path
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

from dotenv import load_dotenv
load_dotenv(project_root / ".env", override=False)

# Import 1Map client for DR location verification
from lib.integrations.onemap_client import OneMapClient, DRRecord

# Warn if asyncpg not available
if not ASYNCPG_AVAILABLE:
    logger.warning("asyncpg not available - serial number storage disabled")

# Image processing constants
MAX_IMAGE_SIZE = 384  # Max dimension for vision model
JPEG_QUALITY = 85


def resize_image_for_vision(image_data: bytes, max_size: int = MAX_IMAGE_SIZE) -> bytes:
    """Resize image to max dimension for faster vision processing."""
    if not PIL_AVAILABLE:
        logger.warning('PIL not available - sending full-size image')
        return image_data
    
    try:
        img = Image.open(BytesIO(image_data))
        
        # Convert RGBA to RGB if needed (for JPEG)
        if img.mode == 'RGBA':
            background = Image.new('RGB', img.size, (255, 255, 255))
            background.paste(img, mask=img.split()[3])
            img = background
        elif img.mode != 'RGB':
            img = img.convert('RGB')
        
        # Calculate resize ratio
        ratio = min(max_size / img.width, max_size / img.height)
        if ratio < 1:  # Only resize if larger than max
            new_size = (int(img.width * ratio), int(img.height * ratio))
            img = img.resize(new_size, Image.LANCZOS)
            logger.debug(f'Resized image from original to {new_size}')
        
        # Save to buffer
        buffer = BytesIO()
        img.save(buffer, format='JPEG', quality=JPEG_QUALITY)
        return buffer.getvalue()
    except Exception as e:
        logger.warning(f'Image resize failed: {e} - using original')
        return image_data


# ============================================================================
# VERIFICATION STEPS CONFIGURATION
# ============================================================================

VERIFICATION_STEPS = {
    1: {
        "name": "House Photo",
        "description": "Clear photo of the house exterior for property identification",
        "instructions": "📋 **Instructions:**\n• Stand back to capture the full house front\n• Show clear view of the property exterior\n• Take photo in good lighting for best clarity\n• Include street number if visible, or gate/unit number\n• Any identifying features help (fence, gate, unique characteristics)",
        "keywords": ["house", "building", "exterior", "property"],
        "critical": False
    },
    2: {
        "name": "Cable from Pole",
        "description": "Multi-photo verification: pole → dome joint → cable run → connection",
        "instructions": "📋 **Multi-Photo Step:**\nThis step may require 2-3 photos to capture all required elements:\n• **2A**: Pole + Dome Joint on pole\n• **2B**: Cable running to house + Connection point\n• **2C**: Any missing elements (if needed)\n\nSubmit your first photo showing as many elements as possible.",
        "keywords": ["cable", "pole", "fiber", "aerial", "drop", "dome", "joint"],
        "critical": False,
        "multi_photo": True,
        "sub_steps": {
            "A": {
                "name": "Pole + Dome Joint",
                "required_elements": ["pole", "dome_joint"],
                "description": "Photo showing telephone/utility pole with dome joint clearly visible",
                "prompt_instructions": "Show the telephone/utility pole with the dome joint (fiber splice enclosure) clearly visible on the pole. Both elements must be in the photo.",
                "success_criteria": "Pole is clearly visible AND dome joint/splice enclosure is visible on or near the pole"
            },
            "B": {
                "name": "Cable Run + Connection",
                "required_elements": ["cable_run", "connection_point"],
                "description": "Photo showing fiber cable running from pole to house and connection point",
                "prompt_instructions": "Show the fiber cable running from the pole area to the house, and the point where it connects to the house (entry point, bracket, or wall attachment).",
                "success_criteria": "Cable path from pole direction to house is visible AND connection/entry point to house is visible"
            },
            "C": {
                "name": "Missing Elements",
                "required_elements": [],  # Flexible - any missing elements
                "description": "Photo showing any elements not captured in previous sub-steps",
                "prompt_instructions": "Capture any elements that were missing from previous photos: pole, dome joint, cable run, or connection point.",
                "success_criteria": "At least one previously missing element is now visible"
            }
        },
        "all_required_elements": ["pole", "dome_joint", "cable_run", "connection_point"]
    },
    3: {
        "name": "Cable Entry Outside",
        "description": "Photo of fiber cable entry point on exterior wall",
        "instructions": "📋 **Instructions:**\n• ⚠️ **CRITICAL**: Must clearly show WHERE cable enters the building wall\n• Get CLOSE to the cable entry point (not distant wall shot)\n• Show the entry point hardware/conduit/grommet clearly visible\n• Frame the shot so entry point is the main focus\n• Include cable running from drop to entry point\n• Ensure cable is properly secured and protected\n• Capture any weatherproofing or sealing\n\n❌ **Common Mistake**: Taking photo of exterior wall WITHOUT showing where cable enters",
        "keywords": ["cable", "entry", "outside", "wall", "conduit", "entry point"],
        "critical": True
    },
    4: {
        "name": "Cable Entry Inside",
        "description": "Multi-photo verification: entry point → cable routing → planned ONT mounting area",
        "instructions": "📋 **Multi-Photo Step:**\nThis step may require 2 photos to capture all required elements:\n• **4A**: Cable entry point from inside (where it comes through wall)\n• **4B**: Cable routing to planned ONT mounting area (if not visible in 4A)\n\nSubmit your first photo showing as many elements as possible.\n\n**Note:** ONT not yet installed at this step - show where it will be mounted.",
        "keywords": ["cable", "entry", "inside", "wall", "routing", "ont"],
        "critical": False,
        "multi_photo": True,
        "sub_steps": {
            "A": {
                "name": "Cable Entry Point Inside",
                "required_elements": ["cable_entry_inside", "cable_routing"],
                "description": "Photo showing where cable enters from inside and routing toward where ONT will be installed",
                "prompt_instructions": "Show where the fiber cable comes through the wall from inside the building. Ideally also show how the cable is routed from this entry point toward where the ONT will be installed.",
                "success_criteria": "Cable entry point through wall/ceiling is clearly visible AND cable routing path toward planned ONT mounting area is visible"
            },
            "B": {
                "name": "Cable Routing to Planned ONT Location",
                "required_elements": ["cable_routing", "ont_location"],
                "description": "Photo showing cable routing from entry point to where ONT will be installed",
                "prompt_instructions": "Show the full cable routing path from the entry point to where the ONT will be installed. The wall area/mounting location should be visible.",
                "success_criteria": "Cable routing path is clearly visible AND planned ONT mounting area is visible"
            }
        },
        "all_required_elements": ["cable_entry_inside", "cable_routing", "ont_location"]
    },
    5: {
        "name": "Wall for Installation",
        "description": "Multi-photo verification: mounting bracket + wall plug (power outlet)",
        "instructions": "📋 **Multi-Photo Step:**\nThis step may require 2 photos to capture both required elements:\n• **5A**: Mounting bracket AND wall plug (both required)\n• **5B**: Missing element (if one not visible in 5A)\n\nSubmit your first photo showing both elements if possible.\n\n**Note:** ONT not yet installed - show mounting bracket and power outlet only.",
        "keywords": ["wall", "installation", "mounting", "bracket", "plug", "outlet"],
        "critical": False,
        "multi_photo": True,
        "sub_steps": {
            "A": {
                "name": "Mounting Bracket and Wall Plug",
                "required_elements": ["mounting_bracket", "wall_plug"],
                "description": "Photo showing ONT mounting bracket and power outlet on wall",
                "prompt_instructions": "Show the wall area with the mounting bracket where ONT will be installed AND the power outlet (wall plug). Both elements should be clearly visible.",
                "success_criteria": "Mounting bracket is clearly visible AND power outlet is clearly visible"
            },
            "B": {
                "name": "Missing Element",
                "required_elements": ["mounting_bracket", "wall_plug"],
                "description": "Photo showing the element that was missing from Step 5A",
                "prompt_instructions": "Show a clearer photo that includes the missing element (either mounting bracket or wall plug) that wasn't visible in the previous photo.",
                "success_criteria": "The previously missing element is now clearly visible"
            }
        },
        "all_required_elements": ["mounting_bracket", "wall_plug"]
    },
    6: {
        "name": "ONT Back After Install",
        "description": "Photo of ONT rear panel showing fiber and power connections",
        "instructions": "📋 **Instructions:**\n• Clear photo of ONT back panel\n• Show fiber cable connection (should be secure)\n• Show power cable connection\n• Ensure all port labels are readable if possible\n• Photo should show proper cable management",
        "keywords": ["ONT", "back", "connections", "fiber", "port"],
        "critical": False
    },
    7: {
        "name": "Power Meter Reading",
        "description": "⚠️ CRITICAL: Photo of optical power meter at 1490nm showing dBm reading under -24",
        "instructions": "📋 **CRITICAL Instructions:**\n• **Meter MUST be set to 1490nm wavelength** (check display)\n• **Reading MUST be UNDER -24 dBm** (e.g., -23, -20, -18)\n• Better readings: -20, -18, -15 (closer to 0)\n• Worse readings: -25, -28, -30 (further from 0)\n• Take photo straight-on to avoid glare on screen\n• Ensure BOTH wavelength (1490) and dBm are clearly readable\n• Wait for reading to stabilize before photo",
        "keywords": ["power meter", "dBm", "reading", "signal", "-24", "1490", "wavelength"],
        "critical": True,
        "validation_rule": "wavelength == 1490 AND power_reading < -24"
    },
    8: {
        "name": "ONT Barcode/Serial",
        "description": "⚠️ CRITICAL: Close-up photo of ONT barcode or serial number label",
        "instructions": "📋 **CRITICAL Instructions:**\n• ⚠️ **IMPORTANT**: Photograph the BARCODE/SERIAL LABEL (usually on BACK or SIDE of ONT)\n• ❌ **DO NOT photograph the ONT FRONT panel** with LED lights - this is WRONG!\n• ✅ **DO photograph the barcode sticker** with serial number/model info\n• **Serial number must be clearly readable**\n• Take close-up photo - fill the frame with the label\n• Ensure good focus (tap screen to focus if needed)\n• Avoid glare or shadows on the label\n• Hold camera steady to prevent blur\n• All characters must be sharp and legible\n\n❌ **Common Mistake**: Photographing ONT front with lights instead of barcode label",
        "keywords": ["barcode", "serial", "ONT", "label", "back", "side"],
        "critical": True
    },
    9: {
        "name": "UPS Serial Number",
        "description": "⚠️ CRITICAL: Photo of UPS/battery backup serial number label",
        "instructions": "📋 **CRITICAL Instructions:**\n• **Serial number must be clearly readable**\n• Find the UPS serial label (usually on side or bottom)\n• Take close-up photo of the complete label\n• Ensure all text is in focus and legible\n• Avoid reflections or glare on the label\n• Include full serial number in frame",
        "keywords": ["UPS", "serial", "label", "battery"],
        "critical": True
    },
    10: {
        "name": "Final Installation",
        "description": "Photo showing complete, neat installation of all equipment",
        "instructions": "📋 **CRITICAL Instructions:**\n• ⚠️ **WAIT FOR INSTALLATION TO BE 100% COMPLETE** - DO NOT take photo early!\n• ⚠️ **MUST INCLUDE**: ONT mounted + Router + UPS/Power backup + ALL cables connected\n• ❌ **CRITICAL ERROR**: 80% of field photos are missing UPS/power backup!\n• ✅ Verify ALL equipment is installed BEFORE taking photo:\n  - ✅ ONT mounted on wall\n  - ✅ Router/modem connected\n  - ✅ **UPS/battery backup installed and visible** (CRITICAL!)\n  - ✅ All cables connected and managed\n  - ✅ Cable ties and professional cable management complete\n• Show the entire installation area\n• Demonstrate professional, tidy finish\n• Capture wall mounting and cable organization\n\n❌ **Common Mistake**: Taking photo before UPS/power backup is installed - WAIT until everything is done!",
        "keywords": ["installation", "complete", "ONT", "cables", "tidy", "UPS", "power backup", "router"],
        "critical": True
    },
    11: {
        "name": "Green Lights",
        "description": "⚠️ CRITICAL: Photo showing ONT/Router indicator lights illuminated",
        "instructions": "📋 **CRITICAL Instructions:**\n• **Must show at least 4 lights ON**\n• Lights can be any color (green, yellow, blue)\n• Take photo close enough to see individual lights clearly\n• If room is bright, cup hand around device to make lights visible\n• Show the full front panel with all indicators\n• Wait for all lights to stabilize before photo",
        "keywords": ["lights", "green", "LED", "status", "4 lights", "ONT", "router"],
        "critical": True,
        "validation_rule": "4+_lights_on"
    }
}


# ============================================================================
# SESSION STATE
# ============================================================================

@dataclass
class VerificationSession:
    """Active verification session for a DR."""
    dr_number: str
    project: str
    chat_id: str
    current_step: int = 1
    step_attempts: Dict[int, int] = field(default_factory=dict)
    step_results: Dict[int, Dict] = field(default_factory=dict)
    started_at: datetime = field(default_factory=datetime.utcnow)
    last_activity: datetime = field(default_factory=datetime.utcnow)
    auto_advanced_steps: List[int] = field(default_factory=list)
    db_session_id: Optional[str] = None  # PostgreSQL session ID (UUID)

    # User information from Telegram
    user_first_name: Optional[str] = None
    user_last_name: Optional[str] = None
    user_username: Optional[str] = None

    # Multi-photo step tracking
    current_sub_step: Dict[int, str] = field(default_factory=dict)  # {2: 'A', ...}
    sub_step_attempts: Dict[str, int] = field(default_factory=dict)  # {'2A': 1, '2B': 2, ...}
    elements_captured: Dict[int, List[str]] = field(default_factory=dict)  # {2: ['pole', 'dome_joint'], ...}

    # Location verification (before Step 1)
    waiting_for_location: bool = False
    current_latitude: Optional[float] = None
    current_longitude: Optional[float] = None
    current_address: Optional[str] = None
    location_verified: bool = False
    waiting_for_address_confirmation: bool = False
    waiting_for_location_correction: bool = False  # True if location mismatch detected
    gps_accuracy: Optional[float] = None  # GPS accuracy in meters
    manual_address_entry: bool = False  # True if address manually entered (no GPS)

    # Expected location from 1Map (for proximity validation)
    expected_latitude: Optional[float] = None
    expected_longitude: Optional[float] = None
    expected_address: Optional[str] = None
    proximity_validated: bool = False  # True if GPS is within acceptable range of expected location

    def get_attempts(self, step: int, sub_step: Optional[str] = None) -> int:
        """Get attempt count for step or sub-step."""
        if sub_step:
            key = f"{step}{sub_step}"
            return self.sub_step_attempts.get(key, 0)
        return self.step_attempts.get(step, 0)

    def increment_attempts(self, step: int, sub_step: Optional[str] = None) -> int:
        """Increment attempt count for step or sub-step."""
        if sub_step:
            key = f"{step}{sub_step}"
            self.sub_step_attempts[key] = self.sub_step_attempts.get(key, 0) + 1
            return self.sub_step_attempts[key]
        else:
            self.step_attempts[step] = self.get_attempts(step) + 1
            return self.step_attempts[step]

    def get_current_sub_step(self, step: int) -> Optional[str]:
        """Get current sub-step for a multi-photo step."""
        return self.current_sub_step.get(step)

    def set_current_sub_step(self, step: int, sub_step: str):
        """Set current sub-step for a multi-photo step."""
        self.current_sub_step[step] = sub_step

    def add_captured_elements(self, step: int, elements: List[str]):
        """Add elements captured in a sub-step photo."""
        if step not in self.elements_captured:
            self.elements_captured[step] = []
        # Add new elements (avoid duplicates)
        for elem in elements:
            if elem not in self.elements_captured[step]:
                self.elements_captured[step].append(elem)

    def get_captured_elements(self, step: int) -> List[str]:
        """Get all elements captured so far for a multi-photo step."""
        return self.elements_captured.get(step, [])

    def has_all_required_elements(self, step: int, required_elements: List[str]) -> bool:
        """Check if all required elements have been captured for a step."""
        captured = set(self.get_captured_elements(step))
        required = set(required_elements)
        return required.issubset(captured)

    def update_activity(self):
        """Update last activity timestamp."""
        self.last_activity = datetime.utcnow()

    @staticmethod
    def escape_markdown(text: str) -> str:
        """
        Escape special characters for Telegram Markdown.

        Args:
            text: Raw text that might contain markdown special characters

        Returns:
            Escaped text safe for Telegram Markdown
        """
        if not text:
            return text

        # Escape Telegram Markdown special characters
        special_chars = ['*', '_', '[', ']', '(', ')', '~', '`', '>', '#', '+', '-', '=', '|', '{', '}', '.', '!']
        for char in special_chars:
            text = text.replace(char, f'\\{char}')

        return text

    def to_dict(self) -> Dict[str, Any]:
        """Convert session to JSON-serializable dict."""
        data = asdict(self)
        # Convert datetime objects to ISO format strings
        data['started_at'] = self.started_at.isoformat()
        data['last_activity'] = self.last_activity.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'VerificationSession':
        """Create session from dict."""
        # Convert ISO strings back to datetime
        data['started_at'] = datetime.fromisoformat(data['started_at'])
        data['last_activity'] = datetime.fromisoformat(data['last_activity'])
        # Convert string keys back to int for step_attempts and step_results
        if 'step_attempts' in data:
            data['step_attempts'] = {int(k): v for k, v in data['step_attempts'].items()}
        if 'step_results' in data:
            data['step_results'] = {int(k): v for k, v in data['step_results'].items()}
        return cls(**data)


# ============================================================================
# DR QA BOT
# ============================================================================

class DRQABot:
    """
    Telegram DR Photo QA Bot.

    Handles photo verification workflow for field technicians:
    1. Start session with /dr <number>
    2. Submit photos for each step
    3. Get AI verification feedback
    4. 3-strike auto-advance on failures
    """

    def __init__(
        self,
        telegram_adapter,
        vision_endpoint: str = "http://localhost:1234"
    ):
        """
        Initialize DR QA Bot.

        Args:
            telegram_adapter: TelegramAdapter instance for sending messages
            vision_endpoint: LM Studio vision API endpoint (fallback if no Gemini API key)
        """
        self.telegram = telegram_adapter
        self.vision_endpoint = vision_endpoint
        self.http_client = httpx.AsyncClient(timeout=120.0)

        # Check for Gemini API key (preferred for reliability)
        self.gemini_api_key = os.getenv("GEMINI_API_KEY")
        if self.gemini_api_key:
            self.use_gemini = True
            logger.info("Using Gemini Vision API for photo evaluation")
        else:
            self.use_gemini = False
            logger.info(f"Using LM Studio vision endpoint: {vision_endpoint}")

        # Database connection for serial number storage
        self.db_config = {
            'host': os.getenv('POSTGRES_HOST', 'localhost'),
            'port': int(os.getenv('POSTGRES_PORT', '5432')),
            'database': os.getenv('POSTGRES_DB', 'boss_production'),
            'user': os.getenv('POSTGRES_USER', 'boss_admin'),
            'password': os.getenv('POSTGRES_PASSWORD', 'boss_dev_password_2025')
        }
        self.db_pool = None  # Will be initialized in async setup

        # GPS Validation toggle - set SKIP_GPS_VALIDATION=true to disable proximity checks
        self.skip_gps_validation = os.getenv('SKIP_GPS_VALIDATION', 'false').lower() == 'true'
        if self.skip_gps_validation:
            logger.warning("⚠️ GPS proximity validation is DISABLED (SKIP_GPS_VALIDATION=true)")

        # Active sessions by chat_id
        self.sessions: Dict[str, VerificationSession] = {}

        # Session persistence storage
        self.sessions_dir = project_root / "data" / "dr_sessions"
        self.sessions_dir.mkdir(parents=True, exist_ok=True)

        # Training data storage
        self.training_data_dir = project_root / "data" / "training" / "dr_photos"
        self.training_data_dir.mkdir(parents=True, exist_ok=True)

        # Permanent photo storage for serial numbers (Steps 8 & 9)
        self.dr_photos_dir = project_root / "data" / "dr_photos"
        # Handle symlinks gracefully - only mkdir if it doesn't exist as dir/symlink
        if not self.dr_photos_dir.exists():
            self.dr_photos_dir.mkdir(parents=True, exist_ok=True)

        # Load existing sessions on startup
        self._load_all_sessions()

    def _get_session_file_path(self, dr_number: str, chat_id: str) -> Path:
        """Get file path for session persistence."""
        # Use chat_id in filename to support multiple users working on same DR
        filename = f"{dr_number}_{chat_id}.json"
        return self.sessions_dir / filename

    def _save_session(self, session: VerificationSession):
        """Save session to disk."""
        try:
            file_path = self._get_session_file_path(session.dr_number, session.chat_id)
            with open(file_path, 'w') as f:
                json.dump(session.to_dict(), f, indent=2)
            logger.debug(f"Saved session for DR {session.dr_number}")
        except Exception as e:
            logger.error(f"Failed to save session: {e}")

    def _load_session(self, file_path: Path) -> Optional[VerificationSession]:
        """Load session from disk."""
        try:
            with open(file_path, 'r') as f:
                data = json.load(f)
            session = VerificationSession.from_dict(data)
            logger.debug(f"Loaded session for DR {session.dr_number}")
            return session
        except Exception as e:
            logger.error(f"Failed to load session from {file_path}: {e}")
            return None

    def _load_all_sessions(self):
        """Load all saved sessions on startup."""
        try:
            session_files = list(self.sessions_dir.glob("*.json"))
            loaded_count = 0
            for file_path in session_files:
                session = self._load_session(file_path)
                if session:
                    # Only load sessions that aren't completed (current_step <= 11)
                    if session.current_step <= 11:
                        self.sessions[session.chat_id] = session
                        loaded_count += 1
                    else:
                        # Archive completed sessions
                        archive_path = self.sessions_dir / "completed" / file_path.name
                        archive_path.parent.mkdir(exist_ok=True)
                        file_path.rename(archive_path)

            if loaded_count > 0:
                logger.info(f"Loaded {loaded_count} active sessions from disk")
        except Exception as e:
            logger.error(f"Failed to load sessions: {e}")

    def _get_user_sessions(self, chat_id: str) -> List[VerificationSession]:
        """Get all sessions (active and saved) for a user."""
        sessions = []

        # Include active session
        if chat_id in self.sessions:
            sessions.append(self.sessions[chat_id])

        # Include saved sessions for this user
        try:
            for file_path in self.sessions_dir.glob(f"*_{chat_id}.json"):
                if file_path.stem.split('_')[-1] == chat_id:
                    session = self._load_session(file_path)
                    if session and session.chat_id not in [s.chat_id for s in sessions]:
                        sessions.append(session)
        except Exception as e:
            logger.error(f"Failed to get user sessions: {e}")

        return sessions

    async def init_db_pool(self):
        """
        Initialize asyncpg database connection pool.

        Creates a connection pool for storing DR verification data including
        serial numbers from ONT (Step 8) and Gizzu UPS (Step 9).
        """
        if not ASYNCPG_AVAILABLE:
            logger.warning("asyncpg not installed - skipping database initialization")
            return

        try:
            self.db_pool = await asyncpg.create_pool(
                **self.db_config,
                min_size=2,
                max_size=10,
                command_timeout=30
            )
            logger.info("✅ Database connection pool initialized successfully")

            # Test connection
            async with self.db_pool.acquire() as conn:
                version = await conn.fetchval('SELECT version()')
                logger.info(f"PostgreSQL version: {version.split(',')[0]}")

        except Exception as e:
            logger.error(f"❌ Failed to initialize database pool: {e}")
            logger.warning("Serial number storage will be unavailable")
            self.db_pool = None

    async def close_db_pool(self):
        """Close database connection pool."""
        if self.db_pool:
            try:
                await self.db_pool.close()
                logger.info("Database connection pool closed")
            except Exception as e:
                logger.error(f"Error closing database pool: {e}")

    async def _insert_verification_session(self, session: VerificationSession) -> Optional[str]:
        """
        Insert or update DR verification session in database.

        Returns:
            session_id (UUID as string) if successful, None otherwise
        """
        if not self.db_pool:
            logger.warning("Database not available - skipping session insert")
            return None

        try:
            async with self.db_pool.acquire() as conn:
                # Check if session exists
                existing = await conn.fetchrow(
                    """
                    SELECT id FROM dr_verification_sessions
                    WHERE dr_number = $1 AND project = $2
                    ORDER BY started_at DESC LIMIT 1
                    """,
                    session.dr_number,
                    session.project
                )

                if existing:
                    # Update existing session
                    session_id = existing['id']
                    await conn.execute(
                        """
                        UPDATE dr_verification_sessions
                        SET steps_verified = $1,
                            status = $2,
                            updated_at = NOW()
                        WHERE id = $3
                        """,
                        session.current_step - 1,  # steps completed
                        'complete' if session.current_step > 11 else 'in_progress',
                        session_id
                    )
                    logger.debug(f"Updated session {session_id} for DR {session.dr_number}")
                else:
                    # Insert new session
                    session_id = await conn.fetchval(
                        """
                        INSERT INTO dr_verification_sessions
                        (dr_number, project, status, trigger_type, started_at)
                        VALUES ($1, $2, $3, $4, $5)
                        RETURNING id
                        """,
                        session.dr_number,
                        session.project,
                        'in_progress',
                        'telegram',
                        session.started_at
                    )
                    logger.info(f"Created session {session_id} for DR {session.dr_number}")

                return str(session_id)

        except Exception as e:
            logger.error(f"Failed to insert/update session: {e}")
            return None

    async def _insert_verification_step(
        self,
        session: VerificationSession,
        session_id: str,
        step_number: int,
        step_result: Dict[str, Any],
        serial_number: Optional[str] = None,
        photo_path: Optional[str] = None,
        sub_step: Optional[str] = None,
        elements_captured: Optional[List[str]] = None
    ):
        """
        Insert or update DR verification step in database.

        Args:
            session: VerificationSession instance
            session_id: Database session ID (UUID)
            step_number: Step number (1-11)
            step_result: Result from vision evaluation
            serial_number: Extracted serial number (for Steps 8 & 9)
            photo_path: Path to saved photo file (for Steps 8 & 9)
            sub_step: Sub-step identifier ('A', 'B', 'C') for multi-photo steps
            elements_captured: List of all elements captured across sub-steps (multi-photo)
        """
        if not self.db_pool:
            logger.warning("Database not available - skipping step insert")
            return

        try:
            step_info = VERIFICATION_STEPS[step_number]
            status = 'verified' if step_result.get('accepted') else 'failed'

            async with self.db_pool.acquire() as conn:
                # Collect all issues from step result
                issues_list = []
                if step_result.get('issues'):
                    issues_list.append(step_result.get('issues'))
                if not step_result.get('accepted'):
                    issues_list.append(step_result.get('details', ''))

                # Insert or update step with full tracking data including sub-step
                await conn.execute(
                    """
                    INSERT INTO dr_verification_steps
                    (dr_number, project, session_id, step_number, step_name,
                     status, confidence, verified_at, attempt_count,
                     auto_advanced, requires_manual_review, issues, notes,
                     last_failure_reason, last_attempt_at, sub_step, elements_captured)
                    VALUES ($1, $2, $3::uuid, $4, $5, $6, $7, NOW(), $8, $9, $10, $11, $12, $13, NOW(), $14, $15)
                    ON CONFLICT (dr_number, project, step_number, sub_step)
                    DO UPDATE SET
                        status = EXCLUDED.status,
                        confidence = EXCLUDED.confidence,
                        verified_at = NOW(),
                        attempt_count = EXCLUDED.attempt_count,
                        auto_advanced = EXCLUDED.auto_advanced,
                        requires_manual_review = EXCLUDED.requires_manual_review,
                        issues = EXCLUDED.issues,
                        notes = EXCLUDED.notes,
                        last_failure_reason = EXCLUDED.last_failure_reason,
                        last_attempt_at = NOW(),
                        elements_captured = EXCLUDED.elements_captured,
                        updated_at = NOW()
                    """,
                    session.dr_number,
                    session.project,
                    session_id,
                    step_number,
                    step_info['name'],
                    status,
                    step_result.get('confidence', 0.0),
                    session.get_attempts(step_number),
                    step_number in session.auto_advanced_steps,
                    step_number in session.auto_advanced_steps,  # Flag auto-advanced for review
                    issues_list,  # TEXT[] array of issues
                    step_result.get('details', ''),  # Notes
                    step_result.get('issues', '') if not step_result.get('accepted') else None,  # Last failure reason
                    sub_step,
                    elements_captured if elements_captured else []
                )

                sub_step_label = f"{step_number}{sub_step}" if sub_step else str(step_number)
                logger.debug(f"Inserted step {sub_step_label} for DR {session.dr_number}: {status}")

                # If serial number extracted (Steps 8 & 9), store in photo downloads table
                if serial_number and step_result.get('accepted'):
                    await self._insert_photo_with_serial(
                        session.dr_number,
                        session.project,
                        step_number,
                        serial_number,
                        photo_path
                    )

        except Exception as e:
            logger.error(f"Failed to insert/update step: {e}")

    async def _insert_verification_attempt(
        self,
        session: VerificationSession,
        session_id: str,
        step_number: int,
        attempt_number: int,
        step_result: Dict[str, Any],
        photo_path: Optional[str] = None,
        photo_size: Optional[int] = None,
        sub_step: Optional[str] = None,
        elements_found: Optional[List[str]] = None
    ):
        """
        Insert individual verification attempt with full AI feedback.

        Tracks EVERY photo submission attempt, not just final outcomes.

        Args:
            session: VerificationSession instance
            session_id: Database session ID (UUID)
            step_number: Step number (1-11)
            attempt_number: Attempt number (1, 2, or 3)
            step_result: Full result from vision evaluation
            photo_path: Path to saved photo file
            photo_size: Photo file size in bytes
            sub_step: Sub-step identifier ('A', 'B', 'C') for multi-photo steps
            elements_found: List of elements detected in this attempt (multi-photo)
        """
        if not self.db_pool:
            logger.warning("Database not available - skipping attempt insert")
            return

        try:
            step_info = VERIFICATION_STEPS[step_number]

            async with self.db_pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO dr_verification_attempts
                    (session_id, dr_number, project, step_number, step_name,
                     attempt_number, photo_path, photo_size_bytes, accepted,
                     confidence, ai_feedback, issues_found, serial_number,
                     detected_device_type, validation_override, sub_step, elements_found)
                    VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17)
                    """,
                    session_id,
                    session.dr_number,
                    session.project,
                    step_number,
                    step_info['name'],
                    attempt_number,
                    photo_path,
                    photo_size,
                    step_result.get('accepted', False),
                    step_result.get('confidence', 0.0),
                    step_result.get('details', ''),
                    step_result.get('issues', ''),
                    step_result.get('serial_number'),
                    step_result.get('detected_device'),
                    step_result.get('contradiction_detected', False),
                    sub_step,
                    elements_found if elements_found else []
                )

                sub_step_label = f"{step_number}{sub_step}" if sub_step else str(step_number)
                logger.debug(
                    f"📝 Recorded attempt {attempt_number}/3 for step {sub_step_label} "
                    f"(DR {session.dr_number}): {'PASS' if step_result.get('accepted') else 'FAIL'}"
                )

        except Exception as e:
            logger.error(f"Failed to insert verification attempt: {e}")

    async def _insert_photo_with_serial(
        self,
        dr_number: str,
        project: str,
        step_number: int,
        serial_number: str,
        photo_path: Optional[str] = None
    ):
        """
        Insert photo record with extracted serial number.

        Args:
            dr_number: DR number
            project: Project name
            step_number: Step number (8=ONT, 9=UPS)
            serial_number: Extracted serial number
            photo_path: Path to saved photo file
        """
        if not self.db_pool:
            return

        try:
            step_name = "ONT Serial" if step_number == 8 else "UPS Serial"

            async with self.db_pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO dr_photo_downloads
                    (dr_number, project, matched_step_number, matched_step,
                     extracted_serial, file_path, ai_verification_status, analyzed_at)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, NOW())
                    """,
                    dr_number,
                    project,
                    step_number,
                    step_name,
                    serial_number,
                    photo_path,
                    'passed'
                )

                if photo_path:
                    logger.info(f"✅ Stored {step_name}: {serial_number} (photo: {photo_path}) for DR {dr_number}")
                else:
                    logger.info(f"✅ Stored {step_name}: {serial_number} for DR {dr_number}")

        except Exception as e:
            logger.error(f"Failed to insert photo with serial: {e}")

    async def handle_address_command(
        self,
        address_text: str,
        chat_id: str
    ) -> str:
        """
        Handle /address command for manual address entry (Step 1 fallback).

        Usage: /address <full street address>
        Example: /address 123 Main Street, Pretoria, 0001

        Args:
            address_text: Full street address
            chat_id: Telegram chat ID

        Returns:
            Response message
        """
        session = self.sessions.get(chat_id)
        if not session:
            return (
                "❌ No active session.\n\n"
                "Start with: /dr <number>\n"
                "Example: /dr 123456"
            )

        # Manual address only allowed during Location Stage
        if not session.waiting_for_location and session.location_verified:
            return (
                "❌ Manual address entry is only available during Location Stage.\n\n"
                "Location has already been verified.\n"
                f"Current step: Step {session.current_step}/11"
            )

        # Validate address not empty
        if not address_text or len(address_text.strip()) < 10:
            return (
                "❌ *Invalid Address*\n\n"
                "Please provide a complete street address.\n\n"
                "*Example:* `/address 123 Main Street, Pretoria, 0001`\n\n"
                "*Required:*\n"
                "• Street number and name\n"
                "• City/Suburb\n"
                "• Optional: Postal code"
            )

        # Store manual address and complete Location Stage
        session.current_address = address_text.strip()
        session.location_verified = True
        session.waiting_for_location = False  # Location Stage complete
        session.manual_address_entry = True  # Flag that address was manually entered
        session.current_latitude = None  # No GPS coordinates
        session.current_longitude = None
        self._save_session(session)

        logger.info(
            f"DR {session.dr_number}: Manual address entered - {session.current_address}"
        )

        # Save to database (with null GPS coordinates)
        if hasattr(session, 'db_session_id') and session.db_session_id and self.db_pool:
            try:
                async with self.db_pool.acquire() as conn:
                    await conn.execute(
                        """
                        UPDATE dr_verification_sessions
                        SET current_address = $1,
                            location_verified = TRUE
                        WHERE id = $2
                        """,
                        session.current_address,
                        session.db_session_id
                    )
            except Exception as e:
                logger.error(f"Failed to save manual address to database: {e}")

        # Get Step 1 info for the prompt
        step_info = VERIFICATION_STEPS[1]
        instructions = step_info.get('instructions', '')

        return (
            f"✅ *Address Saved - Location Stage Complete*\n\n"
            f"*Location:* {session.current_address}\n\n"
            f"⚠️ *Note:* GPS coordinates not available (manual entry)\n\n"
            f"📸 *Step 1/11:* {step_info['name']}\n"
            f"_{step_info['description']}_\n\n"
            f"{instructions}\n\n"
            f"📤 **Send the photo when ready.**"
        )

    async def handle_command(
        self,
        command: str,
        args: List[str],
        chat_id: str,
        user_info: Optional[Dict[str, Any]] = None
    ) -> str:
        """
        Handle /dr commands.

        Commands:
        - /dr <number> - Start new verification session
        - /dr resume <number> - Resume previous session
        - /dr list - List all your sessions
        - /dr status - Get current session status
        - /dr skip - Skip current step (counts as failure)
        - /dr back - Go back to previous step
        - /dr end - End current session

        Args:
            command: Command name
            args: Command arguments
            chat_id: Telegram chat ID
            user_info: User information from Telegram (first_name, last_name, username)

        Returns:
            Response message
        """
        if not args:
            return (
                "📋 *DR Verification Commands*\n\n"
                "/dr <number> - Start verification for DR\n"
                "/dr resume <number> - Resume previous session\n"
                "/dr list - List all your sessions\n"
                "/dr status - Current session status\n"
                "/dr skip - Skip current step\n"
                "/dr back - Go back to previous step\n"
                "/dr end - End session"
            )

        subcmd = args[0].lower()

        if subcmd == "status":
            return self._get_session_status(chat_id)

        elif subcmd == "skip":
            return await self._skip_current_step(chat_id)

        elif subcmd == "back":
            return await self._go_back_step(chat_id)

        elif subcmd == "end":
            return self._end_session(chat_id)

        elif subcmd == "resume":
            if len(args) < 2:
                return "❌ Please specify DR number: `/dr resume <number>`"
            dr_number = args[1].upper()
            if not dr_number.startswith("DR"):
                dr_number = f"DR{dr_number}"
            return await self._resume_session(dr_number, chat_id)

        elif subcmd == "list":
            return self._list_sessions(chat_id)

        else:
            # Assume it's a DR number
            dr_number = args[0].upper()
            if not dr_number.startswith("DR"):
                dr_number = f"DR{dr_number}"

            project = args[1] if len(args) > 1 else "velocity"

            # CRITICAL: Check in-memory sessions FIRST (loaded from disk on startup)
            for existing_chat_id, session in self.sessions.items():
                if session.dr_number == dr_number:
                    # Found in-memory session for this DR
                    if existing_chat_id == chat_id:
                        # Same user - session already active, show current step
                        logger.info(f"User has active session for {dr_number} at step {session.current_step} - showing instructions")
                        step_info = VERIFICATION_STEPS.get(session.current_step)
                        if step_info:
                            # Show project indicator
                            if session.project.lower() == "test":
                                project_indicator = "🧪 *TEST MODE*\n\n"
                            else:
                                project_indicator = f"🏗️ *{session.project.upper()} PROJECT*\n\n"

                            return (
                                f"✅ *Session Active*\n\n"
                                f"{project_indicator}"
                                f"*DR:* `{session.dr_number}`\n"
                                f"*Progress:* Step {session.current_step}/11\n\n"
                                f"📸 *Current Step {session.current_step}:* {step_info['name']}\n"
                                f"{step_info['description']}\n\n"
                                f"📋 *Instructions:*\n{step_info['instructions']}\n\n"
                                f"📤 Send the photo when ready."
                            )
                        return self._get_session_status(chat_id)
                    else:
                        # Different user - notify
                        return (
                            f"⚠️ *DR Already In Progress*\n\n"
                            f"DR: `{dr_number}`\n"
                            f"Status: Being worked on by another user\n\n"
                            f"Please wait for them to complete or contact support."
                        )

            # Check for saved session FILE on disk (user may have switched between DRs)
            session_file_path = self._get_session_file_path(dr_number, chat_id)
            completed_file_path = self.sessions_dir / "completed" / session_file_path.name

            # Load both sessions if they exist and compare them
            active_session = None
            completed_session = None

            if session_file_path.exists():
                active_session = self._load_session(session_file_path)

            if completed_file_path.exists():
                completed_session = self._load_session(completed_file_path)

            # Determine which session to use (prefer the one with more passed steps)
            session_to_use = None
            source = None

            if active_session and completed_session:
                # Both exist - compare passed steps count
                active_passed = len([k for k, v in active_session.step_results.items() if v.get("accepted", False)])
                completed_passed = len([k for k, v in completed_session.step_results.items() if v.get("accepted", False)])

                logger.info(f"DR {dr_number}: Active session has {active_passed} passed, Completed has {completed_passed} passed")

                if completed_passed > active_passed:
                    # Completed has more work - use it (and clean up stale active)
                    logger.info(f"DR {dr_number}: Using completed session (more passed steps)")
                    session_to_use = completed_session
                    source = "completed"
                    # Delete the stale active session
                    try:
                        session_file_path.unlink()
                        logger.info(f"Deleted stale active session file for {dr_number}")
                    except Exception as e:
                        logger.warning(f"Failed to delete stale active session: {e}")
                else:
                    # Active has more or equal - use it
                    session_to_use = active_session
                    source = "active"
            elif active_session:
                session_to_use = active_session
                source = "active"
            elif completed_session:
                session_to_use = completed_session
                source = "completed"

            # Process the chosen session
            if session_to_use:
                incomplete_steps = self._get_incomplete_steps(session_to_use)

                if source == "completed":
                    if incomplete_steps:
                        # Move back to active folder for resumption
                        logger.info(f"Found completed session for {dr_number} with {len(incomplete_steps)} incomplete steps - resuming")
                        if completed_file_path.exists():
                            completed_file_path.rename(session_file_path)

                        # Set current step to first incomplete step
                        session_to_use.current_step = incomplete_steps[0]
                        session_to_use.update_activity()
                        self.sessions[chat_id] = session_to_use
                        self._save_session(session_to_use)

                        return self._build_resume_message(session_to_use, incomplete_steps)
                    else:
                        # All steps were completed - this is truly a new submission
                        logger.info(f"DR {dr_number} was fully completed previously - starting fresh submission")
                        # Don't return here - let it fall through to start new session
                else:
                    # Active session
                    if session_to_use.current_step <= 11:
                        # Check if this session has any passed steps (real work done)
                        passed_count = len([k for k, v in session_to_use.step_results.items() if v.get("accepted", False)])

                        if passed_count > 0:
                            # Has passed steps - resume with proper message
                            logger.info(f"Found active session for {dr_number} with {passed_count} passed steps - resuming")
                            self.sessions[chat_id] = session_to_use
                            return self._build_resume_message(session_to_use, incomplete_steps)
                        elif incomplete_steps:
                            # No passed steps yet but session exists - simple resume
                            logger.info(f"Found active session for {dr_number} on disk at step {session_to_use.current_step} - resuming")
                            self.sessions[chat_id] = session_to_use
                            return self._build_resume_message(session_to_use)

            # Check if there's an existing in-progress session for this DR in database
            if self.db_pool:
                try:
                    async with self.db_pool.acquire() as conn:
                        # Look for in-progress session for this DR
                        existing_session = await conn.fetchrow(
                            """
                            SELECT id as session_id, project, current_step
                            FROM dr_verification_sessions
                            WHERE dr_number = $1
                              AND completion_state = 'in_progress'
                            ORDER BY started_at DESC
                            LIMIT 1
                            """,
                            dr_number
                        )

                        if existing_session:
                            # Found in-progress session - resume it
                            existing_project = existing_session["project"]
                            logger.info(
                                f"Found in-progress session for {dr_number} "
                                f"in project {existing_project} - resuming"
                            )
                            return await self._resume_session(dr_number, chat_id)
                except Exception as e:
                    logger.error(f"Failed to check for existing session: {e}")
                    # Continue to start new session if check fails

            return await self._start_session(dr_number, project, chat_id, user_info)

    async def _validate_dr(self, dr_number: str) -> Dict[str, Any]:
        """
        Validate DR and check what projects it's linked to.

        Checks VPS PostgreSQL for:
        1. valid_drop_numbers table to get the official project
        2. dr_verification_sessions for any existing sessions

        Returns:
            {
                "exists": bool,
                "valid_in_neon": bool,  # Now actually "valid_in_db" but kept for compatibility
                "neon_project": Optional[str],  # Now "db_project" but kept for compatibility
                "projects": List[str],
                "has_sessions": bool,
                "completed_sessions": int,
                "in_progress_sessions": int
            }
        """
        validation = {
            "exists": False,
            "valid_in_neon": False,
            "neon_project": None,
            "projects": [],
            "has_sessions": False,
            "completed_sessions": 0,
            "in_progress_sessions": 0
        }

        # Check VPS PostgreSQL for valid DR numbers (migrated from Neon for performance)
        if not self.db_pool:
            logger.warning("No database pool available for DR validation")
            return validation

        try:
            async with self.db_pool.acquire() as conn:
                # Check if DR exists in valid_drop_numbers table (local VPS copy)
                db_result = await conn.fetchrow(
                    """
                    SELECT drop_number, project
                    FROM valid_drop_numbers
                    WHERE drop_number = $1
                    LIMIT 1
                    """,
                    dr_number
                )

                if db_result:
                    validation["valid_in_neon"] = True  # Kept for API compatibility
                    validation["neon_project"] = db_result["project"]  # Kept for API compatibility
                    validation["exists"] = True
                    logger.info(
                        f"DR {dr_number} found in VPS database - "
                        f"Project: {db_result['project']}"
                    )
                else:
                    logger.warning(
                        f"DR {dr_number} NOT found in valid_drop_numbers table"
                    )
        except Exception as e:
            logger.error(f"Failed to query valid_drop_numbers for DR validation: {e}")

        # Check for existing sessions in VPS database
        if not self.db_pool:
            return validation

        try:
            async with self.db_pool.acquire() as conn:
                # Check if DR exists and what projects it's in
                projects = await conn.fetch(
                    """
                    SELECT DISTINCT project
                    FROM dr_verification_sessions
                    WHERE dr_number = $1
                    """,
                    dr_number
                )

                if projects:
                    validation["projects"] = [p["project"] for p in projects]
                    validation["has_sessions"] = True

                # Count completed sessions
                completed = await conn.fetchval(
                    """
                    SELECT COUNT(*)
                    FROM dr_verification_sessions
                    WHERE dr_number = $1
                      AND completion_state = 'completed_success'
                      AND all_steps_passed = TRUE
                    """,
                    dr_number
                )
                validation["completed_sessions"] = completed or 0

                # Count in-progress sessions
                in_progress = await conn.fetchval(
                    """
                    SELECT COUNT(*)
                    FROM dr_verification_sessions
                    WHERE dr_number = $1
                      AND completion_state = 'in_progress'
                    """,
                    dr_number
                )
                validation["in_progress_sessions"] = in_progress or 0

        except Exception as e:
            logger.error(f"Failed to validate DR in local database: {e}")

        return validation

    async def _get_session_progress(self, dr_number: str, project: str) -> Dict[str, Any]:
        """
        Get progress details for a DR session.

        Returns:
            {
                "completed_steps": List[int],
                "incomplete_steps": List[int],
                "auto_advanced_steps": List[int],
                "current_step": int
            }
        """
        progress = {
            "completed_steps": [],
            "incomplete_steps": list(range(1, 12)),  # All 11 steps
            "auto_advanced_steps": [],
            "current_step": 1
        }

        if not self.db_pool:
            return progress

        try:
            async with self.db_pool.acquire() as conn:
                # Get verified steps
                steps = await conn.fetch(
                    """
                    SELECT step_number, status, auto_advanced
                    FROM dr_verification_steps
                    WHERE dr_number = $1
                      AND project = $2
                    ORDER BY step_number
                    """,
                    dr_number,
                    project.capitalize()
                )

                if steps:
                    completed = []
                    auto_advanced = []

                    for step in steps:
                        step_num = step["step_number"]
                        if step["status"] == "verified":
                            completed.append(step_num)
                            if step["auto_advanced"]:
                                auto_advanced.append(step_num)

                    progress["completed_steps"] = completed
                    progress["auto_advanced_steps"] = auto_advanced
                    progress["incomplete_steps"] = [
                        s for s in range(1, 12) if s not in completed
                    ]

                    # Current step is first incomplete or step 12 if all done
                    if progress["incomplete_steps"]:
                        progress["current_step"] = progress["incomplete_steps"][0]
                    else:
                        progress["current_step"] = 12  # All done

        except Exception as e:
            logger.error(f"Failed to get session progress: {e}")

        return progress

    async def _geocode_coordinates(
        self,
        latitude: float,
        longitude: float
    ) -> Optional[str]:
        """
        Convert GPS coordinates to street address using OpenStreetMap Nominatim API.

        Args:
            latitude: GPS latitude
            longitude: GPS longitude

        Returns:
            Street address string or None if geocoding fails
        """
        try:
            import httpx

            url = "https://nominatim.openstreetmap.org/reverse"
            params = {
                "lat": latitude,
                "lon": longitude,
                "format": "json",
                "addressdetails": 1
            }
            headers = {
                "User-Agent": "BOSS DR Verification Bot/1.0"
            }

            async with httpx.AsyncClient() as client:
                response = await client.get(url, params=params, headers=headers, timeout=10.0)

                if response.status_code == 200:
                    data = response.json()
                    address = data.get("display_name", "")
                    logger.info(f"Geocoded ({latitude}, {longitude}) -> {address}")
                    return address
                else:
                    logger.error(f"Geocoding failed with status {response.status_code}")
                    return None

        except Exception as e:
            logger.error(f"Geocoding error: {e}")
            return None

    async def _geocode_address(
        self,
        address: str
    ) -> Optional[Dict[str, float]]:
        """
        Convert street address to GPS coordinates using OpenStreetMap Nominatim API.

        Args:
            address: Street address string

        Returns:
            Dictionary with latitude and longitude or None if geocoding fails
            Format: {"latitude": float, "longitude": float}
        """
        try:
            import httpx

            url = "https://nominatim.openstreetmap.org/search"
            params = {
                "q": address,
                "format": "json",
                "limit": 1
            }
            headers = {
                "User-Agent": "BOSS DR Verification Bot/1.0"
            }

            async with httpx.AsyncClient() as client:
                response = await client.get(url, params=params, headers=headers, timeout=10.0)

                if response.status_code == 200:
                    data = response.json()
                    if data and len(data) > 0:
                        result = data[0]
                        coords = {
                            "latitude": float(result["lat"]),
                            "longitude": float(result["lon"])
                        }
                        logger.info(f"Geocoded address '{address}' -> ({coords['latitude']}, {coords['longitude']})")
                        return coords
                    else:
                        logger.warning(f"No geocoding results for address: {address}")
                        return None
                else:
                    logger.error(f"Address geocoding failed with status {response.status_code}")
                    return None

        except Exception as e:
            logger.error(f"Address geocoding error: {e}")
            return None

    async def _get_dr_location(
        self,
        dr_number: str,
        project: str
    ) -> Optional[Dict[str, Any]]:
        """
        Fetch existing GPS coordinates and address for a DR from database.

        Args:
            dr_number: DR number
            project: Project name

        Returns:
            Dict with latitude, longitude, address or None if not found
        """
        if not self.db_pool:
            return None

        try:
            async with self.db_pool.acquire() as conn:
                result = await conn.fetchrow(
                    """
                    SELECT latitude, longitude, address
                    FROM dr_locations
                    WHERE dr_number = $1 AND project = $2
                    LIMIT 1
                    """,
                    dr_number,
                    project.capitalize()
                )

                if result:
                    return {
                        "latitude": result["latitude"],
                        "longitude": result["longitude"],
                        "address": result["address"]
                    }

                return None

        except Exception as e:
            logger.error(f"Failed to fetch DR location from database: {e}")
            return None

    async def _save_dr_location(
        self,
        dr_number: str,
        project: str,
        latitude: float,
        longitude: float,
        address: str
    ) -> bool:
        """
        Save verified DR location to database.

        Args:
            dr_number: DR number
            project: Project name
            latitude: GPS latitude
            longitude: GPS longitude
            address: Street address

        Returns:
            True if saved successfully, False otherwise
        """
        if not self.db_pool:
            return False

        try:
            async with self.db_pool.acquire() as conn:
                # Save to dr_locations table
                await conn.execute(
                    """
                    INSERT INTO dr_locations (dr_number, project, latitude, longitude, address, verified_at)
                    VALUES ($1, $2, $3, $4, $5, NOW())
                    ON CONFLICT (dr_number, project)
                    DO UPDATE SET
                        latitude = EXCLUDED.latitude,
                        longitude = EXCLUDED.longitude,
                        address = EXCLUDED.address,
                        verified_at = NOW()
                    """,
                    dr_number,
                    project.capitalize(),
                    latitude,
                    longitude,
                    address
                )

                # Also update dr_verification_sessions table with location data
                await conn.execute(
                    """
                    UPDATE dr_verification_sessions
                    SET location_verified = TRUE,
                        current_latitude = $2,
                        current_longitude = $3,
                        current_address = $4,
                        last_activity = NOW()
                    WHERE dr_number = $1 AND completion_state = 'in_progress'
                    """,
                    dr_number,
                    latitude,
                    longitude,
                    address
                )

                logger.info(f"✅ Saved DR location: {dr_number} @ {address}")
                return True

        except Exception as e:
            logger.error(f"Failed to save DR location to database: {e}")
            return False

    async def _start_session(
        self,
        dr_number: str,
        project: str,
        chat_id: str,
        user_info: Optional[Dict[str, Any]] = None
    ) -> str:
        """Start a new verification session."""
        # Validate DR and check projects (checks Neon database first)
        validation = await self._validate_dr(dr_number)

        # Auto-route: Any DR with "test" in the name goes to test project
        if "test" in dr_number.lower():
            project = "test"
            logger.info(f"Auto-routing DR {dr_number} to test project (contains 'test')")
        # Use Neon database project if available (unless already routed to test)
        elif validation.get("valid_in_neon") and validation.get("neon_project"):
            project = validation["neon_project"]
            logger.info(
                f"Auto-detected project from Neon database: "
                f"DR {dr_number} → {project}"
            )

        # Reject if DR not found in Neon (unless it's a test DR)
        if not validation.get("valid_in_neon") and "test" not in dr_number.lower():
            return (
                f"❌ *Invalid DR Number*\n\n"
                f"DR: `{dr_number}`\n\n"
                f"This DR number was not found in the valid drop numbers database.\n\n"
                f"Please check the DR number and try again.\n"
                f"If you believe this is an error, please contact support."
            )

        # Check if DR already completed successfully
        if self.db_pool:
            try:
                async with self.db_pool.acquire() as conn:
                    result = await conn.fetchval(
                        """
                        SELECT can_submit_dr($1, $2)
                        """,
                        dr_number,
                        project.capitalize()
                    )

                    if not result:
                        completed_msg = (
                            f"❌ *DR Already Completed*\n\n"
                            f"DR: `{dr_number}`\n"
                            f"Project: {project.upper()}\n\n"
                            f"This DR has already been successfully verified.\n"
                            f"All 11 steps passed and verification is complete.\n\n"
                            f"✅ *Cannot resubmit completed DRs*"
                        )

                        # Show which projects this DR exists in
                        if validation["projects"]:
                            completed_msg += f"\n\n📋 *Found in projects:* {', '.join(validation['projects'])}"

                        return completed_msg
            except Exception as e:
                logger.error(f"Failed to check DR completion status: {e}")
                # Continue anyway if check fails

        # End existing session if any
        if chat_id in self.sessions:
            self._end_session(chat_id)

        session = VerificationSession(
            dr_number=dr_number,
            project=project,
            chat_id=chat_id,
            user_first_name=user_info.get("first_name") if user_info else None,
            user_last_name=user_info.get("last_name") if user_info else None,
            user_username=user_info.get("username") if user_info else None
        )

        # Set waiting for location before Step 1
        is_test_project = project.lower() == "test"
        session.waiting_for_location = True

        self.sessions[chat_id] = session
        self._save_session(session)  # Persist to disk

        # Insert session into database
        session_id = await self._insert_verification_session(session)
        if session_id:
            session.db_session_id = session_id  # Store for later use
            logger.debug(f"Database session ID: {session_id}")

        # 📍 GPS PROXIMITY: Fetch expected DR location from 1Map
        try:
            expected_location = await self._get_expected_dr_location(dr_number, project)
            if expected_location:
                session.expected_latitude = expected_location["latitude"]
                session.expected_longitude = expected_location["longitude"]
                session.expected_address = expected_location["address"]
                logger.info(
                    f"DR {dr_number}: Expected location loaded from 1Map - "
                    f"({expected_location['latitude']:.6f}, {expected_location['longitude']:.6f}) "
                    f"{expected_location['address']}"
                )
            else:
                logger.warning(
                    f"DR {dr_number}: No expected location found in 1Map "
                    f"(proximity validation will be skipped)"
                )
        except Exception as e:
            logger.error(f"Failed to fetch expected DR location from 1Map: {e}")
            # Continue without proximity validation if 1Map fails

        logger.info(f"Started DR verification session: {dr_number} (Project: {project.upper()}) for {chat_id}")

        # Determine project icon and indicator
        project_lower = project.lower()
        if project_lower == "test":
            project_icon = "🧪"
            project_indicator = "🧪 *TEST MODE* - Results will not affect production\n\n"
        elif project_lower == "lawley":
            project_icon = "🏗️"
            project_indicator = f"🏗️ *LAWLEY PROJECT*\n\n"
        elif project_lower == "mohadin":
            project_icon = "🏗️"
            project_indicator = f"🏗️ *MOHADIN PROJECT*\n\n"
        elif project_lower == "mamelodi":
            project_icon = "🏗️"
            project_indicator = f"🏗️ *MAMELODI PROJECT*\n\n"
        else:
            project_icon = "🏗️"
            project_indicator = f"🏗️ *{project.upper()} PROJECT*\n\n"

        # Build validation status message
        validation_msg = ""
        if validation["exists"]:
            if validation["has_sessions"]:
                status_parts = []
                if validation["completed_sessions"] > 0:
                    status_parts.append(f"✅ {validation['completed_sessions']} completed")
                if validation["in_progress_sessions"] > 0:
                    status_parts.append(f"⏳ {validation['in_progress_sessions']} in progress")

                status_text = ", ".join(status_parts) if status_parts else "No sessions"

                validation_msg = (
                    f"📊 *DR History:*\n"
                    f"• Found in: {', '.join(p.upper() for p in validation['projects'])}\n"
                    f"• Sessions: {status_text}\n"
                    f"• Status: 🆕 *NEW SUBMISSION* for {project.upper()}\n\n"
                )
        else:
            validation_msg = f"📊 *Status:* 🆕 *FRESH SUBMISSION* (first time for this DR)\n\n"

        # Check for existing location in database
        existing_location = await self._get_dr_location(dr_number, project)

        location_msg = ""
        if existing_location:
            location_msg = (
                f"📍 *Previous Location Found:*\n"
                f"{existing_location['address']}\n\n"
            )

        # Build location instruction based on project type
        if is_test_project:
            location_instruction = (
                f"📍 *Location Step (Optional for Test)*\n\n"
                f"Please share your current location:\n\n"
                f"1️⃣ Tap the 📎 (attachment) button\n"
                f"2️⃣ Select 'Location'\n"
                f"3️⃣ Share your current location\n\n"
                f"💡 *Test Mode:* You can skip this and send Step 1 photo directly."
            )
        else:
            location_instruction = (
                f"📍 *Location Verification Required*\n\n"
                f"Before starting verification, please share your current location:\n\n"
                f"1️⃣ Tap the 📎 (attachment) button\n"
                f"2️⃣ Select 'Location'\n"
                f"3️⃣ Share your current location\n\n"
                f"This ensures you're at the correct DR site."
            )

        return (
            f"✅ *Verification Started*\n\n"
            f"{project_indicator}"
            f"*DR Number:* {dr_number}\n"
            f"*Project:* {project_icon} {project.upper()}\n\n"
            f"{validation_msg}"
            f"{location_msg}"
            f"{location_instruction}"
        )

    async def _load_session_from_db(self, dr_number: str, chat_id: str) -> Optional[VerificationSession]:
        """Load session from database (fallback if JSON file doesn't exist)."""
        if not self.db_pool:
            return None

        try:
            async with self.db_pool.acquire() as conn:
                # Get session from database
                row = await conn.fetchrow(
                    """
                    SELECT id, dr_number, project, current_step,
                           location_verified, current_latitude, current_longitude, current_address,
                           started_at, last_activity, completion_state
                    FROM dr_verification_sessions
                    WHERE dr_number = $1 AND completion_state = 'in_progress'
                    ORDER BY started_at DESC
                    LIMIT 1
                    """,
                    dr_number
                )

                if not row:
                    return None

                # Reconstruct session object
                session = VerificationSession(
                    dr_number=row['dr_number'],
                    project=row['project'],
                    chat_id=chat_id,
                    current_step=row['current_step'],
                    started_at=row['started_at'],
                    last_activity=row['last_activity'] or row['started_at'],
                    location_verified=row['location_verified'],
                    current_latitude=row['current_latitude'],
                    current_longitude=row['current_longitude'],
                    current_address=row['current_address'],
                    db_session_id=str(row['id'])
                )

                logger.info(f"✅ Loaded session for {dr_number} from database (step {session.current_step})")
                return session

        except Exception as e:
            logger.error(f"Failed to load session from database: {e}")
            return None

    async def _resume_session(self, dr_number: str, chat_id: str) -> str:
        """Resume a previous session."""
        # Check if already active
        if chat_id in self.sessions and self.sessions[chat_id].dr_number == dr_number:
            return "✅ Session already active. Use `/dr status` to check progress."

        # Try to load from JSON file first
        file_path = self._get_session_file_path(dr_number, chat_id)
        session = None

        if file_path.exists():
            session = self._load_session(file_path)
            if session:
                logger.info(f"Loaded session for {dr_number} from JSON file")

        # If JSON file doesn't exist or failed to load, try database
        if not session:
            session = await self._load_session_from_db(dr_number, chat_id)
            if not session:
                return (
                    f"❌ No saved session found for DR {dr_number}.\n\n"
                    f"Use `/dr list` to see your sessions or `/dr {dr_number}` to start new."
                )

        # Check if already completed
        if session.current_step > 11:
            return (
                f"✅ DR {dr_number} is already completed!\n\n"
                f"Started: {session.started_at.strftime('%Y-%m-%d %H:%M')}\n"
                f"All 12 steps verified.\n\n"
                f"Use `/dr {dr_number}` to start a fresh verification."
            )

        # End any existing session
        if chat_id in self.sessions:
            self._end_session(chat_id)

        # Resume session
        session.chat_id = chat_id  # Update chat_id in case it changed
        session.update_activity()
        self.sessions[chat_id] = session

        # Update last_activity in database
        if self.db_pool:
            try:
                async with self.db_pool.acquire() as conn:
                    await conn.execute(
                        """
                        UPDATE dr_verification_sessions
                        SET last_activity = NOW()
                        WHERE dr_number = $1 AND completion_state = 'in_progress'
                        """,
                        dr_number
                    )
            except Exception as e:
                logger.error(f"Failed to update last_activity: {e}")

        # Get detailed progress from database
        db_progress = await self._get_session_progress(session.dr_number, session.project)

        # CRITICAL: Use the HIGHER of session file step or database step
        # Session file tracks where user left off (may not be in DB yet)
        # Database tracks verified steps (authoritative for completed work)
        session_step = session.current_step
        db_step = db_progress["current_step"]

        if session_step > db_step:
            # Session file has more progress - user was mid-workflow
            logger.info(f"Resuming from session file step {session_step} (DB shows step {db_step})")
            # Keep session.current_step as-is from loaded file
        else:
            # Database has more progress - use DB step
            session.current_step = db_step

        self._save_session(session)

        step_info = VERIFICATION_STEPS[session.current_step]

        # Calculate progress - use SESSION DATA if DB is empty
        # session.step_results contains {step_num: {accepted: bool, ...}} for accepted steps
        # session.auto_advanced_steps contains steps that were auto-advanced (3 failures)
        session_accepted = [int(s) for s, r in session.step_results.items() if r.get("accepted")]
        session_auto_advanced = list(session.auto_advanced_steps)
        # All completed steps = accepted + auto-advanced (both count as "done")
        session_completed = sorted(set(session_accepted + session_auto_advanced))
        db_completed = db_progress["completed_steps"]

        # Use whichever has more completed steps (session file may have more than DB)
        if len(session_completed) >= len(db_completed):
            completed_steps = session_completed
            incomplete_steps = [s for s in range(1, 12) if s not in completed_steps]
            auto_advanced = session_auto_advanced
            logger.info(f"Using session file progress: {len(completed_steps)} steps completed (accepted: {session_accepted}, auto-advanced: {session_auto_advanced})")
        else:
            completed_steps = db_completed
            incomplete_steps = db_progress["incomplete_steps"]
            auto_advanced = db_progress["auto_advanced_steps"]
            logger.info(f"Using database progress: {len(completed_steps)} steps completed")

        completed_count = len(completed_steps)
        progress_pct = int((completed_count / 11) * 100)

        # Build status message with project indicator
        project_lower = session.project.lower()
        if project_lower == "test":
            project_icon = "🧪"
            project_indicator = "🧪 *TEST MODE*\n\n"
        elif project_lower == "lawley":
            project_icon = "🏗️"
            project_indicator = f"🏗️ *LAWLEY PROJECT*\n\n"
        elif project_lower == "mohadin":
            project_icon = "🏗️"
            project_indicator = f"🏗️ *MOHADIN PROJECT*\n\n"
        elif project_lower == "mamelodi":
            project_icon = "🏗️"
            project_indicator = f"🏗️ *MAMELODI PROJECT*\n\n"
        else:
            project_icon = "🏗️"
            project_indicator = f"🏗️ *{session.project.upper()} PROJECT*\n\n"

        # Build progress summary
        progress_msg = f"📊 *Progress:* {completed_count}/11 steps ({progress_pct}%)\n"

        if completed_steps:
            completed_str = ", ".join(str(s) for s in completed_steps)
            progress_msg += f"✅ *Completed:* Steps {completed_str}\n"

        if auto_advanced:
            auto_str = ", ".join(str(s) for s in auto_advanced)
            progress_msg += f"⚠️ *Auto-Advanced:* Steps {auto_str} (require review)\n"

        if incomplete_steps:
            incomplete_str = ", ".join(str(s) for s in incomplete_steps)
            progress_msg += f"⏳ *Remaining:* Steps {incomplete_str}\n"

        instructions = step_info.get('instructions', '')

        return (
            f"🔄 *Session Resumed*\n\n"
            f"{project_indicator}"
            f"*DR Number:* {session.dr_number}\n"
            f"*Project:* {project_icon} {session.project.upper()}\n"
            f"*Started:* {session.started_at.strftime('%Y-%m-%d %H:%M')}\n\n"
            f"{progress_msg}\n"
            f"📸 *Current Step {session.current_step}/11:* {step_info['name']}\n"
            f"_{step_info['description']}_\n\n"
            f"{instructions}\n\n"
            f"📤 **Send the photo when ready.**"
        )

    def _list_sessions(self, chat_id: str) -> str:
        """List all sessions for the user with enhanced visuals."""
        sessions = self._get_user_sessions(chat_id)

        if not sessions:
            return (
                "📋 *YOUR SESSIONS*\n"
                "━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                "📭 *No Sessions Found*\n\n"
                "You don't have any saved sessions.\n\n"
                "🆕 *Start a new verification:*\n"
                "`/dr <number> <project>`\n\n"
                "Example: `/dr 1234567 lawley`"
            )

        # Sort by last activity (most recent first)
        sessions.sort(key=lambda s: s.last_activity, reverse=True)

        # Count by status
        active_count = 0
        paused_count = 0
        completed_count = 0

        for s in sessions:
            if s.current_step > 11:
                completed_count += 1
            elif chat_id in self.sessions and self.sessions[chat_id].dr_number == s.dr_number:
                active_count += 1
            else:
                paused_count += 1

        # Build header with stats
        lines = [
            "📋 *YOUR SESSIONS*",
            "━━━━━━━━━━━━━━━━━━━━━━━━━\n",
            f"🔵 Active: {active_count} | ⏸️ Paused: {paused_count} | ✅ Done: {completed_count}\n"
        ]

        for session in sessions[:10]:  # Limit to 10 most recent
            # Calculate progress
            completed_steps = session.current_step - 1
            progress_pct = int((completed_steps / 11) * 100)

            # Visual progress bar (mini version)
            filled = int(progress_pct / 10)
            progress_mini = "▓" * filled + "░" * (10 - filled)

            # Status indicator
            if session.current_step > 11:
                status_icon = "✅"
                status_text = "Complete"
            elif chat_id in self.sessions and self.sessions[chat_id].dr_number == session.dr_number:
                status_icon = "🔵"
                status_text = "Active"
            else:
                status_icon = "⏸️"
                status_text = "Paused"

            # Project indicator
            project_lower = session.project.lower()
            project_icons = {
                "test": "🧪",
                "lawley": "🏗️",
                "mohadin": "🏗️",
                "mamelodi": "🏗️",
                "velocity": "🚀"
            }
            project_icon = project_icons.get(project_lower, "📋")

            # Time info - relative
            elapsed = datetime.utcnow() - session.last_activity
            if elapsed.days > 0:
                time_ago = f"{elapsed.days}d ago"
            elif elapsed.seconds > 3600:
                time_ago = f"{elapsed.seconds // 3600}h ago"
            elif elapsed.seconds > 60:
                time_ago = f"{elapsed.seconds // 60}m ago"
            else:
                time_ago = "just now"

            # QA review indicator
            qa_indicator = ""
            if session.auto_advanced_steps:
                qa_indicator = f" ⚠️{len(session.auto_advanced_steps)}"

            lines.append(
                f"\n{status_icon} `{session.dr_number}`{qa_indicator}\n"
                f"{project_icon} {session.project.upper()} • {progress_mini} {progress_pct}%\n"
                f"📍 Step {session.current_step}/11 • 🕐 {time_ago}"
            )

        # Footer with commands
        lines.append("\n" + "━" * 25)
        lines.append("\n💡 *Quick Actions:*")
        lines.append("• `/dr resume <number>` - Resume session")
        lines.append("• `/dr <number>` - Start new DR")

        if len(sessions) > 10:
            lines.append(f"\n_Showing 10 of {len(sessions)} sessions_")

        return "\n".join(lines)

    def _get_session_status(self, chat_id: str) -> str:
        """Get current session status with visual progress bar."""
        session = self.sessions.get(chat_id)
        if not session:
            return (
                "❌ *No Active Session*\n\n"
                "Start a new verification with:\n"
                "`/dr <number> <project>`\n\n"
                "Example: `/dr 1234567 lawley`"
            )

        step_info = VERIFICATION_STEPS.get(session.current_step)
        attempts = session.get_attempts(session.current_step)
        completed_steps = session.current_step - 1
        passed_steps = completed_steps - len(session.auto_advanced_steps)

        # Calculate time elapsed
        elapsed = datetime.utcnow() - session.started_at
        elapsed_mins = int(elapsed.total_seconds() // 60)
        elapsed_secs = int(elapsed.total_seconds() % 60)

        # Build visual progress bar (11 steps)
        progress_bar = ""
        step_icons = {
            1: "🏠", 2: "🔌", 3: "📍", 4: "🚪", 5: "🧱",
            6: "📦", 7: "⚡", 8: "🔖", 9: "🔋", 10: "🛠️", 11: "💚"
        }

        for step in range(1, 12):
            if step < session.current_step:
                if step in session.auto_advanced_steps:
                    progress_bar += "⚠️"  # Auto-advanced (needs review)
                else:
                    progress_bar += "✅"  # Passed
            elif step == session.current_step:
                progress_bar += "👉"  # Current
            else:
                progress_bar += "⬜"  # Pending

        # Test mode indicator
        mode_indicator = ""
        if session.project == "test":
            mode_indicator = "🧪 *TEST MODE*\n\n"

        # Project emoji
        project_emoji = {
            "lawley": "🏗️",
            "mohadin": "🏗️",
            "mamelodi": "🏗️",
            "velocity": "🚀",
            "test": "🧪"
        }.get(session.project.lower(), "📋")

        status = (
            f"📊 *SESSION STATUS*\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{mode_indicator}"
            f"*DR:* `{session.dr_number}`\n"
            f"*Project:* {project_emoji} {session.project.upper()}\n"
            f"*Time:* {elapsed_mins}m {elapsed_secs}s\n\n"

            f"*PROGRESS*\n"
            f"{progress_bar}\n"
            f"Step {session.current_step}/11\n\n"

            f"✅ Passed: {passed_steps}\n"
            f"⚠️ For Review: {len(session.auto_advanced_steps)}\n"
            f"⬜ Remaining: {11 - completed_steps}\n\n"
        )

        # Add detailed step-by-step progress
        status += f"{self._get_progress_summary(session, highlight_step=session.current_step)}\n\n"

        # Current step info
        if step_info:
            icon = step_icons.get(session.current_step, "📸")
            critical = "⚠️ *CRITICAL*" if step_info.get('critical') else ""

            # Show sub-step if multi-photo
            sub_step_info = ""
            if step_info.get('multi_photo'):
                current_sub = session.get_current_sub_step(session.current_step) or 'A'
                captured = session.get_captured_elements(session.current_step)
                all_required = step_info.get('all_required_elements', [])
                remaining = [e for e in all_required if e not in captured]
                sub_step_info = f"\n📋 Sub-step: {session.current_step}{current_sub}"
                if captured:
                    sub_step_info += f"\n✅ Captured: {', '.join(captured)}"
                if remaining:
                    sub_step_info += f"\n🔍 Needed: {', '.join(remaining)}"

            # Attempt indicator with visual
            attempt_visual = "🔘" * attempts + "⚪" * (3 - attempts)

            status += (
                f"*CURRENT STEP*\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"{icon} *Step {session.current_step}: {step_info['name']}* {critical}\n"
                f"Attempts: {attempt_visual} ({attempts}/3)"
                f"{sub_step_info}\n"
            )

        # Steps needing review
        if session.auto_advanced_steps:
            steps_str = ", ".join(str(s) for s in session.auto_advanced_steps)
            status += f"\n⚠️ *Steps for QA review:* {steps_str}"

        # Location info if available
        if session.current_address:
            status += f"\n\n📍 *Location:* {session.current_address[:50]}..."

        return status

    async def _skip_current_step(self, chat_id: str) -> str:
        """Skip current step (counts as failure)."""
        session = self.sessions.get(chat_id)
        if not session:
            return "❌ No active session. Start with /dr <number>"

        # 🚫 BLOCK SKIPPING LOCATION STAGE (before Step 1)
        # Location Stage is separate from Step 1 (first photo)
        if session.waiting_for_location and not session.location_verified:
            is_test_project = session.project.lower() == "test"

            if is_test_project:
                # TEST MODE: Allow skipping location stage
                session.waiting_for_location = False
                session.location_verified = False  # Mark as skipped, not verified
                self._save_session(session)
                logger.info(f"DR {session.dr_number}: TEST MODE - Location stage skipped via /dr skip")

                # Get Step 1 info for the prompt
                step_info = VERIFICATION_STEPS[1]
                instructions = step_info.get('instructions', '')

                return (
                    f"📍 *Location Stage Skipped (Test DR)*\n\n"
                    f"📸 *Step 1/11:* {step_info['name']}\n"
                    f"_{step_info['description']}_\n\n"
                    f"{instructions}\n\n"
                    f"📤 **Send the photo when ready.**"
                )

            # REAL DRs: Cannot skip location
            return (
                "❌ *Cannot Skip Location Stage*\n\n"
                "*Location verification is required for real DRs.*\n\n"
                "📋 *Options:*\n"
                "1️⃣ Share your GPS location (tap 📎 → Location)\n"
                "2️⃣ Enter manual address if GPS unavailable\n\n"
                "💡 *To share location:*\n"
                "• Tap the 📎 (attachment) button\n"
                "• Select 'Location'\n"
                "• Share your current location\n\n"
                "💡 *If GPS not working:*\n"
                "Use `/address <street address>` to manually enter location\n"
                "Example: `/address 123 Main Street, Pretoria`"
            )

        # Treat as 3 failed attempts
        session.step_attempts[session.current_step] = 3
        session.auto_advanced_steps.append(session.current_step)
        session.update_activity()
        self._save_session(session)  # Save skip action

        return await self._advance_to_next_step(chat_id, "Manually skipped by technician")

    async def _go_back_step(self, chat_id: str) -> str:
        """Go back to previous incomplete step (passed steps are locked)."""
        session = self.sessions.get(chat_id)
        if not session:
            return "❌ No active session. Start with /dr <number>"

        # Find incomplete steps BEFORE current
        incomplete_steps = self._get_incomplete_steps(session)
        earlier_incomplete = [s for s in incomplete_steps if s < session.current_step]

        # 🚫 BLOCK if no earlier incomplete steps
        if not earlier_incomplete:
            incomplete_str = ", ".join(str(s) for s in incomplete_steps) if incomplete_steps else "None"
            return (
                "❌ *Cannot Go Back*\n\n"
                f"No earlier incomplete steps available.\n"
                f"Passed steps are locked and cannot be re-submitted.\n\n"
                f"📋 *Incomplete steps:* {incomplete_str}\n\n"
                f"Use `/dr skip` to move forward or `/dr end` to end the session."
            )

        # Go back to the nearest incomplete step before current
        previous_step = max(earlier_incomplete)  # Closest incomplete step

        # Handle multi-photo steps (2, 4, 5) - go back to sub-step A
        if previous_step in [2, 4, 5]:
            session.current_sub_step = "A"

        # Clear current step's attempts (only if it's not already passed)
        if session.current_step not in session.step_results:
            session.step_attempts[session.current_step] = 0
            if session.current_step in session.auto_advanced_steps:
                session.auto_advanced_steps.remove(session.current_step)

        # Clear previous step's attempts so it can be re-submitted
        session.step_attempts[previous_step] = 0
        if previous_step in session.auto_advanced_steps:
            session.auto_advanced_steps.remove(previous_step)

        # Update current step
        session.current_step = previous_step
        session.update_activity()
        self._save_session(session)

        # Get step info for the previous step
        step_info = VERIFICATION_STEPS.get(previous_step)
        if not step_info:
            return f"❌ Error: Step {previous_step} not found"

        # Build response with step instructions
        if session.project.lower() == "test":
            project_indicator = "🧪 *TEST MODE*\n\n"
        else:
            project_indicator = f"🏗️ *{session.project.upper()} PROJECT*\n\n"

        # Check if this is a multi-photo step
        multi_photo_note = ""
        if previous_step in [2, 4, 5]:
            multi_photo_note = "\n\n📸 *Note:* This step requires multiple photos (A, B, C). Starting from A."

        # Generate progress summary
        progress_summary = self._get_progress_summary(session, highlight_step=previous_step)

        return (
            f"⬅️ *Returned to Step {previous_step}*\n\n"
            f"{project_indicator}"
            f"*DR:* `{session.dr_number}`\n\n"
            f"{progress_summary}\n\n"
            f"📸 *Step {previous_step}:* {step_info['name']}\n"
            f"{step_info['description']}\n\n"
            f"📋 *Instructions:*\n{step_info['instructions']}"
            f"{multi_photo_note}\n\n"
            f"📤 Send the photo when ready."
        )

    def _get_progress_summary(self, session, highlight_step: int = None) -> str:
        """Generate a visual progress summary of all steps.

        Args:
            session: The verification session
            highlight_step: Optional step number to highlight (e.g., current step)

        Returns:
            Formatted string showing status of all steps
        """
        lines = ["📊 *Progress Summary:*"]

        for step_num in range(1, 12):
            step_info = VERIFICATION_STEPS.get(step_num, {})
            step_name = step_info.get('name', f'Step {step_num}')[:20]  # Truncate long names

            # Determine status
            if step_num in session.step_results:
                # Step was passed (photo accepted)
                status = "✅"
                status_text = "Passed"
            elif step_num in session.auto_advanced_steps:
                # Step was skipped
                status = "⏭️"
                status_text = "Skipped"
            elif step_num == session.current_step:
                # Current step
                status = "📍"
                status_text = "Current"
            elif step_num < session.current_step:
                # Step before current but not in results - might have been cleared
                status = "🔄"
                status_text = "Redo"
            else:
                # Future step
                status = "⬜"
                status_text = "Pending"

            # Highlight if requested
            if highlight_step and step_num == highlight_step:
                line = f"  {status} *Step {step_num}:* {step_name} ← _{status_text}_"
            else:
                line = f"  {status} Step {step_num}: {step_name}"

            lines.append(line)

        return "\n".join(lines)

    def _get_incomplete_steps(self, session) -> List[int]:
        """Get list of steps that are NOT complete (not passed and not skipped).

        Args:
            session: The verification session

        Returns:
            List of step numbers that need completion (sorted)
        """
        incomplete = []
        for step_num in range(1, 12):
            # Step is complete if it's in step_results with accepted=True
            if step_num in session.step_results:
                result = session.step_results[step_num]
                if result.get("accepted", False):
                    continue  # Step passed - skip

            # Step is also "done" if it was auto-advanced (skipped due to 3 failures)
            # But we might want user to redo these - for now count as incomplete
            if step_num in session.auto_advanced_steps:
                incomplete.append(step_num)  # Include skipped steps as incomplete
                continue

            # Step not passed and not skipped = incomplete
            incomplete.append(step_num)

        return sorted(incomplete)

    def _build_resume_message(self, session, incomplete_steps: List[int] = None) -> str:
        """Build the session resume message with progress summary.

        Args:
            session: The verification session
            incomplete_steps: Optional list of incomplete steps (if resuming from completed)

        Returns:
            Formatted resume message
        """
        if session.project.lower() == "test":
            project_indicator = "🧪 *TEST MODE*\n\n"
        else:
            project_indicator = f"🏗️ *{session.project.upper()} PROJECT*\n\n"

        # Check if waiting for location
        if session.waiting_for_location:
            if session.project.lower() == "test":
                return (
                    f"📂 *Session Resumed*\n\n"
                    f"{project_indicator}"
                    f"*DR:* `{session.dr_number}`\n\n"
                    f"📍 *Location Stage (Optional for Test)*\n\n"
                    f"Share your location or type `/address` to enter manually.\n\n"
                    f"💡 Test Mode: You can skip this and send Step 1 photo directly."
                )
            else:
                return (
                    f"📂 *Session Resumed*\n\n"
                    f"{project_indicator}"
                    f"*DR:* `{session.dr_number}`\n\n"
                    f"📍 *Location Verification Required*\n\n"
                    f"Please share your current GPS location or type `/address` to enter manually."
                )

        # Build progress summary
        progress = self._get_progress_summary(session, highlight_step=session.current_step)

        # Get current step info
        step_info = VERIFICATION_STEPS.get(session.current_step, {})
        step_name = step_info.get('name', f'Step {session.current_step}')

        # Calculate completion stats
        passed_count = sum(1 for s in session.step_results.values() if s.get("accepted", False))
        skipped_count = len(session.auto_advanced_steps)

        # Different message for incomplete resumption vs regular resumption
        if incomplete_steps:
            incomplete_str = ", ".join(str(s) for s in incomplete_steps)
            return (
                f"📂 *Session Resumed - Incomplete Steps*\n\n"
                f"{project_indicator}"
                f"*DR:* `{session.dr_number}`\n"
                f"*Passed:* {passed_count}/11 | *Skipped:* {skipped_count}\n\n"
                f"⚠️ *Steps needing photos:* {incomplete_str}\n\n"
                f"{progress}\n\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"📸 *Current Step {session.current_step}/11:* {step_name}\n"
                f"{step_info.get('description', '')}\n\n"
                f"📋 *Instructions:*\n{step_info.get('instructions', '')}\n\n"
                f"📤 Send the photo when ready.\n\n"
                f"💡 Already-passed steps are locked. Only incomplete steps accept photos."
            )
        else:
            return (
                f"📂 *Session Resumed*\n\n"
                f"{project_indicator}"
                f"*DR:* `{session.dr_number}`\n"
                f"*Progress:* Step {session.current_step}/11\n\n"
                f"{progress}\n\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"📸 *Current Step {session.current_step}:* {step_name}\n"
                f"{step_info.get('description', '')}\n\n"
                f"📋 *Instructions:*\n{step_info.get('instructions', '')}\n\n"
                f"📤 Send the photo when ready."
            )

    def _end_session(self, chat_id: str) -> str:
        """End current session."""
        session = self.sessions.get(chat_id)
        if not session:
            return "❌ No active session."

        # Save session before ending
        session.update_activity()
        self._save_session(session)

        # Remove from active sessions
        self.sessions.pop(chat_id, None)

        completed = session.current_step - 1

        summary = (
            f"🏁 *Session Ended*\n\n"
            f"*DR:* {session.dr_number}\n"
            f"*Steps completed:* {completed}/11\n"
            f"*Auto-advanced:* {len(session.auto_advanced_steps)}\n"
        )

        if session.auto_advanced_steps:
            summary += f"⚠️ *Steps needing manual review:* {len(session.auto_advanced_steps)}"

        return summary

    async def handle_photo(
        self,
        photo_file_id: str,
        chat_id: str,
        caption: Optional[str] = None
    ) -> str:
        """
        Handle incoming photo from technician.

        Downloads photo, sends to vision model for evaluation,
        returns result.

        Args:
            photo_file_id: Telegram file ID for the photo
            chat_id: Telegram chat ID
            caption: Optional photo caption

        Returns:
            Verification result message
        """
        session = self.sessions.get(chat_id)
        if not session:
            return (
                "❌ No active session.\n\n"
                "Start with: /dr <number>\n"
                "Example: /dr 123456"
            )

        # 🔒 Check if current step was already passed - don't allow re-upload
        step_number = session.current_step
        if step_number in session.step_results:
            result = session.step_results[step_number]
            if result.get("accepted", False):
                # Step was already passed - find next incomplete step
                incomplete_steps = self._get_incomplete_steps(session)
                if incomplete_steps:
                    next_step = incomplete_steps[0]
                    next_step_info = VERIFICATION_STEPS.get(next_step, {})
                    return (
                        f"🔒 *Step {step_number} Already Passed*\n\n"
                        f"This step was already verified successfully.\n\n"
                        f"📸 *Next incomplete step:* Step {next_step}/11 - {next_step_info.get('name', 'Unknown')}\n\n"
                        f"Use `/dr skip` to move to the next incomplete step,\n"
                        f"or use `/dr back` to navigate."
                    )
                else:
                    return (
                        f"✅ *All Steps Complete!*\n\n"
                        f"DR `{session.dr_number}` has been fully verified.\n"
                        f"All 11 steps have passed photo verification."
                    )

        # 📍 LOCATION VERIFICATION CHECK - Before processing any photos
        if session.waiting_for_location and not session.location_verified:
            is_test_project = session.project.lower() == "test"

            if is_test_project:
                # TEST MODE: Auto-proceed but log that location was skipped
                session.waiting_for_location = False
                session.location_verified = False  # Mark as NOT verified (skipped)
                self._save_session(session)

                logger.info(
                    f"DR {session.dr_number}: TEST MODE - Location step skipped, proceeding to Step 1"
                )

                # Show reminder but continue processing
                # Note: We don't return here - we continue to process the photo
                # The reminder will be included in the response
            else:
                # PRODUCTION MODE: Block and require location first
                return (
                    "📍 *Location Required First*\n\n"
                    "Before submitting photos, please share your current location:\n\n"
                    "1️⃣ Tap the 📎 (attachment) button\n"
                    "2️⃣ Select 'Location'\n"
                    "3️⃣ Share your current location\n\n"
                    "This ensures you're at the correct DR site.\n\n"
                    "💡 *Alternative:* Use `/address <full address>` to enter manually."
                )

        step_number = session.current_step
        step_info = VERIFICATION_STEPS.get(step_number)

        if not step_info:
            return (
                "✅ *Session already complete!*\n\n"
                f"DR `{session.dr_number}` has been fully verified.\n\n"
                "To start a new verification, use:\n"
                "`/dr <number>`"
            )

        # Check if this is a multi-photo step (Step 2)
        is_multi_photo = step_info.get("multi_photo", False)
        current_sub_step = None

        if is_multi_photo:
            # Determine current sub-step
            current_sub_step = session.get_current_sub_step(step_number)
            if not current_sub_step:
                # First time on this step, start with 'A'
                current_sub_step = 'A'
                session.set_current_sub_step(step_number, current_sub_step)

            # Use sub-step specific attempts
            attempts = session.increment_attempts(step_number, current_sub_step)

            logger.info(
                f"Processing photo for DR {session.dr_number} "
                f"step {step_number}{current_sub_step} (attempt {attempts}/3)"
            )
        else:
            # Regular single-photo step
            attempts = session.increment_attempts(step_number)

            logger.info(
                f"Processing photo for DR {session.dr_number} "
                f"step {step_number} (attempt {attempts}/3)"
            )

        session.update_activity()
        self._save_session(session)  # Save attempt count

        # Download photo from Telegram
        photo_data = await self._download_photo(photo_file_id)
        if not photo_data:
            return "❌ Failed to download photo. Please try again."

        # 📍 STEP 1 LOCATION VERIFICATION (FLEXIBLE)
        if step_number == 1:
            # Check if location was already verified (manual address or previous GPS)
            if session.location_verified:
                # Location already provided, skip GPS extraction
                logger.info(
                    f"DR {session.dr_number}: Location already verified - "
                    f"{session.current_address or 'via coordinates'}"
                )
                # Continue with photo verification below
            else:
                # Try to extract GPS from photo (optional - not all cameras support this)
                gps_data = self._extract_gps_from_exif(photo_data)

                if not gps_data:
                    # GPS missing from photo - suggest manual address entry
                    logger.info(f"DR {session.dr_number}: No GPS in Step 1 photo (camera may not support GPS metadata)")
                    return (
                        "📍 *Location Required*\n\n"
                        "Your camera doesn't include GPS data in the photo metadata. "
                        "This is normal for many cameras.\n\n"
                        "📋 *Please provide the installation address:*\n\n"
                        "Use: `/address <full street address>`\n"
                        "Example: `/address 123 Main Street, Pretoria, 0001`\n\n"
                        "After entering the address, resubmit this Step 1 photo.\n\n"
                        "💡 *Note:* If your camera supports GPS, you can also enable Location Services "
                        "and retake the photo with GPS enabled."
                    )

                # Check GPS accuracy (must be ≤25m if using GPS)
                gps_accuracy = gps_data.get("accuracy", 999.0)
                if gps_accuracy > 25.0:
                    # GPS accuracy too poor - suggest manual address as easier option
                    logger.info(
                        f"DR {session.dr_number}: GPS accuracy {gps_accuracy}m exceeds 25m threshold - suggesting manual address"
                    )
                    return (
                        f"⚠️ *GPS Signal Too Weak*\n\n"
                        f"*Current accuracy:* {gps_accuracy:.1f}m\n"
                        f"*Required:* ≤25m\n\n"
                        f"📋 *Recommended: Use Manual Address*\n\n"
                        f"Use: `/address <full street address>`\n"
                        f"Example: `/address 123 Main Street, Pretoria, 0001`\n\n"
                        f"Then resubmit this Step 1 photo.\n\n"
                        f"💡 *Alternatively:* Move to an open area and retake the photo "
                        f"for better GPS signal."
                    )

                # GPS valid! Store in session
                session.current_latitude = gps_data["latitude"]
                session.current_longitude = gps_data["longitude"]
                session.gps_accuracy = gps_accuracy
                session.location_verified = True

                # 📍 GPS PROXIMITY VALIDATION (Anti-Fraud) - Skip if disabled
                if self.skip_gps_validation:
                    logger.info(
                        f"DR {session.dr_number}: GPS proximity validation SKIPPED "
                        f"(SKIP_GPS_VALIDATION=true)"
                    )
                    session.proximity_validated = True  # Mark as passed to avoid future checks
                elif session.expected_latitude and session.expected_longitude:
                    # Check if technician is at correct DR location
                    proximity_result = await self._validate_gps_proximity(
                        submitted_lat=gps_data["latitude"],
                        submitted_lon=gps_data["longitude"],
                        expected_lat=session.expected_latitude,
                        expected_lon=session.expected_longitude,
                        threshold_meters=25.0  # 25m maximum distance
                    )

                    if not proximity_result["valid"]:
                        # Technician is too far from expected DR location!
                        distance_m = proximity_result["distance"]
                        threshold_m = proximity_result["threshold"]

                        logger.warning(
                            f"DR {session.dr_number}: GPS proximity validation FAILED - "
                            f"User=({gps_data['latitude']:.6f}, {gps_data['longitude']:.6f}) vs "
                            f"Expected=({session.expected_latitude:.6f}, {session.expected_longitude:.6f}), "
                            f"Distance {distance_m:.1f}m exceeds {threshold_m}m threshold"
                        )

                        return (
                            f"❌ *Location Mismatch - Too Far from DR Site*\n\n"
                            f"*Your Location:* `{gps_data['latitude']:.6f}, {gps_data['longitude']:.6f}`\n\n"
                            f"*Expected DR Location:*\n{session.expected_address or 'Unknown'}\n"
                            f"GPS: `{session.expected_latitude:.6f}, {session.expected_longitude:.6f}`\n\n"
                            f"📏 *Distance:* {distance_m:.1f}m\n"
                            f"📏 *Maximum Allowed:* {threshold_m}m\n\n"
                            f"⚠️ *You are too far from the DR site!*\n\n"
                            f"📋 *Please:*\n"
                            f"1️⃣ Verify you are at DR `{session.dr_number}`\n"
                            f"2️⃣ Move to the correct DR location\n"
                            f"3️⃣ Retake the photo when you arrive\n\n"
                            f"💡 *If this is the correct location:*\n"
                            f"Contact your supervisor - the DR address in the system may be incorrect.\n\n"
                            f"🚫 *Cannot proceed* - Location verification is mandatory for fraud prevention."
                        )

                    # Proximity validated successfully
                    session.proximity_validated = True
                    logger.info(
                        f"DR {session.dr_number}: GPS proximity validated - "
                        f"Distance {proximity_result['distance']:.1f}m within {threshold_m}m threshold"
                    )
                else:
                    # No expected location available (1Map didn't have coordinates)
                    logger.info(
                        f"DR {session.dr_number}: GPS proximity validation SKIPPED "
                        f"(no expected location from 1Map)"
                    )

                # Geocode coordinates to get address
                current_address = await self._geocode_coordinates(
                    gps_data["latitude"],
                    gps_data["longitude"]
                )

                if current_address:
                    session.current_address = current_address
                else:
                    session.current_address = (
                        f"{gps_data['latitude']:.6f}, {gps_data['longitude']:.6f}"
                    )

                # Save GPS data to database
                if hasattr(session, 'db_session_id') and session.db_session_id:
                    await self._save_dr_location(
                        dr_number=session.dr_number,
                        project=session.project,
                        latitude=gps_data["latitude"],
                        longitude=gps_data["longitude"],
                        address=session.current_address
                    )

                self._save_session(session)

                logger.info(
                    f"DR {session.dr_number}: GPS verified - "
                    f"({gps_data['latitude']:.6f}, {gps_data['longitude']:.6f}), "
                    f"accuracy {gps_accuracy:.1f}m, "
                    f"address: {session.current_address}"
                )

        # Send to vision model for evaluation (with sub-step if multi-photo)
        result = await self._evaluate_photo(
            photo_data=photo_data,
            step_number=step_number,
            step_info=step_info,
            dr_number=session.dr_number,
            sub_step=current_sub_step,  # Pass sub-step for multi-photo steps
            project=session.project  # Pass project for Step 11 test mode detection
        )

        # Save for training data
        await self._save_training_data(
            photo_data=photo_data,
            dr_number=session.dr_number,
            step_number=step_number,
            result=result
        )

        if result["accepted"]:
            # Photo accepted
            session.step_results[step_number] = result

            # Extract elements found (for multi-photo steps)
            elements_found = result.get("elements_found", [])

            # Handle multi-photo step progression
            if is_multi_photo and current_sub_step:
                # Add elements to session tracking
                session.add_captured_elements(step_number, elements_found)

                # Get sub-step configuration
                sub_step_config = step_info.get("sub_steps", {}).get(current_sub_step, {})
                required_elements = sub_step_config.get("required_elements", [])
                all_required = step_info.get("all_required_elements", [])

                # Check if current sub-step requirements are met
                if required_elements:
                    # Strict requirement check
                    elements_captured_set = set(elements_found)
                    required_set = set(required_elements)

                    if not required_set.issubset(elements_captured_set):
                        # Requirements not met - treat as rejection
                        missing = required_set - elements_captured_set
                        missing_str = ", ".join(missing)

                        # Check if this was the 3rd attempt
                        if attempts >= 3:
                            # 3 strikes - advance to next sub-step
                            next_sub_step = None
                            if current_sub_step == 'A':
                                next_sub_step = 'B'
                            elif current_sub_step == 'B':
                                next_sub_step = 'C'

                            if next_sub_step:
                                session.set_current_sub_step(step_number, next_sub_step)
                                self._save_session(session)

                                next_sub_config = step_info.get("sub_steps", {}).get(next_sub_step, {})

                                feedback = (
                                    f"⚠️ *Step {step_number}{current_sub_step} Auto-Advanced*\n\n"
                                    f"*{sub_step_config.get('name', 'Unknown')}*\n\n"
                                    f"Maximum attempts (3) reached without required elements.\n"
                                    f"*Missing:* {missing_str}\n\n"
                                    f"📋 *Moving to Step {step_number}{next_sub_step}*\n"
                                    f"*{next_sub_config.get('name', 'Next photo')}*\n\n"
                                    f"{next_sub_config.get('prompt_instructions', 'Submit next photo')}\n\n"
                                    f"📸 *Please submit photo for Step {step_number}{next_sub_step}*"
                                )
                                return feedback
                            else:
                                # No more sub-steps - flag for review
                                session.auto_advanced_steps.append(step_number)
                                self._save_session(session)

                                feedback = (
                                    f"⚠️ *Step {step_number} Auto-Advanced*\n\n"
                                    f"Maximum sub-steps reached without all required elements.\n"
                                    f"*Missing:* {missing_str}\n\n"
                                    f"⚠️ **This step is flagged for MANUAL REVIEW.**\n\n"
                                    f"Moving to Step {step_number + 1}..."
                                )
                                # Advance to next step
                                return await self._advance_to_next_step(chat_id, feedback)

                        # Still have attempts left - show retry message
                        remaining = 3 - attempts
                        feedback = (
                            f"⚠️ *Partial Detection* - Step {step_number}{current_sub_step}\n\n"
                            f"*{sub_step_config.get('name', 'Unknown')}*\n\n"
                            f"*Elements detected:* {', '.join(elements_found) if elements_found else 'None'}\n"
                            f"*Missing required:* {missing_str}\n\n"
                            f"*Attempt:* {attempts}/3\n"
                            f"*Remaining:* {remaining}\n\n"
                            f"📸 Please retake showing: **{', '.join(required_elements)}**"
                        )
                        return feedback

                # Check if ALL required elements for this multi-photo step have been captured
                all_captured = session.get_captured_elements(step_number)
                all_captured_set = set(all_captured)
                all_required_set = set(all_required)

                if all_required_set.issubset(all_captured_set):
                    # All required elements captured! Complete this step
                    # Build dynamic element list based on step's requirements
                    element_display_names = {
                        # Step 2 elements
                        "pole": "Pole",
                        "dome_joint": "Dome Joint",
                        "cable_run": "Cable Run",
                        "connection_point": "Connection Point",
                        # Step 4 elements
                        "cable_entry_inside": "Cable Entry Inside",
                        "cable_routing": "Cable Routing",
                        "ont_location": "ONT Location",
                        # Step 5 elements
                        "mounting_bracket": "Mounting Bracket",
                        "wall_plug": "Wall Plug"
                    }

                    # Build element status lines dynamically
                    element_lines = []
                    for elem in all_required:
                        display_name = element_display_names.get(elem, elem.replace("_", " ").title())
                        if elem in all_captured_set:
                            element_lines.append(f"• {display_name}: ✅")
                        else:
                            element_lines.append(f"• {display_name}: ❌")

                    elements_status = "\n".join(element_lines)

                    success_msg = (
                        f"✅ *Step {step_number} COMPLETE*\n\n"
                        f"*All required elements captured:*\n"
                        f"{elements_status}\n\n"
                        f"*Photos submitted:* {len(session.current_sub_step.get(step_number, 'A'))}\n"
                        f"*Elements found in this photo:* {', '.join(elements_found)}"
                    )
                else:
                    # Sub-step complete, but need more photos
                    # Advance to next sub-step
                    next_sub_step = None
                    if current_sub_step == 'A':
                        next_sub_step = 'B'
                    elif current_sub_step == 'B':
                        next_sub_step = 'C'

                    if next_sub_step:
                        session.set_current_sub_step(step_number, next_sub_step)
                        self._save_session(session)

                        next_sub_config = step_info.get("sub_steps", {}).get(next_sub_step, {})

                        success_msg = (
                            f"✅ *Sub-Step {step_number}{current_sub_step} Complete*\n\n"
                            f"*Elements captured:* {', '.join(elements_found)}\n"
                            f"*Total elements so far:* {', '.join(all_captured)}\n\n"
                            f"📋 *Next: Step {step_number}{next_sub_step}*\n"
                            f"*{next_sub_config.get('name', 'Next photo')}*\n\n"
                            f"{next_sub_config.get('prompt_instructions', 'Submit next photo')}\n\n"
                            f"📸 *Please submit photo for Step {step_number}{next_sub_step}*"
                        )
                        return success_msg
                    else:
                        # No more sub-steps but still missing elements
                        missing = all_required_set - all_captured_set

                        # Flag for manual review
                        session.auto_advanced_steps.append(step_number)
                        self._save_session(session)

                        feedback = (
                            f"⚠️ *Step {step_number} Auto-Advanced*\n\n"
                            f"*Elements captured:* {', '.join(all_captured)}\n"
                            f"*Still missing:* {', '.join(missing)}\n\n"
                            f"Maximum sub-steps (2C) reached without all required elements.\n\n"
                            f"⚠️ **This step is flagged for MANUAL REVIEW.**\n\n"
                            f"Moving to Step {step_number + 1}..."
                        )
                        # Advance to next step
                        return await self._advance_to_next_step(chat_id, feedback)

                # Save photo with sub-step identifier
                photo_path = await self._save_step_photo(
                    photo_data=photo_data,
                    dr_number=session.dr_number,
                    project=session.project,
                    step_number=step_number,
                    step_name=f"{step_info['name']} ({current_sub_step})",
                    serial_number=None
                )

                # Save to database with sub-step
                if hasattr(session, 'db_session_id') and session.db_session_id:
                    await self._insert_verification_attempt(
                        session=session,
                        session_id=session.db_session_id,
                        step_number=step_number,
                        attempt_number=attempts,
                        step_result=result,
                        photo_path=photo_path,
                        photo_size=len(photo_data) if photo_data else None,
                        sub_step=current_sub_step,
                        elements_found=elements_found
                    )

                    # Only insert step verification if Step 2 is fully complete
                    if all_required_set.issubset(all_captured_set):
                        await self._insert_verification_step(
                            session=session,
                            session_id=session.db_session_id,
                            step_number=step_number,
                            step_result=result,
                            serial_number=None,
                            photo_path=photo_path,
                            sub_step=current_sub_step,
                            elements_captured=all_captured
                        )

                # Advance to Step 3 if Step 2 fully complete
                if all_required_set.issubset(all_captured_set):
                    return await self._advance_to_next_step(
                        chat_id,
                        success_message=success_msg
                    )
                else:
                    return success_msg

            else:
                # Regular single-photo step
                # Insert step into database with extracted serial number
                serial_number = result.get("serial_number")
                photo_path = None

                # CRITICAL: For steps 8 & 9, serial number extraction is MANDATORY
                if step_number in [8, 9] and (not serial_number or len(serial_number.strip()) == 0):
                    # Override acceptance - reject if no serial number extracted
                    step_type = "ONT Barcode/Serial" if step_number == 8 else "UPS Serial Number"

                    # Save photo for analysis
                    photo_path = await self._save_step_photo(
                        photo_data=photo_data,
                        dr_number=session.dr_number,
                        project=session.project,
                        step_number=step_number,
                        step_name=step_info['name'],
                        serial_number=None
                    )

                    # Record failed attempt
                    if hasattr(session, 'db_session_id') and session.db_session_id:
                        await self._insert_verification_attempt(
                            session=session,
                            session_id=session.db_session_id,
                            step_number=step_number,
                            attempt_number=attempts,
                            step_result=result,
                            photo_path=photo_path,
                            photo_size=len(photo_data) if photo_data else None
                        )

                    remaining = 3 - attempts

                    if remaining > 0:
                        feedback = (
                            f"❌ *Serial Number Not Readable* - Step {step_number}\n\n"
                            f"*{step_type}*\n\n"
                            f"*Issue:* The serial number could not be extracted from the photo.\n\n"
                            f"*Attempt:* {attempts}/3\n"
                            f"*Remaining:* {remaining}\n\n"
                            f"💡 *Tips for better photo:*\n"
                            f"• Get closer to the label/barcode\n"
                            f"• Ensure good lighting (no shadows or glare)\n"
                            f"• Hold camera steady (avoid blur)\n"
                            f"• Make sure text is in focus\n"
                            f"• Take photo straight-on (not at angle)\n\n"
                            f"📸 **Please retake with serial number clearly visible.**"
                        )
                        return feedback
                    else:
                        # 3 strikes - auto-advance with flag
                        session.auto_advanced_steps.append(step_number)

                        # Save auto-advance to database
                        if hasattr(session, 'db_session_id') and session.db_session_id:
                            await self._insert_verification_step(
                                session=session,
                                session_id=session.db_session_id,
                                step_number=step_number,
                                step_result=result,
                                serial_number=None,
                                photo_path=photo_path
                            )

                        auto_advance_msg = (
                            f"⚠️ *Step {step_number} Auto-Advanced*\n\n"
                            f"*{step_type}*\n\n"
                            f"Maximum attempts (3) reached without extracting serial number.\n\n"
                            f"⚠️ **This step is flagged for MANUAL REVIEW.**\n\n"
                            f"Serial number must be provided by supervisor."
                        )

                        return await self._advance_to_next_step(
                            chat_id,
                            success_message=auto_advance_msg
                        )

                # Save photo permanently for ALL steps
                photo_path = await self._save_step_photo(
                    photo_data=photo_data,
                    dr_number=session.dr_number,
                    project=session.project,
                    step_number=step_number,
                    step_name=step_info['name'],
                    serial_number=serial_number  # Only present for steps 8 & 9
                )

                if hasattr(session, 'db_session_id') and session.db_session_id:
                    # Record this attempt in attempt history
                    await self._insert_verification_attempt(
                        session=session,
                        session_id=session.db_session_id,
                        step_number=step_number,
                        attempt_number=attempts,
                        step_result=result,
                        photo_path=photo_path,
                        photo_size=len(photo_data) if photo_data else None
                    )

                    # Update step status (final result)
                    await self._insert_verification_step(
                        session=session,
                        session_id=session.db_session_id,
                        step_number=step_number,
                        step_result=result,
                        serial_number=serial_number,
                        photo_path=photo_path
                    )

                details = result.get("details", "")
                confidence = result.get("confidence", 0.0)

                success_msg = f"✅ *Photo Accepted* - Step {step_number}\n*{step_info['name']}*"
                if details:
                    success_msg += f"\n\n*AI Feedback:* {details}"

                # Add serial number to success message for Steps 8 & 9
                if serial_number:
                    step_type = "ONT" if step_number == 8 else "UPS"
                    success_msg += f"\n\n*{step_type} Serial:* `{serial_number}`"

                success_msg += f"\n*Confidence:* {confidence:.0%}"

                return await self._advance_to_next_step(
                    chat_id,
                    success_message=success_msg
                )
        else:
            # Photo rejected
            remaining = 3 - attempts

            # Get elements found (may be partial detection)
            elements_found = result.get("elements_found", [])

            # Save rejected photo for analysis
            step_name_with_substep = step_info['name']
            if is_multi_photo and current_sub_step:
                step_name_with_substep = f"{step_info['name']} ({current_sub_step})"

            photo_path = await self._save_step_photo(
                photo_data=photo_data,
                dr_number=session.dr_number,
                project=session.project,
                step_number=step_number,
                step_name=step_name_with_substep,
                serial_number=None
            )

            # Record this failed attempt in attempt history
            if hasattr(session, 'db_session_id') and session.db_session_id:
                await self._insert_verification_attempt(
                    session=session,
                    session_id=session.db_session_id,
                    step_number=step_number,
                    attempt_number=attempts,
                    step_result=result,
                    photo_path=photo_path,
                    photo_size=len(photo_data) if photo_data else None,
                    sub_step=current_sub_step if is_multi_photo else None,
                    elements_found=elements_found if is_multi_photo else None
                )

            if remaining > 0:
                # Can retry
                issues = result.get("issues", "Photo does not meet requirements")
                details = result.get("details", "")
                confidence = result.get("confidence", 0.0)

                # Build sub-step specific feedback
                step_label = f"Step {step_number}{current_sub_step}" if is_multi_photo and current_sub_step else f"Step {step_number}"
                sub_step_name = ""
                if is_multi_photo and current_sub_step:
                    sub_step_config = step_info.get("sub_steps", {}).get(current_sub_step, {})
                    sub_step_name = f"\n*{sub_step_config.get('name', '')}*"

                # Escape markdown in AI-generated text to prevent parsing errors
                issues_escaped = VerificationSession.escape_markdown(issues)
                details_escaped = VerificationSession.escape_markdown(details) if details else None

                feedback = (
                    f"❌ *Photo Rejected* - {step_label}\n\n"
                    f"*{step_info['name']}*{sub_step_name}\n\n"
                    f"*Issues Found:*\n{issues_escaped}\n\n"
                )

                if details_escaped and details_escaped != issues_escaped:
                    feedback += f"*AI Analysis:*\n{details_escaped}\n\n"

                # Show elements found if partial detection (multi-photo only)
                if is_multi_photo and elements_found:
                    # Escape element names to prevent Markdown parsing errors (e.g., underscores in "mounting_bracket")
                    elements_escaped = [VerificationSession.escape_markdown(elem) for elem in elements_found]
                    feedback += f"*Elements detected:* {', '.join(elements_escaped)}\n\n"

                feedback += (
                    f"*Confidence:* {confidence:.0%}\n"
                    f"*Attempt:* {attempts}/3\n"
                    f"*Remaining:* {remaining}\n\n"
                    f"💡 *Tip:* Review the instructions above and retake with better framing/lighting.\n\n"
                    f"📸 *Please retake the photo.*"
                )

                return feedback
            else:
                # 3 strikes - handle sub-step vs full step auto-advance
                if is_multi_photo and current_sub_step:
                    # For multi-photo steps, advance to next sub-step after 3 strikes
                    next_sub_step = None
                    if current_sub_step == 'A':
                        next_sub_step = 'B'
                    elif current_sub_step == 'B':
                        next_sub_step = 'C'

                    if next_sub_step:
                        # Advance to next sub-step
                        session.set_current_sub_step(step_number, next_sub_step)
                        self._save_session(session)

                        next_sub_config = step_info.get("sub_steps", {}).get(next_sub_step, {})
                        issues = result.get("issues", "Maximum attempts reached")

                        feedback = (
                            f"⚠️ *Sub-Step {step_number}{current_sub_step} Failed*\n\n"
                            f"Maximum attempts (3) reached.\n"
                            f"Last issue: {issues}\n\n"
                            f"📋 *Moving to Step {step_number}{next_sub_step}*\n"
                            f"*{next_sub_config.get('name', 'Next photo')}*\n\n"
                            f"{next_sub_config.get('prompt_instructions', 'Submit next photo')}\n\n"
                            f"📸 *Please submit photo for Step {step_number}{next_sub_step}*"
                        )
                        return feedback
                    else:
                        # No more sub-steps, fail entire Step 2
                        session.auto_advanced_steps.append(step_number)
                        issues = result.get("issues", "Maximum attempts reached on all sub-steps")

                        # Insert failed step into database (final status)
                        if hasattr(session, 'db_session_id') and session.db_session_id:
                            await self._insert_verification_step(
                                session=session,
                                session_id=session.db_session_id,
                                step_number=step_number,
                                step_result=result,
                                serial_number=None,
                                sub_step=current_sub_step,
                                elements_captured=session.get_captured_elements(step_number)
                            )

                        return await self._advance_to_next_step(
                            chat_id,
                            failure_message=(
                                f"⚠️ *Auto-Advanced* - Step {step_number}\n\n"
                                f"Maximum attempts reached on all sub-steps.\n"
                                f"Elements captured: {', '.join(session.get_captured_elements(step_number)) if session.get_captured_elements(step_number) else 'None'}\n\n"
                                f"🚩 *This step flagged for manual review*"
                            )
                        )
                else:
                    # Regular single-photo step - auto-advance
                    session.auto_advanced_steps.append(step_number)
                    issues = result.get("issues", "Maximum attempts reached")

                    # Insert failed step into database (final status)
                    if hasattr(session, 'db_session_id') and session.db_session_id:
                        await self._insert_verification_step(
                            session=session,
                            session_id=session.db_session_id,
                            step_number=step_number,
                            step_result=result,
                            serial_number=None  # No serial for failed steps
                        )

                    return await self._advance_to_next_step(
                        chat_id,
                        failure_message=(
                            f"⚠️ *Auto-Advanced* - Step {step_number}\n\n"
                            f"Maximum attempts (3) reached.\n"
                            f"Last issue: {issues}\n\n"
                            f"🚩 *This step flagged for manual review*"
                        )
                    )

    async def _download_photo(self, file_id: str) -> Optional[bytes]:
        """Download photo from Telegram."""
        try:
            bot_token = self.telegram.config.bot_token

            # Get file path
            url = f"https://api.telegram.org/bot{bot_token}/getFile"
            response = await self.http_client.get(url, params={"file_id": file_id})
            response.raise_for_status()

            file_path = response.json()["result"]["file_path"]

            # Download file
            download_url = f"https://api.telegram.org/file/bot{bot_token}/{file_path}"
            response = await self.http_client.get(download_url)
            response.raise_for_status()

            return response.content

        except Exception as e:
            logger.error(f"Failed to download photo: {e}")
            return None

    def _extract_gps_from_exif(self, photo_data: bytes) -> Optional[Dict[str, Any]]:
        """
        Extract GPS coordinates and accuracy from photo EXIF metadata.

        Args:
            photo_data: Photo bytes

        Returns:
            Dict with GPS data:
            {
                "latitude": float,
                "longitude": float,
                "accuracy": float (meters),
                "timestamp": str (ISO format),
                "altitude": float (optional)
            }
            or None if GPS not found
        """
        if not PIL_AVAILABLE:
            logger.warning("PIL not available - GPS extraction disabled")
            return None

        try:
            from PIL.ExifTags import TAGS, GPSTAGS

            # Open image and get EXIF data
            img = Image.open(BytesIO(photo_data))
            exif_data = img._getexif()

            if not exif_data:
                logger.debug("No EXIF data found in photo")
                return None

            # Find GPS IFD tag
            gps_ifd = None
            for tag_id, value in exif_data.items():
                tag_name = TAGS.get(tag_id, tag_id)
                if tag_name == "GPSInfo":
                    gps_ifd = value
                    break

            if not gps_ifd:
                logger.debug("No GPS data found in EXIF")
                return None

            # Extract GPS tags
            gps_data = {}
            for tag_id in gps_ifd:
                tag_name = GPSTAGS.get(tag_id, tag_id)
                gps_data[tag_name] = gps_ifd[tag_id]

            # Helper function to convert GPS coordinates
            def convert_to_degrees(value):
                """Convert GPS coordinates to degrees."""
                d, m, s = value
                return float(d) + (float(m) / 60.0) + (float(s) / 3600.0)

            # Extract latitude
            if "GPSLatitude" not in gps_data or "GPSLatitudeRef" not in gps_data:
                logger.debug("Incomplete latitude data in GPS EXIF")
                return None

            latitude = convert_to_degrees(gps_data["GPSLatitude"])
            if gps_data["GPSLatitudeRef"] == "S":
                latitude = -latitude

            # Extract longitude
            if "GPSLongitude" not in gps_data or "GPSLongitudeRef" not in gps_data:
                logger.debug("Incomplete longitude data in GPS EXIF")
                return None

            longitude = convert_to_degrees(gps_data["GPSLongitude"])
            if gps_data["GPSLongitudeRef"] == "W":
                longitude = -longitude

            # Extract accuracy (horizontal positioning error)
            # Some devices store this as GPSHPositioningError
            accuracy = None
            if "GPSHPositioningError" in gps_data:
                accuracy = float(gps_data["GPSHPositioningError"])
            else:
                # Estimate accuracy based on GPS precision (if available)
                # Default to 25m if no accuracy data (conservative estimate)
                accuracy = 25.0
                logger.debug("No GPS accuracy data in EXIF, using default 25m")

            # Extract altitude (optional)
            altitude = None
            if "GPSAltitude" in gps_data:
                altitude = float(gps_data["GPSAltitude"])
                if "GPSAltitudeRef" in gps_data and gps_data["GPSAltitudeRef"] == 1:
                    altitude = -altitude  # Below sea level

            # Extract timestamp (optional)
            timestamp = None
            if "GPSDateStamp" in gps_data and "GPSTimeStamp" in gps_data:
                date_str = gps_data["GPSDateStamp"]
                time_tuple = gps_data["GPSTimeStamp"]
                time_str = f"{int(time_tuple[0]):02d}:{int(time_tuple[1]):02d}:{int(time_tuple[2]):02d}"
                timestamp = f"{date_str.replace(':', '-')}T{time_str}Z"

            result = {
                "latitude": latitude,
                "longitude": longitude,
                "accuracy": accuracy,
                "timestamp": timestamp,
            }

            if altitude is not None:
                result["altitude"] = altitude

            logger.info(
                f"GPS extracted from photo: "
                f"({latitude:.6f}, {longitude:.6f}), "
                f"accuracy: {accuracy}m"
            )

            return result

        except Exception as e:
            logger.error(f"Failed to extract GPS from EXIF: {e}")
            return None

    def _calculate_gps_distance(
        self,
        lat1: float,
        lon1: float,
        lat2: float,
        lon2: float
    ) -> float:
        """
        Calculate distance between two GPS coordinates using Haversine formula.

        Args:
            lat1: Latitude of first point (degrees)
            lon1: Longitude of first point (degrees)
            lat2: Latitude of second point (degrees)
            lon2: Longitude of second point (degrees)

        Returns:
            Distance in meters
        """
        from math import radians, sin, cos, sqrt, atan2

        # Earth radius in meters
        R = 6371000

        # Convert to radians
        lat1_rad = radians(lat1)
        lon1_rad = radians(lon1)
        lat2_rad = radians(lat2)
        lon2_rad = radians(lon2)

        # Differences
        dlat = lat2_rad - lat1_rad
        dlon = lon2_rad - lon1_rad

        # Haversine formula
        a = sin(dlat / 2)**2 + cos(lat1_rad) * cos(lat2_rad) * sin(dlon / 2)**2
        c = 2 * atan2(sqrt(a), sqrt(1 - a))
        distance = R * c

        return distance

    async def _get_expected_dr_location(
        self,
        dr_number: str,
        project: str
    ) -> Optional[Dict[str, Any]]:
        """
        Query 1Map API to get expected GPS coordinates for DR number.

        Args:
            dr_number: DR number to look up
            project: Project name

        Returns:
            Dict with expected location:
            {
                "latitude": float,
                "longitude": float,
                "address": str
            }
            or None if DR not found or no coordinates available
        """
        try:
            # Initialize 1Map client
            async with OneMapClient() as client:
                # Search for DR record
                logger.info(f"1Map lookup: Searching for DR={dr_number}, project={project}")
                records = await client.search_dr(dr_number, project)

                if not records:
                    logger.warning(f"1Map lookup: DR {dr_number} not found in 1Map (0 records)")
                    return None

                # Log all records found for debugging
                logger.info(f"1Map lookup: Found {len(records)} record(s) for DR {dr_number}")
                for i, rec in enumerate(records[:5]):  # Log first 5 only
                    rec_coords = rec.coordinates or {}
                    logger.info(
                        f"1Map lookup: Record[{i}] - primary_id={rec.primary_id}, "
                        f"site={rec.raw_data.get('site', 'N/A')}, "
                        f"address={rec.address or 'N/A'}, "
                        f"coords=({rec_coords.get('lat', 'N/A')}, {rec_coords.get('lng', 'N/A')})"
                    )
                if len(records) > 5:
                    logger.info(f"1Map lookup: ... and {len(records) - 5} more records")

                # CRITICAL FIX: Filter out records with no site code
                # Records with site=None are often duplicates or placeholder data
                # that have incorrect GPS coordinates (e.g., Galeshewe default location)
                valid_records = [
                    r for r in records
                    if r.raw_data.get('site') is not None
                ]

                if valid_records:
                    logger.info(
                        f"1Map lookup: Filtered to {len(valid_records)} records with valid site codes "
                        f"(excluded {len(records) - len(valid_records)} with site=None)"
                    )
                    records = valid_records
                else:
                    logger.warning(
                        f"1Map lookup: All {len(records)} records have site=None! "
                        f"Using first record but GPS may be incorrect."
                    )

                # Log site distribution for debugging
                sites = {}
                for r in records:
                    site = r.raw_data.get('site', 'None') or 'None'
                    sites[site] = sites.get(site, 0) + 1
                logger.info(f"1Map lookup: Site distribution: {sites}")

                # Use first record (but log warning if multiple)
                if len(records) > 1:
                    logger.warning(
                        f"1Map lookup: Multiple records found for DR {dr_number}! "
                        f"Using first record with site={records[0].raw_data.get('site')}."
                    )

                record = records[0]

                if not record.coordinates:
                    logger.warning(f"1Map lookup: DR {dr_number} has no GPS coordinates in 1Map")
                    return None

                # Extract coordinates (1Map format: {"lng": x, "lat": y})
                coords = record.coordinates
                result = {
                    "latitude": coords["lat"],
                    "longitude": coords["lng"],
                    "address": record.address or "Unknown"
                }

                logger.info(
                    f"1Map lookup: Using location for DR {dr_number}: "
                    f"lat={result['latitude']:.6f}, lng={result['longitude']:.6f}, "
                    f"address={result['address']}"
                )

                return result

        except Exception as e:
            logger.error(f"Failed to get expected location for DR {dr_number}: {e}", exc_info=True)
            return None

    async def _validate_gps_proximity(
        self,
        submitted_lat: float,
        submitted_lon: float,
        expected_lat: float,
        expected_lon: float,
        threshold_meters: float = 25.0
    ) -> Dict[str, Any]:
        """
        Validate that submitted GPS is within acceptable distance of expected location.

        Args:
            submitted_lat: Submitted latitude
            submitted_lon: Submitted longitude
            expected_lat: Expected latitude from 1Map
            expected_lon: Expected longitude from 1Map
            threshold_meters: Maximum acceptable distance in meters (default: 25m)

        Returns:
            Dict with validation result:
            {
                "valid": bool,
                "distance": float (meters),
                "threshold": float (meters)
            }
        """
        # Calculate distance
        distance = self._calculate_gps_distance(
            submitted_lat,
            submitted_lon,
            expected_lat,
            expected_lon
        )

        return {
            "valid": distance <= threshold_meters,
            "distance": distance,
            "threshold": threshold_meters
        }

    async def _evaluate_photo(
        self,
        photo_data: bytes,
        step_number: int,
        step_info: Dict[str, Any],
        dr_number: str,
        sub_step: Optional[str] = None,
        project: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Evaluate photo using Gemini Vision API or LM Studio.

        Args:
            photo_data: Photo bytes
            step_number: Step number (1-11)
            step_info: Step configuration
            dr_number: DR number
            sub_step: Sub-step identifier ('A', 'B', 'C') for multi-photo steps

        Returns:
            Dict with:
            - accepted: bool
            - confidence: float (0-1)
            - issues: str (if rejected)
            - details: str
            - elements_found: List[str] (for multi-photo steps)
        """
        # CASCADE ORDER: Gemini (1st) → OpenAI (2nd) → Claude Vision Agent (3rd)

        # 1. Try Gemini first (primary, most cost-effective)
        if self.use_gemini:
            try:
                logger.debug("Trying Gemini Vision API (primary)")
                return await self._evaluate_with_gemini(
                    photo_data, step_number, step_info, sub_step,
                    dr_number=dr_number, project=project
                )
            except Exception as e:
                logger.warning(f"Gemini API failed: {e}, trying OpenAI")

        # 2. Try OpenAI Vision (secondary)
        openai_api_key = os.getenv("OPENAI_API_KEY")
        if openai_api_key:
            try:
                logger.debug("Trying OpenAI Vision API (secondary)")
                return await self._evaluate_with_openai(
                    photo_data, step_number, step_info, sub_step,
                    dr_number=dr_number, project=project
                )
            except Exception as e:
                logger.warning(f"OpenAI API failed: {e}, trying Claude Vision Agent")

        # 3. Try Claude Vision Agent (tertiary fallback)
        claude_vision_url = os.getenv("CLAUDE_VISION_URL", "http://localhost:8092")
        try:
            logger.debug("Trying Claude Vision Agent (tertiary)")
            return await self._evaluate_with_claude_agent(
                photo_data, step_number, step_info, sub_step, claude_vision_url, dr_number
            )
        except Exception as e:
            logger.error(f"Claude Vision Agent failed: {e}")

        # All methods failed
        logger.error("All vision evaluation methods failed")
        return {
            "accepted": False,
            "confidence": 0.0,
            "issues": "Evaluation error: All methods failed",
            "details": "Please try again or contact support"
        }

    async def _evaluate_with_claude_agent(
        self,
        photo_data: bytes,
        step_number: int,
        step_info: Dict[str, Any],
        sub_step: Optional[str] = None,
        service_url: str = "http://localhost:8092",
        dr_number: Optional[str] = None
    ) -> Dict[str, Any]:
        """Evaluate photo using Claude Vision Agent service."""
        # Resize and encode image
        resized_data = resize_image_for_vision(photo_data)
        image_b64 = base64.b64encode(resized_data).decode("utf-8")

        # Extract required elements for multi-photo steps
        required_elements = []
        if step_info.get("multi_photo") and sub_step and "sub_steps" in step_info:
            # Get required elements for this specific sub-step
            sub_step_info = step_info["sub_steps"].get(sub_step, {})
            required_elements = sub_step_info.get("required_elements", [])
            logger.debug(
                f"Multi-photo step {step_number}{sub_step}: "
                f"looking for elements: {required_elements}"
            )

        # Prepare request payload
        payload = {
            "photo_base64": image_b64,
            "step_number": step_number,
            "step_name": step_info["name"],
            "step_description": step_info["description"],
            "instructions": step_info.get("instructions", ""),
            "keywords": step_info.get("keywords", []),
            "is_critical": step_info.get("critical", False),
            "sub_step": sub_step,
            "required_elements": required_elements,  # NEW: Pass required elements
            "dr_number": dr_number  # Pass DR number for Step 11 verification
        }

        # Call Claude Vision Agent service
        response = await self.http_client.post(
            f"{service_url}/evaluate",
            json=payload,
            timeout=30.0
        )
        response.raise_for_status()

        # Parse response
        result = response.json()

        logger.info(
            f"Claude Vision Agent: Step {step_number} - "
            f"accepted={result['accepted']}, confidence={result['confidence']}"
        )

        return result

    async def _evaluate_with_gemini(
        self,
        photo_data: bytes,
        step_number: int,
        step_info: Dict[str, Any],
        sub_step: Optional[str] = None,
        dr_number: Optional[str] = None,
        project: Optional[str] = None
    ) -> Dict[str, Any]:
        """Evaluate photo using Gemini Vision API with fallback to LM Studio."""
        try:
            # Resize and encode image
            resized_data = resize_image_for_vision(photo_data)
            image_b64 = base64.b64encode(resized_data).decode("utf-8")

            # Build prompt with sub-step support (and dr_number/project for Step 11)
            prompt = self._build_evaluation_prompt(
                step_number, step_info, sub_step,
                dr_number=dr_number, project=project
            )

            # Call Gemini API
            payload = {
                "contents": [{
                    "parts": [
                        {"text": prompt},
                        {
                            "inline_data": {
                                "mime_type": "image/jpeg",
                                "data": image_b64
                            }
                        }
                    ]
                }],
                "generationConfig": {
                    "temperature": 0.2,
                    "maxOutputTokens": 500
                }
            }

            response = await self.http_client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={self.gemini_api_key}",
                json=payload
            )
            response.raise_for_status()

            result = response.json()
            content = result["candidates"][0]["content"]["parts"][0]["text"]

            return self._parse_evaluation_response(content, step_info, step_number)

        except Exception as e:
            logger.error(f"Gemini API error: {e}")
            raise  # Let cascade handle fallback

    async def _evaluate_with_openai(
        self,
        photo_data: bytes,
        step_number: int,
        step_info: Dict[str, Any],
        sub_step: Optional[str] = None,
        dr_number: Optional[str] = None,
        project: Optional[str] = None
    ) -> Dict[str, Any]:
        """Evaluate photo using OpenAI Vision API (GPT-4o)."""
        # Resize and encode image
        resized_data = resize_image_for_vision(photo_data)
        image_b64 = base64.b64encode(resized_data).decode("utf-8")

        # Build prompt with sub-step support (and dr_number/project for Step 11)
        prompt = self._build_evaluation_prompt(
            step_number, step_info, sub_step,
            dr_number=dr_number, project=project
        )

        openai_api_key = os.getenv("OPENAI_API_KEY")

        payload = {
            "model": "gpt-4o",
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a fiber installation QA inspector. "
                        "Evaluate photos for quality and completeness. "
                        "Be strict but fair. Respond in JSON format."
                    )
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/jpeg;base64,{image_b64}"
                            }
                        },
                        {
                            "type": "text",
                            "text": prompt
                        }
                    ]
                }
            ],
            "temperature": 0.2,
            "max_tokens": 500
        }

        response = await self.http_client.post(
            "https://api.openai.com/v1/chat/completions",
            json=payload,
            headers={
                "Authorization": f"Bearer {openai_api_key}",
                "Content-Type": "application/json"
            }
        )
        response.raise_for_status()

        result = response.json()
        content = result["choices"][0]["message"]["content"]

        logger.info(f"OpenAI Vision: Step {step_number} evaluation complete")
        return self._parse_evaluation_response(content, step_info, step_number)

    async def _evaluate_with_lmstudio(
        self,
        photo_data: bytes,
        step_number: int,
        step_info: Dict[str, Any],
        sub_step: Optional[str] = None,
        dr_number: Optional[str] = None,
        project: Optional[str] = None
    ) -> Dict[str, Any]:
        """Evaluate photo using LM Studio."""
        # Resize and encode image to base64
        resized_data = resize_image_for_vision(photo_data)
        image_b64 = base64.b64encode(resized_data).decode("utf-8")
        logger.debug(f'Image size: {len(photo_data)} -> {len(resized_data)} bytes')

        # Build evaluation prompt with sub-step support (and dr_number/project for Step 11)
        prompt = self._build_evaluation_prompt(
            step_number, step_info, sub_step,
            dr_number=dr_number, project=project
        )

        # Call vision API
        payload = {
            "model": "google/gemma-3-4b",
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a fiber installation QA inspector. "
                        "Evaluate photos for quality and completeness. "
                        "Be strict but fair. Respond in JSON format."
                    )
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/jpeg;base64,{image_b64}"
                            }
                        },
                        {
                            "type": "text",
                            "text": prompt
                        }
                    ]
                }
            ],
            "temperature": 0.2,
            "max_tokens": 500
        }

        response = await self.http_client.post(
            f"{self.vision_endpoint}/v1/chat/completions",
            json=payload
        )
        response.raise_for_status()

        result = response.json()
        content = result["choices"][0]["message"]["content"]

        # Parse JSON response
        return self._parse_evaluation_response(content, step_info, step_number)

    def _build_evaluation_prompt(
        self,
        step_number: int,
        step_info: Dict[str, Any],
        sub_step: Optional[str] = None,
        dr_number: Optional[str] = None,
        project: Optional[str] = None
    ) -> str:
        """Build the evaluation prompt for the vision model."""
        keywords = ", ".join(step_info["keywords"])
        critical_note = " (CRITICAL STEP - be extra thorough)" if step_info.get("critical") else ""

        # Add step-specific validation rules
        extra_rules = ""
        if step_number == 1:  # House Photo
            extra_rules = """
IMPORTANT VALIDATION:
- MUST show a physical house, building, or property exterior
- REJECT if it's an indoor photo, close-up of equipment, or unrelated subject
- REJECT if it's a UPS, ONT, router, or any electronic device
- The house/building must be the primary subject
- Include details about what you see in the photo"""
        elif step_number == 2:  # Cable from Pole (MULTI-PHOTO STEP)
            if sub_step == 'A':  # Step 2A: Pole + Dome Joint
                extra_rules = """
CRITICAL MULTI-PHOTO VALIDATION - STEP 2A: POLE + DOME JOINT

REQUIRED ELEMENTS (BOTH MUST BE VISIBLE):
1. **Utility Pole**: Telephone/electric pole clearly visible
2. **Dome Joint**: Fiber splice enclosure (dome-shaped or cylindrical box) mounted on or near the pole

ELEMENT DETECTION (you MUST identify which elements are present):
- pole_visible: true/false - Is a utility pole visible in the photo?
- dome_joint_visible: true/false - Is a dome joint/splice enclosure visible on or near the pole?

PASS CRITERIA:
- **PASS** if BOTH pole AND dome joint are clearly visible
- Include in response: "Elements found: pole={true/false}, dome_joint={true/false}"

FAIL CRITERIA:
- **FAIL** if pole is NOT visible
- **FAIL** if dome joint is NOT visible
- **FAIL** if photo shows ground-level equipment or indoor cabling
- If only one element is visible, state which one is missing

GUIDANCE FOR USER:
- If pole visible but dome joint missing: "Good! Pole captured. Please submit Step 2B showing the dome joint on the pole."
- If dome joint visible but pole missing: "Good! Dome joint captured. Please submit Step 2B showing the full pole."
- If both missing: "No pole or dome joint detected. Please retry Step 2A showing the utility pole with dome joint."""
            elif sub_step == 'B':  # Step 2B: Cable Run + Connection
                extra_rules = """
CRITICAL MULTI-PHOTO VALIDATION - STEP 2B: CABLE RUN + CONNECTION

WHAT FIBER DROP CABLES LOOK LIKE:
- THIN black or gray cable (2-4mm diameter) - much thinner than power lines
- Often appears as a single thin line running across the sky
- May be twisted/wound (figure-8 pattern) for strength
- Runs from pole area diagonally DOWN to the house
- Usually connected to house via a small hook, bracket, or ring anchor

REQUIRED ELEMENTS (BOTH MUST BE VISIBLE):
1. Cable Run: The thin fiber drop cable running through the air from pole toward house
2. Connection Point: Hook, bracket, ring, or anchor point where cable attaches to house/roof edge

ELEMENT DETECTION:
- cable_run_visible: true/false - Can you see ANY thin cable/wire running through the air toward a building?
- connection_point_visible: true/false - Can you see where this cable connects to the house (hook/bracket/anchor)?

PASS CRITERIA:
- PASS if you can see a thin cable running through the air AND where it connects to the building
- The cable may be thin and hard to see - look carefully for any line running across the sky
- Include: Elements found: cable_run=true/false, connection_point=true/false

FAIL CRITERIA:
- FAIL only if NO aerial cable is visible at all
- FAIL if photo is indoors or shows only ground-level equipment

GUIDANCE:
- If cable visible but connection missing: Good - Cable run captured. Submit Step 2C for connection point.
- If connection visible but cable missing: Good - Connection point captured. Submit Step 2C for cable run.
- If both missing: No aerial cable detected. Please retry showing cable running to house."""
            elif sub_step == 'C':  # Step 2C: Any Missing Elements
                extra_rules = """
CRITICAL MULTI-PHOTO VALIDATION - STEP 2C: FINAL PHOTO FOR CABLE FROM POLE

THIS IS THE FINAL PHOTO FOR STEP 2 - BE LENIENT.

WHAT TO LOOK FOR:
- Utility pole (wooden or concrete vertical pole)
- Dome joint (splice enclosure on pole - dome/cylinder shaped)
- Fiber cable (THIN black/gray line running through air - 2-4mm, much thinner than power lines)
- Connection point (hook/bracket/anchor where cable meets house)

ELEMENT DETECTION:
- pole_visible: true/false - Any utility pole visible?
- dome_joint_visible: true/false - Any dome/cylinder enclosure on pole?
- cable_run_visible: true/false - ANY thin cable/wire running through air?
- connection_point_visible: true/false - Where cable connects to building?

PASS CRITERIA:
- PASS if ANY of the above elements are clearly visible
- This is the final attempt - be generous in detection
- Include: Elements found: pole=X, dome_joint=X, cable_run=X, connection_point=X

FAIL CRITERIA:
- FAIL only if photo shows NONE of the required elements
- FAIL if photo is clearly wrong (indoor, close-up of unrelated equipment)

After Step 2C, we proceed to Step 3 regardless of outcome."""
            else:  # Fallback for Step 2 without sub-step (shouldn't happen with multi-photo enabled)
                extra_rules = """
IMPORTANT VALIDATION:
- MUST show a utility pole or aerial cable infrastructure
- MUST show cables running from the pole toward the property
- REJECT if it's ground-level equipment or indoor cabling
- REJECT if no pole or aerial cables visible"""
        elif step_number == 3:  # Cable Entry Outside
            extra_rules = """
CRITICAL VALIDATION - CABLE ENTRY POINT:
⚠️ ML VALIDATION INSIGHT: 70% of field photos FAIL because cable entry point is NOT visible

⚠️ IMPORTANT: If entry point is NOT clearly visible, you MUST set accepted=false
⚠️ Photos of sky with barely visible cables = IMMEDIATE REJECTION (accepted=false)
⚠️ Photos too far away to see entry point hardware = IMMEDIATE REJECTION

REQUIRED (ALL MUST BE TRUE TO ACCEPT):
- MUST show the EXTERIOR of the building where cable enters
- MUST show cable entry point (conduit, hole, or entry pipe) as THE MAIN FOCUS
- Cable entry point must be CLEARLY VISIBLE and identifiable
- Photo must be CLOSE ENOUGH to see entry point hardware/conduit/grommet

AUTOMATIC REJECTION (accepted=false):
- No cable entry point visible → accepted=false
- Entry point not clearly visible → accepted=false
- Photo is too distant to see entry point → accepted=false
- Main focus is on sky/clouds, not entry point → accepted=false
- It's an interior photo → accepted=false
- Only showing cable running on wall without showing WHERE it enters → accepted=false

PASS CRITERIA (accepted=true ONLY if ALL met):
- Cable entry point IS the main subject of the photo (not background)
- Entry point hardware (conduit/grommet/bracket) is CLEARLY visible
- Close enough to IDENTIFY HOW cable enters the building

Include in response: cable_entry_point_visible (true/false), distance_appropriate (true/false)"""
        elif step_number == 4:  # Cable Entry Inside
            # Multi-photo step: Check which sub-step we're validating
            if sub_step == 'A':
                extra_rules = """
STEP 4A - CABLE ENTRY POINT INSIDE:
**CONTEXT**: ONT has NOT been installed yet. This step shows cable entry and routing to where ONT will be mounted.

REQUIRED (MUST ALL BE TRUE):
- MUST show the INTERIOR where cable enters the building
- MUST show cable or conduit coming through wall/ceiling as THE MAIN FOCUS
- IDEALLY show cable routing from entry point toward where the ONT will be installed
- Entry point must be CLEARLY VISIBLE

ELEMENTS TO DETECT:
1. **cable_entry_inside**: Cable entry point through wall/ceiling from inside (REQUIRED)
2. **cable_routing**: Cable routing path from entry point toward planned ONT mounting area (DESIRED)

REJECT CRITERIA:
- **REJECT if it's an exterior photo**
- **REJECT if no cable entry point visible**
- **REJECT if just showing equipment without entry point**

DETECTION GUIDANCE:
- If BOTH cable_entry_inside AND cable_routing are clearly visible → PASS (complete)
- If ONLY cable_entry_inside visible (no routing to planned mounting area) → PASS but request 4B
- If cable_entry_inside NOT visible → FAIL"""
            elif sub_step == 'B':
                extra_rules = """
STEP 4B - CABLE ROUTING TO PLANNED ONT LOCATION:
**CONTEXT**: ONT has NOT been installed yet. This step shows cable routing to where ONT will be mounted (Step 5).

REQUIRED (MUST ALL BE TRUE):
- MUST show cable routing path from entry point to where ONT will be installed
- MUST show the wall mounting area where ONT will be installed
- Photo should show the full routing path clearly
- This is BEFORE ONT installation - looking for the planned mounting spot

ELEMENTS TO DETECT:
1. **cable_routing**: Clear cable routing path from entry area to planned ONT mounting area (REQUIRED)
2. **ont_location**: Wall area where ONT will be mounted (REQUIRED) - may be empty wall or have mounting bracket

REJECT CRITERIA:
- **REJECT if no cable routing visible**
- **REJECT if planned ONT mounting area not visible**
- **REJECT if exterior photo**

DETECTION GUIDANCE:
- If BOTH cable_routing AND ont_location (planned mounting area) visible → PASS (complete)
- If only one element visible → PASS but note missing element"""
            else:
                # Fallback for non-sub-step Step 4 (shouldn't happen with multi_photo=True)
                extra_rules = """
IMPORTANT VALIDATION:
- MUST show the INTERIOR where cable enters the building
- MUST show cable or conduit coming through wall/ceiling
- REJECT if it's an exterior photo
- REJECT if it's just equipment without showing entry point"""
        elif step_number == 5:  # Wall for Installation
            # Multi-photo step: Check which sub-step we're validating
            if sub_step == 'A':
                extra_rules = """
STEP 5A - WALL FOR ONT INSTALLATION (PRE-INSTALLATION):
**CONTEXT**: This photo is taken BEFORE ONT is installed. Shows where ONT will be mounted.

WHAT TO LOOK FOR (BE LENIENT - field conditions vary):
1. **Mounting bracket/board**: ANY of these counts as "mounting_bracket":
   - White plastic ONT bracket on wall
   - Wooden mounting board attached to wall
   - Metal mounting plate
   - ANY surface prepared for ONT installation
2. **Wall plug/power outlet**: ANY of these counts as "wall_plug":
   - Standard electrical socket (SA 3-pin, 2-pin, or any type)
   - Power outlet visible in photo
   - Extension cord plugged into outlet
   - Power strip visible

IMPORTANT - CABLE ROUTING IS A BONUS (not required for Step 5):
- Fiber cable may or may not be visible
- If fiber cable is coiled/routed neatly, that's excellent
- Green SC/APC connector visible = good
- Cable management is documented but NOT a rejection reason

PASS CRITERIA (HIGH CONFIDENCE ≥0.80):
- ✅ PASS if mounting bracket/board visible AND wall plug/outlet visible
- ✅ PASS if installation area is clearly shown with both elements
- ✅ Neat cable routing is a BONUS (increases confidence)

PARTIAL PASS (CONFIDENCE 0.60-0.79):
- If ONLY mounting bracket visible (no wall plug in frame) → PASS but request 5B
- If ONLY wall plug visible (no mounting bracket) → PASS but request 5B

REJECT ONLY IF:
- ❌ NO mounting bracket/board visible at all
- ❌ NO wall plug/outlet visible at all
- ❌ Photo is blurry or unusable
- ❌ Photo shows wrong subject entirely

DO NOT REJECT FOR:
- ONT already installed (that's fine, just note it)
- Cable management issues
- Lighting conditions"""
            elif sub_step == 'B':
                extra_rules = """
STEP 5B - MISSING ELEMENT (BRACKET OR PLUG):
**CONTEXT**: Step 5A was missing either the mounting bracket or wall plug. This photo should show the missing element.

REQUIRED:
- MUST show the element that was missing from Step 5A
- If mounting bracket was missing → show mounting bracket clearly
- If wall plug was missing → show wall plug clearly
- Photo should provide clear view of the missing element

ELEMENTS TO DETECT:
1. **mounting_bracket**: ONT mounting bracket (if this was missing)
2. **wall_plug**: Power outlet (if this was missing)

DETECTION GUIDANCE:
- If previously missing element is now visible → PASS (complete)
- If still not visible → FAIL"""
            else:
                # Fallback for non-sub-step Step 5 (shouldn't happen with multi_photo=True)
                extra_rules = """
IMPORTANT VALIDATION:
- MUST show ONT mounting bracket on wall
- MUST show wall plug (power outlet) nearby
- MUST show the installation area (not a close-up of equipment)
- REJECT if it's a close-up of devices (ONT, UPS, router)
- REJECT if no wall surface visible"""
        elif step_number == 6:  # ONT Back After Install
            extra_rules = """
CRITICAL ONT VALIDATION:
- MUST be an ONT device (Optical Network Terminal) - typically a white or black rectangular box
- MUST show FIBER OPTIC cable connected (small green/blue cable with SC/LC connector)
- MUST be the BACK/REAR panel of the ONT showing connections
- ONTs typically have labels like: "PON", "LAN", "TEL", "POWER", or manufacturer names like Huawei, ZTE, Fiberhome
- **REJECT if this is a UPS/battery backup device** (has battery indicators, "BATTERY", "AC/DC" labels, thick power cables)
- **REJECT if this is a router/WiFi device without fiber connection**
- **REJECT if fiber cable is NOT visible in the photo**
- Include in your response: What device you identified and why"""
        elif step_number == 7:  # Power Meter Reading
            extra_rules = """
IMPORTANT VALIDATION:
- Read the dBm value shown on the power meter display
- The reading MUST be -24 dBm or better (e.g., -20, -18, -15 are GOOD)
- FAIL if the reading is worse than -24 (e.g., -25, -26, -30 are BAD)
- Include the actual dBm reading in your response"""
        elif step_number == 8:  # ONT Barcode/Serial
            extra_rules = """
CRITICAL SERIAL NUMBER EXTRACTION:
⚠️ ML VALIDATION INSIGHT: 44% of field photos FAIL because users photograph ONT FRONT PANEL (with LED lights) instead of BARCODE LABEL

WHAT THIS PHOTO SHOULD SHOW:
- ✅ BARCODE LABEL with serial number (usually on BACK or SIDE of ONT)
- ✅ Manufacturer label with model/serial information
- ❌ **NOT the ONT FRONT PANEL with LED indicator lights** - this is WRONG!
- ❌ **NOT the front face with Fibertime branding** - this is WRONG!

DEVICE IDENTIFICATION - 🚨 MANDATORY ALCL-ONLY RULE:
- This MUST be an ONT device serial number - NOT a UPS or other device
- ⚠️ Valid ONT serials MUST start with "ALCL" (e.g., "ALCLB4810453")
- 🚨 **REJECT if serial starts with "N" (e.g., N2211005384)** - these are Gizzu/UPS serials!
- 🚨 **REJECT if serial starts with GU, GZ, or GIZZU** - these are UPS/battery backup serials (e.g., "GUP60WPRO2201617")
- 🚨 **REJECT if serial does NOT start with "ALCL"** - only ALCL-prefixed serials are valid ONT serials
- **REJECT if device shows battery/UPS indicators** - must be fiber optic ONT
- Look for ONT-specific labels: "PON", "LAN", "TEL", Alcatel-Lucent branding

CRITICAL VALIDATION:
- **REJECT if photo shows ONT FRONT with LED lights** (common mistake - user must retake showing barcode)
- **REJECT if no barcode/serial label visible** (just front panel = fail)
- Serial numbers must be CLEARLY readable on ONT device label
- Read the FULL serial number carefully - every character matters
- FAIL if blurry, partially visible, unreadable, or if it's a UPS serial
- You MUST extract and return the serial number in your response
- You MUST explicitly state if this is a FRONT PANEL photo instead of barcode label

Include in response: is_barcode_label (true/false), is_front_panel (true/false), serial_number (if visible)"""
        elif step_number == 9:  # UPS/Gizzu Serial Number
            extra_rules = """
CRITICAL SERIAL NUMBER EXTRACTION:
- Look for the Gizzu UPS serial number on the device label/sticker
- Serial numbers are typically alphanumeric (e.g., "GZ12345678", "SN: 1234567890")
- Check for labels like "Serial Number", "SN:", "S/N:", or barcode text
- Read the FULL serial number carefully - every character matters
- PASS if the serial number is CLEARLY readable
- FAIL if blurry, partially visible, or unreadable
- You MUST extract and return the serial number in your response"""
        elif step_number == 10:  # Final Installation
            extra_rules = """
CRITICAL VALIDATION - COMPLETE INSTALLATION:

ALL 3 ELEMENTS MUST BE VISIBLE (REQUIRED):
1. ✅ **ONT mounted on wall** - REQUIRED (white box with "fibertime" or "Nokia" branding)
2. ✅ **GIZZU/Router device** - REQUIRED (black box with antennas, usually on top of ONT)
3. ✅ **Cable management** - REQUIRED (cables should be organized, not messy/tangled)

⚠️ DROP LABEL - NOT CHECKED IN STEP 10 (checked in Step 11):
- Drop label visibility is NOT required for this step
- Note drop_label_visible=true/false for documentation only
- Do NOT reject based on drop label visibility

⚠️ CRITICAL - GIZZU IS THE UPS:
- **GIZZU devices ARE UPS units** - The black GIZZU router with antennas IS a Mini DC UPS with built-in router
- If you see a GIZZU device (black box, "GIZZU" branding), the UPS requirement IS MET
- GIZZU Mini DC UPS = router + UPS combined in one device
- **ACCEPT if GIZZU device is visible** - this counts as both router AND UPS

CABLE MANAGEMENT (REQUIRED):
- Cables should be reasonably organized (not a tangled mess)
- Fiber cable should not be kinked or sharply bent
- Functional organization is acceptable - does not need to be perfect

PASS CRITERIA (ALL 3 REQUIRED):
- MUST show ONT (white Fibertime/Nokia box) - ont_visible=true
- MUST show GIZZU device (black box on top or beside ONT) - gizzu_or_router_visible=true
- MUST show organized cables - cable_management_ok=true
- Installation must appear functional and complete

REJECT ONLY if:
- **ONT not visible** → REJECT
- **No GIZZU/router device visible** → REJECT
- **Cables messy/tangled** → REJECT
- **Installation appears incomplete** → REJECT

Include in your response: ont_visible, gizzu_or_router_visible, cable_management_ok, drop_label_visible, installation_complete, fibertime_notes"""
        elif step_number == 11:  # Green Lights
            is_test_project = project and project.lower() == "test"
            dr_mismatch_rule = """
- DR number mismatch (document but DON'T REJECT - test mode)""" if is_test_project else """
- ⚠️ DR NUMBER MISMATCH → **REJECT** (wrong installation!)"""

            extra_rules = f"""
IMPORTANT VALIDATION - LIGHT COUNTING:
⚠️ The Nokia ONT has 7 indicator POSITIONS: POWER, LINK, LAN, WPS, 2.4GHz, 5GHz, INTERNET
⚠️ You must count ONLY the lights that are actually ILLUMINATED (glowing/lit up)
⚠️ Do NOT count dark/off lights - only count lights that are ON

COUNTING INSTRUCTIONS:
1. Look at each indicator position on the ONT
2. Count ONLY lights that are visibly glowing (green, yellow, or any color)
3. Report: "X lights are ON: [list the specific lights that are illuminated]"
4. Example: "4 lights are ON: POWER, LINK, 2.4GHz, 5GHz" (if those 4 are glowing and others are dark)

PASS/FAIL CRITERIA:
- PASS if 4 or more lights are illuminated (ON/glowing)
- FAIL if fewer than 4 lights are illuminated

⚠️ CRITICAL - DR LABEL VERIFICATION:
1. Look for the DROP LABEL on the device (black text on yellow background sticker)
2. **EXTRACT THE DR NUMBER** from the label - format is usually "DR" followed by digits (e.g., DR1234567)
3. Compare extracted DR to expected: **{dr_number if dr_number else 'UNKNOWN'}**
4. Include "dr_number_on_label": "DRxxxxxxx" in your JSON response
5. If DR numbers DON'T MATCH, set "dr_mismatch": true and include both numbers in details
6. If label not visible/readable, set "dr_number_on_label": null
{"7. THIS IS TEST MODE - DR mismatch should be documented but NOT cause rejection" if is_test_project else "7. FOR REAL PROJECTS - DR mismatch MUST cause rejection (wrong installation!)"}

FIBERTIME STANDARDS CHECK (document but be lenient):
1. ANTENNAS: Check if WiFi antennas are upright (not folded down)
   - If antennas visible and upright, note "antennas_upright": true
   - If folded down or not visible, note for documentation (don't reject)
2. FIBERTIME STICKER: Look for Fibertime branding sticker on ONT front
   - Should be centered on the device
   - If visible and centered, note "fibertime_sticker_ok": true
   - If missing or off-center, note for documentation (don't reject)

CONNECTIVITY CHECK (document - doesn't affect approval):
- Identify which lights are on (POWER, LINK, LAN, 2.4GHz, 5GHz, INTERNET)
- Note if INTERNET light is off (connectivity concern to document)

ACCEPTABLE for photo approval:
- Some lights on, some off (document status)
- INTERNET light off (document but don't reject if 4+ lights on)
- Antennas folded down (document but don't reject)
- Fibertime sticker not perfectly centered
- DR label not visible (document but don't reject)

**REJECTION CRITERIA:**
- Less than 4 lights ON → REJECT{dr_mismatch_rule}

Include in your response: lights_count, dr_number_on_label, dr_mismatch, antennas_upright, fibertime_sticker_visible, fibertime_notes"""

        # Build JSON response template
        json_template = {
            "accepted": "true/false",
            "confidence": "0.0-1.0",
            "issues": "list issues if rejected, null if accepted",
            "details": "brief explanation including any readings or counts"
        }

        # Add serial_number field for Steps 8 & 9
        if step_number in [8, 9]:
            json_template["serial_number"] = "extracted serial number (REQUIRED if accepted=true)"

        # Add dr_number_on_label field for Step 11
        if step_number == 11:
            json_template["dr_number_on_label"] = "DR number from label (e.g., DR1234567) or null if not visible"
            json_template["dr_mismatch"] = "true if label DR doesn't match expected, false otherwise"

        json_str = json.dumps(json_template, indent=2)

        return f"""
Fiber installation photo verification.
Step {step_number}: {step_info['name']}{critical_note}

REQUIREMENTS: {step_info['description']}
Must show: {keywords}
{extra_rules}

⚠️ CRITICAL RULE - DO NOT CONTRADICT YOURSELF:
- If you say ANY required element is "not visible", "not shown", "missing", "obscured", "barely visible", or "cannot see", you MUST set accepted=false
- If accepted=true, your details MUST confirm ALL required elements are clearly visible
- NEVER accept a photo while describing missing elements
- **EXCEPTION FOR STEP 10**: drop_label is NOT a required element - you can set accepted=true even if drop_label_visible=false

DECISION LOGIC:
- PASS (accepted=true, confidence>=0.80): ALL required elements clearly visible, good quality
- BORDERLINE (accepted=true, confidence=0.60-0.79): Elements visible but borderline quality
- FAIL (accepted=false, confidence<0.60): Required elements missing, unclear, or photo unusable

RESPOND IN JSON:
{json_str}
"""

    def _parse_evaluation_response(
        self,
        content: str,
        step_info: Dict[str, Any],
        step_number: int
    ) -> Dict[str, Any]:
        """Parse the vision model's evaluation response."""
        try:
            # Try to extract JSON from response
            # Handle markdown code blocks
            if "```json" in content:
                content = content.split("```json")[1].split("```")[0]
            elif "```" in content:
                content = content.split("```")[1].split("```")[0]

            result = json.loads(content.strip())

            parsed = {
                "accepted": result.get("accepted", False),
                "confidence": float(result.get("confidence", 0.5)),
                "issues": result.get("issues"),
                "details": result.get("details", "")
            }

            # Extract serial number if present (Steps 8 & 9)
            if "serial_number" in result and result["serial_number"]:
                parsed["serial_number"] = str(result["serial_number"]).strip()

            # Extract element detection for multi-photo steps (Step 2)
            # Parse response text for element visibility flags
            details_text = parsed.get("details", "").lower()

            # Also check the raw JSON result for elements_found array
            elements_found = []

            # First, check if AI returned elements_found directly in JSON
            if "elements_found" in result and isinstance(result["elements_found"], list):
                elements_found = result["elements_found"]

            # If photo accepted, use more flexible element detection from text
            # Only detect elements if the photo was accepted (otherwise AI is saying they're NOT visible)
            if parsed["accepted"] and not elements_found:
                # Negative indicators - if these are present, the element is NOT visible
                negative_indicators = [
                    "not visible", "not shown", "cannot see", "can't see",
                    "not present", "missing", "not identifiable", "unclear",
                    "not in frame", "not captured", "barely visible"
                ]

                # POLE detection - flexible matching
                pole_terms = ["pole", "utility pole", "telephone pole", "power pole"]
                if any(term in details_text for term in pole_terms):
                    # Check it's not negated
                    pole_negated = any(f"pole {neg}" in details_text or f"pole is {neg}" in details_text
                                      for neg in ["not", "isn't", "cannot"])
                    if not pole_negated:
                        elements_found.append("pole")

                # DOME JOINT detection - flexible matching
                dome_terms = ["dome", "dome joint", "splice", "splice enclosure", "fiber enclosure", "junction"]
                if any(term in details_text for term in dome_terms):
                    dome_negated = any(f"dome {neg}" in details_text or f"joint {neg}" in details_text
                                      for neg in ["not", "isn't", "cannot"])
                    if not dome_negated:
                        elements_found.append("dome_joint")

                # CABLE RUN detection - flexible matching (very important!)
                cable_terms = [
                    "cable", "fiber cable", "fiber drop", "drop cable", "fibre",
                    "cable run", "cable running", "cable from", "cable to",
                    "thin black cable", "thin cable", "aerial cable",
                    "cable visible", "cable is visible", "cable can be seen"
                ]
                if any(term in details_text for term in cable_terms):
                    cable_negated = any(neg in details_text for neg in [
                        "cable not", "cable isn't", "no cable", "cannot see cable",
                        "cable barely", "cable is not"
                    ])
                    if not cable_negated:
                        elements_found.append("cable_run")

                # CONNECTION POINT detection - flexible matching (Step 2)
                connection_terms = [
                    "connection", "connection point", "hook", "bracket",
                    "anchor", "ring anchor", "attachment",
                    "where cable", "attaches to", "connects to", "attached to",
                    "connected to house", "connected to building"
                ]
                if any(term in details_text for term in connection_terms):
                    conn_negated = any(neg in details_text for neg in [
                        "connection not", "no connection",
                        "connection point not"
                    ])
                    if not conn_negated:
                        elements_found.append("connection_point")

                # ============================================================
                # STEP 3 ELEMENTS - Cable Entry Outside
                # ============================================================

                # CABLE_ENTRY_OUTSIDE detection
                entry_outside_terms = [
                    "cable entry", "entry point", "where cable enters",
                    "cable entering", "enters the building", "enters the house",
                    "penetration", "cable penetration", "wall entry",
                    "entry through", "coming through", "goes through"
                ]
                if any(term in details_text for term in entry_outside_terms):
                    entry_negated = any(neg in details_text for neg in [
                        "entry not", "entry point not", "no entry",
                        "cannot see entry", "entry is not"
                    ])
                    if not entry_negated:
                        elements_found.append("cable_entry_outside")

                # ============================================================
                # STEP 4 ELEMENTS - Cable Entry Inside
                # ============================================================

                # CABLE_ENTRY_INSIDE detection
                entry_inside_terms = [
                    "entry point", "cable entry", "where cable enters",
                    "cable coming through", "through the wall", "through wall",
                    "through ceiling", "through the roof", "penetration",
                    "inside entry", "interior entry", "from inside",
                    "cable enters", "enters from", "comes through"
                ]
                if any(term in details_text for term in entry_inside_terms):
                    inside_negated = any(neg in details_text for neg in [
                        "entry not", "entry point not", "no entry",
                        "cannot see entry", "entry is not"
                    ])
                    if not inside_negated:
                        elements_found.append("cable_entry_inside")

                # CABLE_ROUTING detection (Step 4)
                routing_terms = [
                    "cable routing", "routing", "cable runs", "cable running",
                    "cable path", "routed", "along the wall", "along wall",
                    "down the wall", "across the", "cable is routed",
                    "runs along", "runs to", "runs toward", "running to",
                    "toward ont", "toward the ont", "to ont location",
                    "clips", "cable clips", "secured", "fastened"
                ]
                if any(term in details_text for term in routing_terms):
                    routing_negated = any(neg in details_text for neg in [
                        "routing not", "no routing", "routing is not",
                        "route not", "not routed"
                    ])
                    if not routing_negated:
                        elements_found.append("cable_routing")

                # ONT_LOCATION detection (Step 4B, Step 5)
                ont_location_terms = [
                    "ont location", "ont mounting", "mounting area", "mounting location",
                    "where ont", "ont will be", "ont position", "planned location",
                    "installation area", "installation point", "wall area",
                    "mounting spot", "mounting point"
                ]
                if any(term in details_text for term in ont_location_terms):
                    ont_loc_negated = any(neg in details_text for neg in [
                        "ont location not", "no ont location", "location not"
                    ])
                    if not ont_loc_negated:
                        elements_found.append("ont_location")

                # ============================================================
                # STEP 5 ELEMENTS - Wall for Installation
                # Required: mounting_bracket, wall_plug
                # ============================================================

                # MOUNTING_BRACKET detection (Step 5 required element)
                mounting_bracket_terms = [
                    "mounting bracket", "bracket", "mount", "mounting",
                    "wall bracket", "ont bracket", "installation bracket",
                    "wall mount", "mounting point", "mounting area",
                    "where ont will be", "where the ont", "ont location",
                    "installation area", "installation point", "installation spot",
                    "suitable wall", "clear wall", "wall space", "wall area",
                    "mounting location", "mounting position", "mounting spot"
                ]
                if any(term in details_text for term in mounting_bracket_terms):
                    bracket_negated = any(neg in details_text for neg in [
                        "bracket not", "no bracket", "bracket is not",
                        "mount not", "no mount", "mounting not",
                        "not suitable", "unsuitable"
                    ])
                    if not bracket_negated:
                        elements_found.append("mounting_bracket")

                # WALL_PLUG detection (Step 5 required element)
                wall_plug_terms = [
                    "wall plug", "plug", "power outlet", "outlet",
                    "electrical outlet", "socket", "plug point",
                    "power source", "electrical point", "power nearby",
                    "outlet nearby", "outlet visible", "power available",
                    "power point", "electrical socket", "wall socket",
                    "power supply", "electricity", "electrical"
                ]
                if any(term in details_text for term in wall_plug_terms):
                    plug_negated = any(neg in details_text for neg in [
                        "plug not", "no plug", "plug is not",
                        "outlet not", "no outlet", "no power", "power not",
                        "socket not", "no socket"
                    ])
                    if not plug_negated:
                        elements_found.append("wall_plug")

                # FALLBACK: If photo accepted with high confidence but no elements detected,
                # check for generic positive indicators
                if not elements_found and parsed["confidence"] >= 0.75:
                    positive_generic = [
                        "all elements", "elements visible", "requirements met",
                        "clearly shows", "visible in the photo", "can be seen"
                    ]
                    if any(term in details_text for term in positive_generic):
                        # Log this for debugging
                        logger.info(f"Step 2: Using fallback element detection (high confidence accept)")

            # Add to parsed result if any elements found
            if elements_found:
                # Deduplicate
                parsed["elements_found"] = list(set(elements_found))

            # POST-VALIDATION: Detect contradictions in AI response
            response_text = (parsed.get("details", "") + " " + str(parsed.get("issues", ""))).lower()

            # Try to detect device type from response
            parsed["detected_device"] = None
            if "ont" in response_text:
                parsed["detected_device"] = "ONT"
            elif "ups" in response_text or "battery" in response_text:
                parsed["detected_device"] = "UPS"
            elif "router" in response_text or "wifi" in response_text:
                parsed["detected_device"] = "Router"

            # ============================================================
            # CRITICAL FIX v1.1.5: Detect "missing element" contradictions
            # v1.1.8: Fixed Step 5 element names (mounting_bracket, wall_plug)
            # AI says elements NOT visible but still accepts with high confidence
            # ============================================================

            parsed["contradiction_detected"] = False

            # Phrases that indicate required elements are MISSING
            missing_element_phrases = [
                # Explicit "not visible" statements
                "does not show", "doesn't show", "not shown",
                "not visible", "not clearly visible", "is not visible",
                "cannot see", "can't see", "cannot be seen",
                "not identifiable", "cannot identify",
                "not in frame", "not captured", "not included",
                "not present", "is absent", "missing from",
                "obscured", "blocked", "hidden",
                "barely visible", "hardly visible", "faintly visible",
                "too far", "too distant", "not close enough",
                "entry point hardware is not visible",
                "entry point is not visible",
                "cable entry point is not visible",  # Fixed: was "cable entry point" and "not" which evaluates to just "not"!
                "focus is on the sky",  # Common rejection reason
                "cannot determine", "unable to verify", "unable to confirm",
                "not shown in this photo", "not captured in this photo",
                "required element is not",  # Fixed: was "required element" and "not" which evaluates to just "not"!
                "does not meet", "doesn't meet", "fails to show",
                "insufficient", "inadequate", "unclear"
            ]

            # Check for missing element contradictions
            # If AI explicitly says something is NOT visible but accepted=true, REJECT
            # Step 10 requires ALL 4 elements: ONT, GIZZU, cable management, drop label
            if parsed["accepted"]:
                for phrase in missing_element_phrases:
                    if phrase in response_text:
                        # Step 10 exception: drop_label not required (checked in Step 11)
                        if step_number == 10:
                            # Check if "drop label" appears BEFORE this phrase (it's the subject)
                            phrase_idx = response_text.lower().find(phrase)
                            if phrase_idx >= 0:
                                # Look at text BEFORE the phrase (the subject)
                                before_text = response_text.lower()[max(0, phrase_idx-30):phrase_idx]
                                # If "drop label" or "label" is the subject, skip
                                if "drop label" in before_text or "drop_label" in before_text:
                                    logger.info(f"Step 10: Ignoring '{phrase}' - drop_label not required (checked in Step 11)")
                                    continue
                                # Also check for just "label" but only if no required element is the subject
                                if "label" in before_text and not any(req in before_text for req in ["ont", "gizzu", "router"]):
                                    logger.info(f"Step 10: Ignoring '{phrase}' - label not required (checked in Step 11)")
                                    continue

                        logger.warning(f"⚠️ CONTRADICTION: AI accepted but said: '{phrase}'")
                        parsed["accepted"] = False
                        parsed["issues"] = f"Photo rejected: AI detected missing/unclear elements. {parsed.get('details', '')}"
                        parsed["confidence"] = 0.35  # Force to "auto-reject" threshold
                        parsed["contradiction_detected"] = True
                        break

            # Additional check: High confidence but issues mentioned
            # If confidence is >=80% but AI describes issues, something is wrong
            if parsed["accepted"] and parsed["confidence"] >= 0.80:
                # Check if issues field is populated with rejection-type content
                issues_text = str(parsed.get("issues", "")).lower()
                if issues_text and any(word in issues_text for word in [
                    "not visible", "not shown", "missing", "unclear",
                    "cannot see", "not identifiable", "not captured"
                ]):
                    # Step 10 exception: drop_label issues are OK (checked in Step 11)
                    if step_number == 10 and any(lbl in issues_text for lbl in ["drop_label", "drop label", "label"]):
                        if not any(req in issues_text for req in ["ont", "gizzu", "router", "cable"]):
                            logger.info(f"Step 10: Ignoring drop_label in issues - checked in Step 11")
                        else:
                            logger.warning(f"⚠️ CONTRADICTION: High confidence ({parsed['confidence']}) but issues: {issues_text}")
                            parsed["accepted"] = False
                            parsed["confidence"] = 0.40
                            parsed["contradiction_detected"] = True
                    else:
                        logger.warning(f"⚠️ CONTRADICTION: High confidence ({parsed['confidence']}) but issues: {issues_text}")
                        parsed["accepted"] = False
                        parsed["confidence"] = 0.40
                        parsed["contradiction_detected"] = True

            # Override acceptance if AI explicitly states it's wrong device
            # NOTE: "gizzu" keywords only apply to Step 8 (ONT Serial) - GIZZU is expected in Steps 9, 10, 11
            device_contradiction_keywords = [
                "not an ont", "not ont", "this is a ups", "this is not",
                "battery backup", "power supply",
                "incorrect device", "wrong device", "not the correct"
            ]

            # Step 8 only: Also check for GIZZU mentions (wrong device for ONT serial step)
            if step_number == 8:
                device_contradiction_keywords.extend(["gup60wpro", "gizzu"])

            if parsed["accepted"] and any(keyword in response_text for keyword in device_contradiction_keywords):
                # Double-check: For Steps 9, 10, 11 - GIZZU mentions are EXPECTED, not errors
                if step_number in [9, 10, 11]:
                    # Only reject if it's a TRUE wrong device claim, not just mentioning GIZZU
                    actual_wrong_device = any(kw in response_text for kw in [
                        "not an ont", "not ont", "this is not", "incorrect device", "wrong device"
                    ])
                    if not actual_wrong_device:
                        logger.info(f"Step {step_number}: GIZZU mention is expected, not rejecting")
                    else:
                        logger.warning(f"⚠️ Contradiction detected: AI accepted but identified wrong device")
                        parsed["accepted"] = False
                        parsed["issues"] = "AI identified this as incorrect device type. " + parsed.get("details", "")
                        parsed["confidence"] = 0.0
                        parsed["contradiction_detected"] = True
                else:
                    logger.warning(f"⚠️ Contradiction detected: AI accepted but identified wrong device")
                    parsed["accepted"] = False
                    parsed["issues"] = "AI identified this as incorrect device type. " + parsed.get("details", "")
                    parsed["confidence"] = 0.0
                    parsed["contradiction_detected"] = True

            # SERIAL NUMBER FORMAT VALIDATION (Step 8 only - ONT Serial)
            # 🚨 MANDATORY ALCL-ONLY RULE: ONT serials MUST start with "ALCL"
            # Any other serial (N..., GU..., etc.) MUST be REJECTED
            if step_info.get("name") == "ONT Barcode/Serial" and "serial_number" in parsed:
                serial = parsed["serial_number"].upper()

                # Valid ONT serial prefix - ALCL ONLY (Alcatel-Lucent ONT devices)
                # This is the ONLY accepted prefix per SKILL.md mandatory rejection rule
                valid_ont_prefix = "ALCL"

                # Invalid UPS/Gizzu serial prefixes (common mistakes)
                invalid_ups_prefixes = ["N", "GU", "GZ", "GIZZU", "GUP"]

                # Check if serial starts with UPS/Gizzu prefix (common mistake)
                if any(serial.startswith(prefix) for prefix in invalid_ups_prefixes):
                    logger.warning(f"🚨 REJECTED: UPS/Gizzu serial in ONT step: {serial}")
                    parsed["accepted"] = False
                    parsed["issues"] = (
                        f"❌ REJECTED - This is NOT an ONT serial! "
                        f"The serial '{serial}' appears to be a UPS/Gizzu serial. "
                        f"ONT serials MUST start with 'ALCL'. "
                        f"Please photograph the ONT barcode label (usually on BACK or SIDE of the ONT device)."
                    )
                    parsed["confidence"] = 0.0
                    parsed.pop("serial_number", None)  # Remove invalid serial

                # MANDATORY REJECTION: Serial MUST start with ALCL
                elif not serial.startswith(valid_ont_prefix):
                    logger.warning(f"🚨 REJECTED: Non-ALCL serial format: {serial}")
                    parsed["accepted"] = False
                    parsed["issues"] = (
                        f"❌ REJECTED - Invalid ONT serial format! "
                        f"ONT serials MUST start with 'ALCL' (e.g., ALCLB4810453). "
                        f"The serial '{serial}' is not a valid ONT serial. "
                        f"Please photograph the correct ONT barcode label."
                    )
                    parsed["confidence"] = 0.0
                    parsed.pop("serial_number", None)  # Remove invalid serial

            return parsed

        except (json.JSONDecodeError, ValueError) as e:
            logger.warning(f"Failed to parse JSON response: {e}")

            # Fallback: check for keywords in response
            content_lower = content.lower()

            if "accept" in content_lower and "reject" not in content_lower:
                return {
                    "accepted": True,
                    "confidence": 0.7,
                    "issues": None,
                    "details": content[:200]
                }

            return {
                "accepted": False,
                "confidence": 0.3,
                "issues": "Could not determine photo quality. Please ensure photo is clear.",
                "details": content[:200]
            }

    async def handle_location(
        self,
        latitude: float,
        longitude: float,
        chat_id: str
    ) -> str:
        """
        Handle incoming location from technician.

        Validates location against database and asks for confirmation.

        Args:
            latitude: GPS latitude
            longitude: GPS longitude
            chat_id: Telegram chat ID

        Returns:
            Location verification result message
        """
        session = self.sessions.get(chat_id)
        if not session:
            return (
                "❌ No active session.\n\n"
                "Start with: /dr <number>\n"
                "Example: /dr 123456"
            )

        # Check if session is waiting for location
        if not session.waiting_for_location:
            return (
                "❌ Not waiting for location.\n\n"
                "Please follow the step instructions."
            )

        logger.info(f"Received location for DR {session.dr_number}: ({latitude}, {longitude})")

        # Store coordinates in session
        session.current_latitude = latitude
        session.current_longitude = longitude

        # Geocode coordinates to get address
        current_address = await self._geocode_coordinates(latitude, longitude)

        if not current_address:
            current_address = f"{latitude}, {longitude}"

        session.current_address = current_address

        # TEST MODE or GPS validation disabled: Accept location without 25m proximity validation
        if session.project.lower() == "test" or self.skip_gps_validation:
            session.waiting_for_location = False
            session.location_verified = True
            self._save_session(session)

            skip_reason = "test DR" if session.project.lower() == "test" else "GPS validation disabled"
            logger.info(f"DR {session.dr_number}: Location verified (proximity check skipped - {skip_reason})")

            return (
                f"✅ *Location Verified*\n\n"
                f"*Your Location:*\n{current_address}\n\n"
                f"*Coordinates:* {latitude:.6f}, {longitude:.6f}\n\n"
                f"📍 Proximity check skipped.\n\n"
                f"📸 *Ready for Step 1*\n\n"
                f"Please send the first photo (House Photo)."
            )

        # 📍 PROXIMITY VALIDATION: Compare with expected DR location from 1Map/Neon
        if session.expected_latitude and session.expected_longitude:
            # Calculate distance from expected DR site location
            distance_m = self._calculate_gps_distance(
                latitude,
                longitude,
                session.expected_latitude,
                session.expected_longitude
            )

            expected_address = session.expected_address or "Unknown"

            if distance_m <= 25:  # Within acceptable 25m radius
                # ✅ LOCATION MATCH - Allow user to confirm and proceed
                session.waiting_for_location = False
                session.waiting_for_address_confirmation = True
                self._save_session(session)

                inline_keyboard = {
                    "inline_keyboard": [
                        [
                            {"text": "✅ YES - Proceed", "callback_data": "location_confirm_yes"},
                            {"text": "❌ NO - Wrong Location", "callback_data": "location_confirm_no"}
                        ]
                    ]
                }

                return {
                    "text": (
                        f"✅ *Location Verified*\n\n"
                        f"*Your location:*\n{current_address}\n\n"
                        f"*Expected DR site:*\n{expected_address}\n\n"
                        f"*Distance:* {distance_m:.0f}m away\n\n"
                        f"✅ You are at the correct DR site!\n\n"
                        f"Proceed to Step 1?"
                    ),
                    "inline_keyboard": inline_keyboard
                }
            else:
                # ❌ LOCATION MISMATCH - BLOCK and provide options
                distance_km = distance_m / 1000
                session.waiting_for_location = False
                session.waiting_for_location_correction = True  # New state
                self._save_session(session)

                # Log the mismatch details for debugging
                logger.warning(
                    f"GPS LOCATION MISMATCH for DR {session.dr_number}: "
                    f"User=({latitude:.6f}, {longitude:.6f}) vs "
                    f"Expected=({session.expected_latitude:.6f}, {session.expected_longitude:.6f}), "
                    f"distance={distance_m:.1f}m, expected_address={expected_address}"
                )

                inline_keyboard = {
                    "inline_keyboard": [
                        [
                            {"text": "📍 Share Location Again", "callback_data": "location_retry"}
                        ],
                        [
                            {"text": "📝 Enter Address Manually", "callback_data": "location_manual_address"}
                        ],
                        [
                            {"text": "⚠️ Override (I'm at correct site)", "callback_data": "location_override"}
                        ]
                    ]
                }

                return {
                    "text": (
                        f"❌ *Location Mismatch - Cannot Proceed*\n\n"
                        f"*Your current location:*\n{current_address}\n"
                        f"GPS: `{latitude:.6f}, {longitude:.6f}`\n\n"
                        f"*Expected DR site location:*\n{expected_address}\n"
                        f"GPS: `{session.expected_latitude:.6f}, {session.expected_longitude:.6f}`\n\n"
                        f"*Distance apart:* {distance_m:.0f}m ({distance_km:.2f}km)\n\n"
                        f"⚠️ **You are too far from the DR site!**\n\n"
                        f"**Maximum allowed distance:** 25m\n\n"
                        f"📋 **Options:**\n\n"
                        f"1️⃣ **Share location again** - If you're at the wrong location\n"
                        f"2️⃣ **Enter address manually** - If GPS is inaccurate\n"
                        f"3️⃣ **Override** - Only if you're certain this is the correct DR site\n\n"
                        f"⚠️ *Note: Proceeding with wrong location may result in failed verification.*"
                    ),
                    "inline_keyboard": inline_keyboard
                }

        # No expected location from 1Map - check if there's a previously saved location
        existing_location = await self._get_dr_location(session.dr_number, session.project)

        if existing_location:
            # Compare with previously saved location
            existing_address = existing_location.get("address", "Unknown")
            distance_m = self._calculate_gps_distance(
                latitude,
                longitude,
                existing_location["latitude"],
                existing_location["longitude"]
            )

            session.waiting_for_location = False
            session.waiting_for_address_confirmation = True
            self._save_session(session)

            inline_keyboard = {
                "inline_keyboard": [
                    [
                        {"text": "✅ YES", "callback_data": "location_confirm_yes"},
                        {"text": "❌ NO", "callback_data": "location_confirm_no"}
                    ]
                ]
            }

            if distance_m < 100:
                return {
                    "text": (
                        f"📍 *Location Matched*\n\n"
                        f"*Your location:*\n{current_address}\n\n"
                        f"*Previously saved location:*\n{existing_address}\n\n"
                        f"*Distance:* {distance_m:.0f}m away\n\n"
                        f"✅ Locations match! Is this the correct DR site?"
                    ),
                    "inline_keyboard": inline_keyboard
                }
            else:
                distance_km = distance_m / 1000
                return {
                    "text": (
                        f"⚠️ *Location Different from Previous*\n\n"
                        f"*Your current location:*\n{current_address}\n\n"
                        f"*Previously saved location:*\n{existing_address}\n\n"
                        f"*Distance apart:* {distance_m:.0f}m ({distance_km:.2f}km)\n\n"
                        f"Is your current location correct?"
                    ),
                    "inline_keyboard": inline_keyboard
                }
        else:
            # No existing location - ask for confirmation
            session.waiting_for_location = False
            session.waiting_for_address_confirmation = True
            self._save_session(session)

            # Create inline keyboard with YES/NO buttons
            inline_keyboard = {
                "inline_keyboard": [
                    [
                        {"text": "✅ YES", "callback_data": "location_confirm_yes"},
                        {"text": "❌ NO", "callback_data": "location_confirm_no"}
                    ]
                ]
            }

            return {
                "text": (
                    f"📍 *Location Received*\n\n"
                    f"*Address:*\n{current_address}\n\n"
                    f"Is this the correct DR site location?"
                ),
                "inline_keyboard": inline_keyboard
            }

    async def handle_text_input(
        self,
        text: str,
        chat_id: str
    ) -> Union[str, dict, None]:
        """
        Handle text input when waiting for address confirmation or DR number detection.

        Args:
            text: Text message from user
            chat_id: Telegram chat ID

        Returns:
            Response message (str), response dict with inline_keyboard, or None if not handled
        """
        # First check if user typed a DR number (e.g., "drtest0808", "DR123456")
        text_clean = text.strip().upper()

        # Detect DR number pattern (with or without "DR" prefix)
        import re
        dr_match = re.match(r'^(DR)?(\d+|TEST\d+)$', text_clean, re.IGNORECASE)

        if dr_match:
            # User typed a DR number - route to /dr command handler
            dr_number = text_clean if text_clean.startswith("DR") else f"DR{text_clean}"
            return await self.handle_command("dr", [dr_number], chat_id)

        # Check for active session
        session = self.sessions.get(chat_id)
        if not session:
            return None  # Let normal command handling take over

        # Check if waiting for manual address entry (after location mismatch)
        if session.manual_address_entry:
            manual_address = text.strip()

            if len(manual_address) < 10:
                return (
                    "❌ Address too short. Please enter a complete address:\n\n"
                    "**Example:**\n"
                    "123 Main Street, Sandton, Johannesburg, 2196"
                )

            # 🔄 Geocode the manual address to GPS coordinates
            logger.info(f"Geocoding manual address: {manual_address}")
            geocoded = await self._geocode_address(manual_address)

            if not geocoded:
                return (
                    "❌ *Could not find GPS coordinates for this address*\n\n"
                    f"*You entered:* {manual_address}\n\n"
                    "⚠️ Please check the address and try again.\n\n"
                    "**Tips:**\n"
                    "• Include street number and name\n"
                    "• Include suburb/area\n"
                    "• Include city name\n\n"
                    "**Example:**\n"
                    "123 Main Street, Sandton, Johannesburg"
                )

            # Extract geocoded coordinates
            geocoded_lat = geocoded["latitude"]
            geocoded_lon = geocoded["longitude"]

            logger.info(f"Geocoded to: ({geocoded_lat}, {geocoded_lon})")

            # 📍 Validate geocoded GPS against expected DR location
            if session.expected_latitude and session.expected_longitude:
                distance_m = self._calculate_gps_distance(
                    geocoded_lat,
                    geocoded_lon,
                    session.expected_latitude,
                    session.expected_longitude
                )

                expected_address = session.expected_address or "Unknown"

                if distance_m <= 25:
                    # ✅ LOCATION MATCH - Save and proceed to Step 1
                    await self._save_dr_location(
                        session.dr_number,
                        session.project,
                        geocoded_lat,
                        geocoded_lon,
                        manual_address
                    )

                    session.current_latitude = geocoded_lat
                    session.current_longitude = geocoded_lon
                    session.current_address = manual_address
                    session.location_verified = True
                    session.proximity_validated = True
                    session.manual_address_entry = False
                    self._save_session(session)

                    step_info = VERIFICATION_STEPS[1]
                    instructions = step_info.get('instructions', '')

                    return (
                        f"✅ *Address Verified*\n\n"
                        f"*Your address:* {manual_address}\n\n"
                        f"*Expected DR site:* {expected_address}\n\n"
                        f"*Distance:* {distance_m:.0f}m away\n\n"
                        f"✅ You are at the correct DR site!\n\n"
                        f"📸 *Step 1/11:* {step_info['name']}\n"
                        f"_{step_info['description']}_\n\n"
                        f"{instructions}\n\n"
                        f"📤 **Send the photo when ready.**"
                    )
                else:
                    # ❌ LOCATION MISMATCH - Show options with inline keyboard
                    distance_km = distance_m / 1000
                    session.manual_address_entry = False  # Exit manual entry mode
                    session.waiting_for_location_correction = True
                    self._save_session(session)

                    # Return mismatch message with inline keyboard buttons
                    inline_keyboard = {
                        "inline_keyboard": [
                            [
                                {"text": "📍 Share Location Again", "callback_data": "location_retry"}
                            ],
                            [
                                {"text": "📝 Enter Address Manually", "callback_data": "location_manual_address"}
                            ],
                            [
                                {"text": "⚠️ Override (I'm at correct site)", "callback_data": "location_override"}
                            ]
                        ]
                    }

                    return {
                        "text": (
                            f"❌ *Address Location Mismatch - Cannot Proceed*\n\n"
                            f"*Your entered address:*\n{manual_address}\n\n"
                            f"*Geocoded to GPS:* ({geocoded_lat:.6f}, {geocoded_lon:.6f})\n\n"
                            f"*Expected DR site location:*\n{expected_address}\n\n"
                            f"*Distance apart:* {distance_m:.0f}m ({distance_km:.2f}km)\n\n"
                            f"⚠️ **The address you entered is too far from the DR site!**\n\n"
                            f"**Maximum allowed distance:** 25m\n\n"
                            f"📋 **Options:**\n\n"
                            f"1️⃣ **Share location again** - Use Telegram location sharing\n"
                            f"2️⃣ **Enter different address** - Try a different address\n"
                            f"3️⃣ **Override** - Only if you're certain this is correct\n\n"
                            f"⚠️ Choose an option below:"
                        ),
                        "inline_keyboard": inline_keyboard
                    }
            else:
                # No expected location to validate against - just save
                await self._save_dr_location(
                    session.dr_number,
                    session.project,
                    geocoded_lat,
                    geocoded_lon,
                    manual_address
                )

                session.current_latitude = geocoded_lat
                session.current_longitude = geocoded_lon
                session.current_address = manual_address
                session.location_verified = True
                session.manual_address_entry = False
                self._save_session(session)

                step_info = VERIFICATION_STEPS[1]
                instructions = step_info.get('instructions', '')

                return (
                    f"✅ *Address Saved*\n\n"
                    f"*Saved address:* {manual_address}\n\n"
                    f"📸 *Step 1/11:* {step_info['name']}\n"
                    f"_{step_info['description']}_\n\n"
                    f"{instructions}\n\n"
                    f"📤 **Send the photo when ready.**"
                )

        # Check if waiting for address confirmation (original location workflow)
        if not session.waiting_for_address_confirmation:
            return None  # Let normal command handling take over

        text_upper = text.strip().upper()

        if text_upper in ["YES", "Y", "CORRECT", "OK"]:
            # User confirmed address - save and proceed to Step 1
            if session.current_latitude and session.current_longitude and session.current_address:
                await self._save_dr_location(
                    session.dr_number,
                    session.project,
                    session.current_latitude,
                    session.current_longitude,
                    session.current_address
                )

                session.location_verified = True
                session.waiting_for_address_confirmation = False
                self._save_session(session)

                step_info = VERIFICATION_STEPS[1]
                instructions = step_info.get('instructions', '')

                return (
                    f"✅ *Location Verified*\n\n"
                    f"*Address:* {session.current_address}\n\n"
                    f"📸 *Step 1/11:* {step_info['name']}\n"
                    f"_{step_info['description']}_\n\n"
                    f"{instructions}\n\n"
                    f"📤 **Send the photo when ready.**"
                )
            else:
                return "❌ Location data missing. Please share your location again."

        elif text_upper in ["NO", "N", "INCORRECT", "WRONG"]:
            # User said address is incorrect - enable manual entry
            session.waiting_for_address_confirmation = False
            session.manual_address_entry = True
            self._save_session(session)

            return (
                "📝 *Please enter the correct address manually*\n\n"
                "Type the full street address for this DR site:\n\n"
                "**Format:**\n"
                "Street number, Street name, Suburb, City, Postal Code\n\n"
                "**Example:**\n"
                "123 Main Street, Sandton, Johannesburg, 2196"
            )

        else:
            return "❌ Please respond with YES or NO."

    async def handle_callback_query(
        self,
        callback_data: str,
        chat_id: str,
        message_id: int
    ) -> dict:
        """
        Handle inline keyboard button presses (callback queries).

        Args:
            callback_data: Callback data from button press
            chat_id: Telegram chat ID
            message_id: Message ID to edit

        Returns:
            Dictionary with response text and optional keyboard
        """
        session = self.sessions.get(chat_id)
        if not session:
            return {"text": "❌ Session expired. Please start a new DR verification."}

        # Handle location confirmation buttons
        if callback_data == "location_confirm_yes":
            # User confirmed address - save and proceed to Step 1
            if not session.waiting_for_address_confirmation:
                return {"text": "❌ Not waiting for address confirmation."}

            if session.current_latitude and session.current_longitude and session.current_address:
                await self._save_dr_location(
                    session.dr_number,
                    session.project,
                    session.current_latitude,
                    session.current_longitude,
                    session.current_address
                )

                session.location_verified = True
                session.waiting_for_address_confirmation = False
                self._save_session(session)

                step_info = VERIFICATION_STEPS[1]
                instructions = step_info.get('instructions', '')

                return {
                    "text": (
                        f"✅ *Location Verified*\n\n"
                        f"*Address:* {session.current_address}\n\n"
                        f"📸 *Step 1/11:* {step_info['name']}\n"
                        f"{step_info['description']}\n\n"
                        f"{instructions}\n\n"
                        f"📤 **Send the photo when ready.**"
                    ),
                    "edit_message": True,
                    "message_id": message_id
                }
            else:
                return {"text": "❌ Location data missing. Please share your location again."}

        elif callback_data == "location_confirm_no":
            # User said address is incorrect - ask for manual entry
            return {
                "text": (
                    "📝 *Please enter the correct address manually*\n\n"
                    "Type the street address for this DR site:\n\n"
                    "Example:\n"
                    "123 Main Street, Johannesburg"
                ),
                "edit_message": True,
                "message_id": message_id
            }

        # Handle location mismatch correction buttons
        elif callback_data == "location_retry":
            # User wants to share location again
            session.waiting_for_location = True
            session.waiting_for_location_correction = False
            self._save_session(session)

            return {
                "text": (
                    "📍 *Share Your Location Again*\n\n"
                    "Please use Telegram's location sharing feature to send your current GPS coordinates.\n\n"
                    "📱 *How to share:*\n"
                    "1. Tap the 📎 attachment icon\n"
                    "2. Select \"Location\"\n"
                    "3. Choose \"Share My Current Location\"\n\n"
                    "⚠️ Make sure you're at the correct DR site before sharing!"
                ),
                "edit_message": True,
                "message_id": message_id
            }

        elif callback_data == "location_manual_address":
            # User wants to enter address manually
            session.waiting_for_location = False
            session.waiting_for_location_correction = False
            session.waiting_for_address_confirmation = False
            session.manual_address_entry = True  # Enable manual address entry mode
            # Waiting for text input (handled in handle_text_input)
            self._save_session(session)

            return {
                "text": (
                    "📝 *Enter Address Manually*\n\n"
                    "Please type the full street address for this DR site:\n\n"
                    "**Format:**\n"
                    "Street number, Street name, Suburb, City, Postal Code\n\n"
                    "**Example:**\n"
                    "123 Main Street, Sandton, Johannesburg, 2196\n\n"
                    "⚠️ The address will be converted to GPS coordinates and validated against the expected DR location."
                ),
                "edit_message": True,
                "message_id": message_id
            }

        elif callback_data == "location_override":
            # User wants to override location mismatch with warning
            if not session.waiting_for_location_correction:
                return {"text": "❌ No location mismatch to override."}

            # Save location with override flag
            await self._save_dr_location(
                session.dr_number,
                session.project,
                session.current_latitude,
                session.current_longitude,
                session.current_address,
                override=True  # Flag as manually overridden
            )

            session.location_verified = True
            session.proximity_validated = False  # Mark as NOT proximity validated
            session.waiting_for_location_correction = False
            self._save_session(session)

            step_info = VERIFICATION_STEPS[1]
            instructions = step_info.get('instructions', '')

            return {
                "text": (
                    "⚠️ *Location Override Accepted*\n\n"
                    f"*Your location:* {session.current_address}\n\n"
                    "⚠️ **Warning:** You have overridden the location mismatch. "
                    "This DR verification may be flagged for review if the location is incorrect.\n\n"
                    f"📸 *Step 1/11:* {step_info['name']}\n"
                    f"{step_info['description']}\n\n"
                    f"{instructions}\n\n"
                    f"📤 **Send the photo when ready.**"
                ),
                "edit_message": True,
                "message_id": message_id
            }

        else:
            return {"text": f"❌ Unknown button: {callback_data}"}

    async def _advance_to_next_step(
        self,
        chat_id: str,
        success_message: Optional[str] = None,
        failure_message: Optional[str] = None
    ) -> str:
        """Advance to the next verification step (skipping already-passed steps)."""
        session = self.sessions.get(chat_id)
        if not session:
            return "❌ Session expired."

        # Find next incomplete step (skip over already-passed steps)
        original_step = session.current_step
        incomplete_steps = self._get_incomplete_steps(session)

        # Filter to steps AFTER current (we just finished current)
        future_incomplete = [s for s in incomplete_steps if s > original_step]

        if future_incomplete:
            # Jump to next incomplete step
            session.current_step = future_incomplete[0]
            skipped_count = session.current_step - original_step - 1
            if skipped_count > 0:
                logger.info(f"DR {session.dr_number}: Skipping {skipped_count} already-passed steps, jumping to step {session.current_step}")
        else:
            # No more incomplete steps after current - check if any remain before
            remaining_incomplete = [s for s in incomplete_steps if s <= original_step and s != original_step]
            if remaining_incomplete:
                # Go back to earliest incomplete step
                session.current_step = remaining_incomplete[0]
                logger.info(f"DR {session.dr_number}: Wrapping back to incomplete step {session.current_step}")
            else:
                # All steps complete
                session.current_step = 12
                session.update_activity()
                self._save_session(session)
                return await self._complete_session(chat_id)

        session.update_activity()
        self._save_session(session)  # Persist progress

        if session.current_step > 11:
            # All steps complete
            return await self._complete_session(chat_id)

        step_info = VERIFICATION_STEPS[session.current_step]

        prefix = ""
        if success_message:
            prefix = f"{success_message}\n\n"
        elif failure_message:
            prefix = f"{failure_message}\n\n"

        instructions = step_info.get('instructions', '')

        # Show "Next Step" clearly when previous photo was approved
        if success_message:
            step_header = f"📸 ➡️ *Next Step {session.current_step}/11:* {step_info['name']}"
        else:
            step_header = f"📸 *Step {session.current_step}/11:* {step_info['name']}"

        # Include progress summary when skipping (failure_message indicates skip/auto-advance)
        progress_section = ""
        if failure_message and "skip" in failure_message.lower():
            progress_section = f"\n\n{self._get_progress_summary(session, highlight_step=session.current_step)}\n"

        return (
            f"{prefix}"
            f"{step_header}\n"
            f"{step_info['description']}\n\n"
            f"{progress_section}"
            f"{instructions}\n\n"
            f"📤 **Send the photo when ready.**"
        )

    async def _complete_session(self, chat_id: str) -> str:
        """Complete the verification session."""
        session = self.sessions.get(chat_id)
        if not session:
            return "Session not found."

        # Mark as completed and save
        session.current_step = 12  # Mark as completed (11 steps total)
        session.update_activity()
        self._save_session(session)

        # Determine if all steps passed
        all_passed = len(session.auto_advanced_steps) == 0
        completed = 11 - len(session.auto_advanced_steps)

        # Mark session as completed in database
        if hasattr(session, 'db_session_id') and session.db_session_id and self.db_pool:
            try:
                async with self.db_pool.acquire() as conn:
                    await conn.execute(
                        """
                        SELECT complete_session($1::uuid, $2, $3)
                        """,
                        session.db_session_id,
                        all_passed,
                        "all_steps_passed" if all_passed else f"partial_completion_{completed}_of_11"
                    )
                    logger.info(
                        f"✅ Session completed in database: DR {session.dr_number} "
                        f"({'ALL PASSED' if all_passed else f'{completed}/11 passed'})"
                    )
            except Exception as e:
                logger.error(f"Failed to mark session as completed in database: {e}")

        # Move to completed archive
        file_path = self._get_session_file_path(session.dr_number, session.chat_id)
        archive_path = self.sessions_dir / "completed" / file_path.name
        archive_path.parent.mkdir(exist_ok=True)
        if file_path.exists():
            file_path.rename(archive_path)

        # Remove from active sessions
        self.sessions.pop(chat_id, None)

        # Build detailed step-by-step summary
        step_details = []
        for step_num in range(1, 12):
            step_info = VERIFICATION_STEPS.get(step_num, {})
            step_name = step_info.get('name', f'Step {step_num}')[:18]

            if step_num in session.step_results:
                result = session.step_results[step_num]
                # Check for special info (serial numbers, DR label)
                extra_info = ""
                if step_num == 8 and result.get('serial_number'):
                    extra_info = f" `{result['serial_number'][:12]}`"
                elif step_num == 9 and result.get('serial_number'):
                    extra_info = f" `{result['serial_number'][:12]}`"
                elif step_num == 11:
                    dr_on_label = result.get('dr_number_on_label')
                    if dr_on_label:
                        if dr_on_label.upper() == session.dr_number.upper():
                            extra_info = f" ✓ `{dr_on_label}`"
                        else:
                            extra_info = f" ⚠️ `{dr_on_label}`"
                step_details.append(f"  ✅ {step_num}. {step_name}{extra_info}")
            elif step_num in session.auto_advanced_steps:
                step_details.append(f"  ⏭️ {step_num}. {step_name} _(skipped)_")
            else:
                step_details.append(f"  ⬜ {step_num}. {step_name}")

        step_summary = "\n".join(step_details)

        # Check Step 11 DR label match
        dr_label_note = ""
        if 11 in session.step_results:
            step11_result = session.step_results[11]
            dr_on_label = step11_result.get('dr_number_on_label')
            if dr_on_label:
                if dr_on_label.upper() == session.dr_number.upper():
                    dr_label_note = f"\n\n🏷️ *DR Label Verified:* `{dr_on_label}` ✓ Match!"
                else:
                    dr_label_note = f"\n\n⚠️ *DR Label Mismatch:*\n• Expected: `{session.dr_number}`\n• On label: `{dr_on_label}`"
            else:
                dr_label_note = "\n\n🏷️ *DR Label:* Not visible/readable"

        # Calculate elapsed time
        elapsed = datetime.utcnow() - session.started_at
        elapsed_mins = int(elapsed.total_seconds() // 60)
        elapsed_secs = int(elapsed.total_seconds() % 60)

        # Build completion message based on score
        if all_passed:
            # Perfect score - celebrate!
            message = (
                f"🏆🎉 *PERFECT SCORE!* 🎉🏆\n\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"*DR:* `{session.dr_number}`\n"
                f"*Project:* {session.project.upper()}\n"
                f"*Time:* {elapsed_mins}m {elapsed_secs}s\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"✅ *11/11 Steps Verified!*\n\n"
                f"📋 *Step Summary:*\n{step_summary}"
                f"{dr_label_note}\n\n"
                f"🌟 *Excellent work!* All photos passed QA verification.\n\n"
                f"This DR is now cleared for processing. 👏"
            )
        elif completed >= 9:
            # Good score (9-10 out of 11)
            steps_str = ", ".join(str(s) for s in sorted(session.auto_advanced_steps))
            message = (
                f"🎉 *Verification Complete!*\n\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"*DR:* `{session.dr_number}`\n"
                f"*Project:* {session.project.upper()}\n"
                f"*Time:* {elapsed_mins}m {elapsed_secs}s\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"✅ *{completed}/11 Steps Passed*\n\n"
                f"📋 *Step Summary:*\n{step_summary}"
                f"{dr_label_note}\n\n"
                f"⚠️ *For QA review:* Steps {steps_str}\n"
                f"_QA team will review these steps._"
            )
        else:
            # Lower score - needs improvement
            steps_str = ", ".join(str(s) for s in sorted(session.auto_advanced_steps))
            message = (
                f"📋 *Verification Complete*\n\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"*DR:* `{session.dr_number}`\n"
                f"*Project:* {session.project.upper()}\n"
                f"*Time:* {elapsed_mins}m {elapsed_secs}s\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"*{completed}/11 Steps Passed*\n\n"
                f"📋 *Step Summary:*\n{step_summary}"
                f"{dr_label_note}\n\n"
                f"⚠️ *For QA review:* Steps {steps_str}\n\n"
                f"💡 *Tip:* Review photo requirements for flagged steps."
            )

        return message

    async def _save_training_data(
        self,
        photo_data: bytes,
        dr_number: str,
        step_number: int,
        result: Dict[str, Any]
    ):
        """
        Save photo and evaluation result for future model training.

        Creates:
        - {dr_number}_{step}_{timestamp}.jpg - Photo file
        - {dr_number}_{step}_{timestamp}.json - Metadata/labels
        """
        try:
            timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
            base_name = f"{dr_number}_step{step_number}_{timestamp}"

            # Save photo
            photo_path = self.training_data_dir / f"{base_name}.jpg"
            photo_path.write_bytes(photo_data)

            # Save metadata
            metadata = {
                "dr_number": dr_number,
                "step_number": step_number,
                "step_name": VERIFICATION_STEPS[step_number]["name"],
                "timestamp": timestamp,
                "ai_result": result,
                "model": "gemma-3-4b",
                "needs_human_review": not result.get("accepted", False)
            }

            metadata_path = self.training_data_dir / f"{base_name}.json"
            metadata_path.write_text(json.dumps(metadata, indent=2))

            logger.debug(f"Saved training data: {base_name}")

        except Exception as e:
            logger.error(f"Failed to save training data: {e}")

    async def _save_step_photo(
        self,
        photo_data: bytes,
        dr_number: str,
        project: str,
        step_number: int,
        step_name: str,
        serial_number: Optional[str] = None
    ) -> Optional[str]:
        """
        Save photo permanently for ALL verification steps.

        Creates organized storage matching existing Velo Photo Bot structure:
        - data/dr_photos/{project}/{dr_number}/step1_house_photo_{timestamp}.jpg
        - data/dr_photos/{project}/{dr_number}/step8_ont_serial_{serial}_{timestamp}.jpg
        - etc.

        Args:
            photo_data: Raw photo bytes
            dr_number: DR number
            project: Project name (e.g., 'velocity', 'test')
            step_number: Step number (1-11)
            step_name: Step name (e.g., 'House Photo', 'ONT Barcode/Serial')
            serial_number: Extracted serial number (only for steps 8 & 9)

        Returns:
            Relative photo path if successful, None otherwise
        """
        try:
            # Normalize project name to match viewer's expected capitalization
            # (e.g., "test" → "Test", "velocity" → "Velocity")
            normalized_project = project.capitalize()

            # Create project/DR-specific directory (matching existing structure)
            dr_dir = self.dr_photos_dir / normalized_project / dr_number
            dr_dir.mkdir(parents=True, exist_ok=True)

            # Create filename based on step type
            timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")

            # Sanitize step name for filename (lowercase, replace spaces with underscores)
            safe_step_name = step_name.lower().replace(" ", "_").replace("/", "_")

            # For steps with serial numbers (8 & 9), include serial in filename
            if serial_number:
                safe_serial = "".join(c for c in serial_number if c.isalnum() or c in "-_")
                filename = f"step{step_number}_{safe_step_name}_{safe_serial}_{timestamp}.jpg"
            else:
                filename = f"step{step_number}_{safe_step_name}_{timestamp}.jpg"

            # Save photo
            photo_path = dr_dir / filename
            photo_path.write_bytes(photo_data)

            # Return relative path from project root
            relative_path = photo_path.relative_to(project_root)
            logger.info(f"💾 Saved step photo: {relative_path}")

            return str(relative_path)

        except Exception as e:
            logger.error(f"Failed to save step photo: {e}")
            return None


# ============================================================================
# INTEGRATION HELPERS
# ============================================================================

def register_dr_qa_commands(telegram_adapter, vision_endpoint: str = "http://localhost:1234"):
    """
    Register DR QA bot commands with the Telegram adapter.

    Call this to enable /dr command, photo handling, location handling, and text input.

    Args:
        telegram_adapter: TelegramAdapter instance
        vision_endpoint: LM Studio vision API endpoint

    Returns:
        DRQABot instance
    """
    bot = DRQABot(telegram_adapter, vision_endpoint)

    # Register /dr command handler
    async def handle_dr_command(args: str, message_data: Dict[str, Any]) -> None:
        """Handle /dr command from Telegram."""
        chat_id = str(message_data.get("chat", {}).get("id", ""))

        # Extract user info from message
        user_from = message_data.get("from", {})
        user_info = {
            "first_name": user_from.get("first_name"),
            "last_name": user_from.get("last_name"),
            "username": user_from.get("username")
        }

        args_list = args.split() if args else []
        result = await bot.handle_command("dr", args_list, chat_id, user_info)
        await telegram_adapter.send_message(result, chat_id=chat_id)

    telegram_adapter.command_handlers["dr"] = handle_dr_command

    # Register /address command handler (Step 1 GPS fallback)
    async def handle_address_command(args: str, message_data: Dict[str, Any]) -> None:
        """Handle /address command for manual address entry."""
        chat_id = str(message_data.get("chat", {}).get("id", ""))
        result = await bot.handle_address_command(args, chat_id)
        await telegram_adapter.send_message(result, chat_id=chat_id)

    telegram_adapter.command_handlers["address"] = handle_address_command

    # Register photo handler
    async def handle_photo(file_id: str, chat_id: str, caption: Optional[str] = None) -> str:
        """Handle photo submission from Telegram."""
        return await bot.handle_photo(file_id, chat_id, caption)

    telegram_adapter.photo_handler = handle_photo

    # Register location handler
    async def handle_location(latitude: float, longitude: float, chat_id: str) -> str:
        """Handle location sharing from Telegram."""
        return await bot.handle_location(latitude, longitude, chat_id)

    telegram_adapter.location_handler = handle_location

    # Register text input handler (for address confirmation and manual address entry)
    async def handle_text(text: str, chat_id: str) -> Union[str, dict, None]:
        """Handle text input from Telegram (for address confirmation and manual address entry)."""
        return await bot.handle_text_input(text, chat_id)

    telegram_adapter.text_handler = handle_text

    # Register callback query handler (for inline keyboard buttons)
    async def handle_callback(callback_data: str, chat_id: str, message_id: int) -> dict:
        """Handle callback query from inline keyboard buttons."""
        return await bot.handle_callback_query(callback_data, chat_id, message_id)

    telegram_adapter.callback_handler = handle_callback

    logger.info("DR QA Bot registered with /dr command, photo handler, location handler, text handler, and callback handler")

    return bot
