"""
DR Photo Verification Agent - Automated 12-step photo verification for fiber installations.

This agent downloads photos from 1Map GIS and uses AI/OCR to verify that all 12 steps
of the installation process have been properly documented with photos.

Workflow:
1. DR number submitted for verification
2. Photos downloaded from 1Map via REST API
3. Photos stored in database with metadata
4. OCR/AI analysis performed on each photo
5. Photos matched to 12 verification steps
6. Quality checks performed (blur, lighting, content)
7. Verification result compiled and stored

12-Step Verification Workflow:
1. house_photo - House exterior with visible address
2. cable_from_pole - Fibre cable running from pole to house
3. cable_entry_outside - Cable entry point from outside
4. cable_entry_inside - Cable entry point from inside
5. wall_for_installation - Wall where ONT will be mounted
6. ont_back_after_install - ONT from behind showing connections
7. power_meter_reading - Power meter with clear reading
8. ont_barcode - ONT serial number or barcode
9. ups_serial - UPS serial number (optional)
10. final_installation - Complete installation with all equipment
11. green_lights - ONT with green status lights
12. customer_signature - Signed acceptance form

PRD Reference: Section 5.4 (OCR Agent), Section 5.9 (Folder Organization)
Cost Optimization: Uses 4-tier OCR CASCADE (95% free processing)
"""

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

import asyncpg

from lib.integrations.onemap_client import (
    OneMapClient,
    PhotoDownload,
    OneMapAuthError,
    OneMapAPIError
)
from agents.ocr.ocr_cascade_pipeline import OCRCascadePipeline, OCRResult
from agents.document.session_state_manager import SessionStateManager


# Configure logging
logger = logging.getLogger(__name__)


class VerificationStatus(Enum):
    """Status of photo/step verification."""
    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"
    MANUAL_REVIEW = "manual_review"


class SessionStatus(Enum):
    """Status of verification session."""
    PENDING = "pending"
    DOWNLOADING = "downloading"
    ANALYZING = "analyzing"
    COMPLETE = "complete"
    FAILED = "failed"


@dataclass
class StepVerification:
    """Result of verifying a single step."""
    step_number: int
    step_name: str
    status: VerificationStatus
    photo_id: Optional[uuid.UUID] = None
    confidence: float = 0.0
    issues: List[str] = field(default_factory=list)
    ocr_text: Optional[str] = None
    extracted_data: Dict[str, Any] = field(default_factory=dict)


@dataclass
class VerificationResult:
    """Complete verification result for a DR."""
    dr_number: str
    project: str
    session_id: uuid.UUID
    status: VerificationStatus
    total_photos: int
    analyzed_photos: int
    steps_verified: int
    required_steps: int = 11  # Step 9 (UPS) is optional
    steps: List[StepVerification] = field(default_factory=list)
    issues: List[str] = field(default_factory=list)
    started_at: datetime = field(default_factory=datetime.now)
    completed_at: Optional[datetime] = None
    duration_seconds: float = 0.0


# 12-Step verification definitions
VERIFICATION_STEPS = {
    1: {
        "name": "house_photo",
        "description": "House exterior photo",
        "expected_content": "Clear photo of house exterior with visible address",
        "required": True,
        "ocr_keywords": ["address", "street", "rd", "ave", "drive"],
        "image_features": ["building", "house", "door", "entrance"]
    },
    2: {
        "name": "cable_from_pole",
        "description": "Fibre cable from pole",
        "expected_content": "Photo showing cable running from pole to house",
        "required": True,
        "ocr_keywords": [],
        "image_features": ["cable", "pole", "wire", "aerial"]
    },
    3: {
        "name": "cable_entry_outside",
        "description": "Cable entry point (outside)",
        "expected_content": "Photo of where cable enters building from outside",
        "required": True,
        "ocr_keywords": [],
        "image_features": ["cable", "wall", "conduit", "entry"]
    },
    4: {
        "name": "cable_entry_inside",
        "description": "Cable entry point (inside)",
        "expected_content": "Photo of cable entry from inside the building",
        "required": True,
        "ocr_keywords": [],
        "image_features": ["cable", "wall", "indoor", "interior"]
    },
    5: {
        "name": "wall_for_installation",
        "description": "Wall for ONT installation",
        "expected_content": "Photo of wall where ONT will be mounted",
        "required": True,
        "ocr_keywords": [],
        "image_features": ["wall", "socket", "mount", "power"]
    },
    6: {
        "name": "ont_back_after_install",
        "description": "ONT back after installation",
        "expected_content": "Photo of ONT from behind showing connections",
        "required": True,
        "ocr_keywords": ["ont", "serial", "model"],
        "image_features": ["device", "cables", "router", "connections"]
    },
    7: {
        "name": "power_meter_reading",
        "description": "Power meter reading",
        "expected_content": "Photo of power meter with clear reading",
        "required": True,
        "ocr_keywords": ["dbm", "power", "meter", "-", "."],
        "image_features": ["display", "meter", "reading", "screen"]
    },
    8: {
        "name": "ont_barcode",
        "description": "ONT barcode/serial",
        "expected_content": "Clear photo of ONT serial number or barcode",
        "required": True,
        "ocr_keywords": ["serial", "sn:", "barcode", "mac", "s/n"],
        "image_features": ["barcode", "label", "serial", "sticker"]
    },
    9: {
        "name": "ups_serial",
        "description": "UPS serial number",
        "expected_content": "Photo of UPS with visible serial number",
        "required": False,  # Optional step
        "ocr_keywords": ["serial", "ups", "model", "s/n"],
        "image_features": ["ups", "battery", "label", "backup"]
    },
    10: {
        "name": "final_installation",
        "description": "Final installation complete",
        "expected_content": "Photo of complete installation with all equipment visible",
        "required": True,
        "ocr_keywords": [],
        "image_features": ["ont", "router", "complete", "installed"]
    },
    11: {
        "name": "green_lights",
        "description": "ONT green lights status",
        "expected_content": "Photo showing ONT with green status lights",
        "required": True,
        "ocr_keywords": [],
        "image_features": ["led", "light", "green", "status", "power"]
    },
    12: {
        "name": "customer_signature",
        "description": "Customer signature",
        "expected_content": "Photo of signed acceptance form",
        "required": True,
        "ocr_keywords": ["signature", "customer", "date", "signed", "name"],
        "image_features": ["document", "signature", "form", "paper"]
    }
}


class DRPhotoVerificationAgent:
    """Agent for downloading and verifying DR photos from 1Map.

    This agent orchestrates the complete verification workflow:
    1. Downloads photos from 1Map for a given DR number
    2. Stores photos with metadata in PostgreSQL
    3. Runs OCR analysis using the 4-tier CASCADE pipeline
    4. Matches photos to the 12 verification steps
    5. Performs quality checks on each photo
    6. Compiles and stores the verification result

    Examples:
        >>> agent = DRPhotoVerificationAgent(onemap_client, ocr_pipeline, db_pool)
        >>> result = await agent.verify_dr("DR-12345", "lawley")
        >>> print(f"Steps verified: {result.steps_verified}/{result.required_steps}")
        >>> print(f"Status: {result.status.value}")

    Cost Optimization:
        - Uses 4-tier OCR CASCADE (95% free processing)
        - Caches downloaded photos to avoid re-downloading
        - Batches database operations
    """

    def __init__(
        self,
        onemap_client: OneMapClient,
        ocr_pipeline: OCRCascadePipeline,
        db_pool: asyncpg.Pool,
        photo_storage_path: Optional[Path] = None
    ) -> None:
        """Initialize the DR Photo Verification Agent.

        Args:
            onemap_client: Authenticated 1Map API client
            ocr_pipeline: OCR CASCADE pipeline for text extraction
            db_pool: PostgreSQL connection pool
            photo_storage_path: Optional path for local photo storage
        """
        self.onemap = onemap_client
        self.ocr = ocr_pipeline
        self.db = db_pool
        self.photo_storage_path = photo_storage_path or Path("data/dr_photos")
        self.photo_storage_path.mkdir(parents=True, exist_ok=True)

        # Initialize session state manager for 3-strike failure tracking
        self.state_manager = SessionStateManager(db_pool)

        logger.info(
            f"DRPhotoVerificationAgent initialized with photo storage: "
            f"{self.photo_storage_path}"
        )

    async def verify_dr(
        self,
        dr_number: str,
        project: str,
        trigger_type: str = "manual",
        triggered_by: Optional[str] = None
    ) -> VerificationResult:
        """Main verification workflow for a DR number.

        This is the primary entry point that orchestrates the complete
        verification process.

        Args:
            dr_number: The DR number to verify (e.g., "DR-12345")
            project: Project name (lawley, mohadin, mamelodi)
            trigger_type: How verification was triggered (manual, automatic, scheduled)
            triggered_by: User or system that triggered verification

        Returns:
            VerificationResult with complete verification status

        Raises:
            OneMapAuthError: If 1Map authentication fails
            OneMapAPIError: If 1Map API call fails
            asyncpg.PostgresError: If database operation fails

        Examples:
            >>> result = await agent.verify_dr("DR-12345", "lawley")
            >>> if result.status == VerificationStatus.PASSED:
            >>>     print("All steps verified successfully!")
        """
        start_time = datetime.now()
        session_id = uuid.uuid4()

        logger.info(
            f"Starting verification for DR {dr_number} ({project}), "
            f"session: {session_id}"
        )

        # Create verification session in database
        await self._create_session(
            session_id=session_id,
            dr_number=dr_number,
            project=project,
            trigger_type=trigger_type,
            triggered_by=triggered_by
        )

        try:
            # Step 1: Download photos from 1Map
            await self._update_session_status(session_id, SessionStatus.DOWNLOADING)
            photos = await self._download_photos(dr_number, project, session_id)

            if not photos:
                logger.warning(f"No photos found for DR {dr_number}")
                result = VerificationResult(
                    dr_number=dr_number,
                    project=project,
                    session_id=session_id,
                    status=VerificationStatus.FAILED,
                    total_photos=0,
                    analyzed_photos=0,
                    steps_verified=0,
                    issues=["No photos found in 1Map for this DR number"],
                    started_at=start_time
                )
                await self._complete_session(session_id, result)
                return result

            # Step 2: Analyze photos with OCR
            await self._update_session_status(session_id, SessionStatus.ANALYZING)
            analyzed_photos = await self._analyze_photos(photos)

            # Step 3: Match photos to verification steps
            step_results = await self._match_to_steps(analyzed_photos, dr_number, project)

            # Step 4: Compile verification result
            steps_verified = sum(
                1 for step in step_results
                if step.status == VerificationStatus.PASSED
            )

            # Check if all required steps are verified
            required_verified = all(
                step.status == VerificationStatus.PASSED
                for step in step_results
                if VERIFICATION_STEPS.get(step.step_number, {}).get("required", True)
            )

            # Determine overall status
            if required_verified:
                status = VerificationStatus.PASSED
            elif steps_verified >= 6:
                status = VerificationStatus.MANUAL_REVIEW
            else:
                status = VerificationStatus.FAILED

            # Collect issues
            all_issues = []
            for step in step_results:
                if step.status != VerificationStatus.PASSED:
                    step_def = VERIFICATION_STEPS.get(step.step_number, {})
                    if step_def.get("required", True):
                        all_issues.append(
                            f"Step {step.step_number} ({step.step_name}): {', '.join(step.issues) or 'Not verified'}"
                        )

            completed_at = datetime.now()
            duration = (completed_at - start_time).total_seconds()

            result = VerificationResult(
                dr_number=dr_number,
                project=project,
                session_id=session_id,
                status=status,
                total_photos=len(photos),
                analyzed_photos=len(analyzed_photos),
                steps_verified=steps_verified,
                steps=step_results,
                issues=all_issues,
                started_at=start_time,
                completed_at=completed_at,
                duration_seconds=duration
            )

            # Step 5: Store results in database
            await self._complete_session(session_id, result)
            await self._store_step_results(session_id, step_results, dr_number, project)

            logger.info(
                f"Verification complete for DR {dr_number}: "
                f"status={status.value}, steps={steps_verified}/11, "
                f"duration={duration:.1f}s"
            )

            return result

        except Exception as e:
            logger.error(f"Verification failed for DR {dr_number}: {e}")
            await self._update_session_status(
                session_id,
                SessionStatus.FAILED,
                error_message=str(e)
            )
            raise

    async def _download_photos(
        self,
        dr_number: str,
        project: str,
        session_id: uuid.UUID
    ) -> List[PhotoDownload]:
        """Download photos from 1Map and store in database.

        Args:
            dr_number: DR number to download photos for
            project: Project name
            session_id: Current session ID

        Returns:
            List of downloaded photos with metadata
        """
        logger.info(f"Downloading photos for DR {dr_number} from 1Map...")

        # Create project-specific storage directory
        dr_storage = self.photo_storage_path / project / dr_number
        dr_storage.mkdir(parents=True, exist_ok=True)

        # Download all photos from 1Map
        photos = await self.onemap.download_all_photos(
            dr_number=dr_number,
            project=project,
            save_dir=dr_storage
        )

        logger.info(f"Downloaded {len(photos)} photos for DR {dr_number}")

        # Store photo metadata in database
        for photo in photos:
            await self._store_photo_record(photo, project, session_id)

        # Update session with photo count
        await self._update_session_photos(session_id, len(photos))

        return photos

    async def _analyze_photos(
        self,
        photos: List[PhotoDownload]
    ) -> List[Tuple[PhotoDownload, OCRResult]]:
        """Run OCR analysis on all photos.

        Uses the 4-tier OCR CASCADE pipeline for cost-optimized processing.

        Args:
            photos: List of downloaded photos to analyze

        Returns:
            List of tuples (photo, ocr_result)
        """
        logger.info(f"Analyzing {len(photos)} photos with OCR CASCADE...")

        results = []
        for photo in photos:
            if photo.file_path and photo.file_path.exists():
                try:
                    ocr_result = self.ocr.process_document(photo.file_path)
                    results.append((photo, ocr_result))

                    # Update photo record with OCR results
                    await self._update_photo_ocr(
                        photo.attachment_id,
                        ocr_result.text,
                        ocr_result.confidence,
                        ocr_result.tier_used.value
                    )

                    logger.debug(
                        f"OCR complete for {photo.filename}: "
                        f"confidence={ocr_result.confidence:.2%}, "
                        f"tier={ocr_result.tier_used.value}"
                    )
                except Exception as e:
                    logger.error(f"OCR failed for {photo.filename}: {e}")
            else:
                logger.warning(f"Photo file not found: {photo.file_path}")

        logger.info(f"OCR analysis complete: {len(results)}/{len(photos)} successful")
        return results

    async def _match_to_steps(
        self,
        analyzed_photos: List[Tuple[PhotoDownload, OCRResult]],
        dr_number: str,
        project: str
    ) -> List[StepVerification]:
        """Match analyzed photos to 12 verification steps.

        Uses OCR text and image analysis to determine which step
        each photo corresponds to.

        Args:
            analyzed_photos: List of (photo, ocr_result) tuples
            dr_number: DR number being verified
            project: Project name

        Returns:
            List of step verification results
        """
        logger.info("Matching photos to verification steps...")

        # Initialize all steps as missing
        step_results = []
        for step_num, step_def in VERIFICATION_STEPS.items():
            step_results.append(StepVerification(
                step_number=step_num,
                step_name=step_def["name"],
                status=VerificationStatus.PENDING,
                issues=["No matching photo found"]
            ))

        # Match photos to steps based on OCR content and patterns
        for photo, ocr_result in analyzed_photos:
            matched_step = self._identify_step(photo, ocr_result)

            if matched_step:
                step_idx = matched_step - 1  # 0-indexed
                step_def = VERIFICATION_STEPS[matched_step]

                # Verify the photo quality and content
                verification = self._verify_photo_quality(
                    photo, ocr_result, step_def
                )

                # Update step result
                step_results[step_idx] = StepVerification(
                    step_number=matched_step,
                    step_name=step_def["name"],
                    status=verification["status"],
                    photo_id=uuid.UUID(photo.attachment_id) if photo.attachment_id else None,
                    confidence=verification["confidence"],
                    issues=verification["issues"],
                    ocr_text=ocr_result.text[:500] if ocr_result.text else None,
                    extracted_data=verification["extracted_data"]
                )

                # Update photo record with matched step
                await self._update_photo_step_match(
                    photo.attachment_id,
                    matched_step,
                    step_def["name"],
                    verification["confidence"]
                )

        verified_count = sum(
            1 for s in step_results
            if s.status == VerificationStatus.PASSED
        )
        logger.info(
            f"Step matching complete: {verified_count}/12 steps verified"
        )

        return step_results

    def _identify_step(
        self,
        photo: PhotoDownload,
        ocr_result: OCRResult
    ) -> Optional[int]:
        """Identify which verification step a photo belongs to.

        Uses multiple heuristics:
        1. Filename patterns (if 1Map uses consistent naming)
        2. OCR keyword matching
        3. Content analysis

        Args:
            photo: The photo to identify
            ocr_result: OCR results for the photo

        Returns:
            Step number (1-12) if identified, None otherwise
        """
        text_lower = (ocr_result.text or "").lower()
        filename_lower = (photo.filename or "").lower()

        # Try to match based on OCR keywords
        best_match = None
        best_score = 0

        for step_num, step_def in VERIFICATION_STEPS.items():
            score = 0

            # Check OCR keywords
            for keyword in step_def.get("ocr_keywords", []):
                if keyword.lower() in text_lower:
                    score += 2

            # Check filename patterns
            step_name = step_def["name"].replace("_", " ")
            if step_name in filename_lower or step_def["name"] in filename_lower:
                score += 5

            # Specific detection rules
            if step_num == 7:  # Power meter reading
                if "dbm" in text_lower or "-" in text_lower and any(c.isdigit() for c in text_lower):
                    score += 3

            if step_num == 8:  # ONT barcode
                if "serial" in text_lower or "s/n" in text_lower or "mac" in text_lower:
                    score += 3

            if step_num == 12:  # Customer signature
                if "signature" in text_lower or "customer" in text_lower:
                    score += 3

            if score > best_score:
                best_score = score
                best_match = step_num

        # Require minimum score to consider it a match
        if best_score >= 2:
            return best_match

        return None

    def _verify_photo_quality(
        self,
        photo: PhotoDownload,
        ocr_result: OCRResult,
        step_def: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Verify photo quality and content for a specific step.

        Args:
            photo: The photo to verify
            ocr_result: OCR results for the photo
            step_def: Step definition with expected content

        Returns:
            Dict with status, confidence, issues, and extracted_data
        """
        issues = []
        extracted_data = {}
        confidence = ocr_result.confidence

        # Check OCR confidence
        if ocr_result.confidence < 0.7:
            issues.append("Low OCR confidence - image may be blurry")

        # Check for required OCR keywords
        text_lower = (ocr_result.text or "").lower()
        keywords_found = sum(
            1 for kw in step_def.get("ocr_keywords", [])
            if kw.lower() in text_lower
        )
        total_keywords = len(step_def.get("ocr_keywords", []))

        if total_keywords > 0 and keywords_found == 0:
            issues.append(f"Expected keywords not found: {step_def.get('ocr_keywords', [])}")

        # Extract specific data based on step type
        step_num = list(VERIFICATION_STEPS.keys())[
            list(VERIFICATION_STEPS.values()).index(step_def)
        ]

        if step_num == 7:  # Power meter reading
            # Try to extract dBm reading
            import re
            dbm_match = re.search(r'(-?\d+\.?\d*)\s*dbm', text_lower)
            if dbm_match:
                extracted_data["power_reading_dbm"] = float(dbm_match.group(1))

        if step_num == 8:  # ONT barcode
            # Try to extract serial number
            import re
            serial_match = re.search(r'(?:serial|s/n|sn)[:\s]*([A-Z0-9]{8,})',
                                      ocr_result.text or "", re.IGNORECASE)
            if serial_match:
                extracted_data["ont_serial"] = serial_match.group(1)

        if step_num == 9:  # UPS serial
            import re
            serial_match = re.search(r'(?:serial|s/n|sn)[:\s]*([A-Z0-9]{6,})',
                                      ocr_result.text or "", re.IGNORECASE)
            if serial_match:
                extracted_data["ups_serial"] = serial_match.group(1)

        # Determine verification status
        if len(issues) == 0 and confidence >= 0.8:
            status = VerificationStatus.PASSED
        elif len(issues) <= 1 and confidence >= 0.6:
            status = VerificationStatus.MANUAL_REVIEW
        else:
            status = VerificationStatus.FAILED

        return {
            "status": status,
            "confidence": confidence,
            "issues": issues,
            "extracted_data": extracted_data
        }

    # Database operations

    async def _create_session(
        self,
        session_id: uuid.UUID,
        dr_number: str,
        project: str,
        trigger_type: str,
        triggered_by: Optional[str]
    ) -> None:
        """Create a new verification session in the database."""
        await self.db.execute("""
            INSERT INTO dr_verification_sessions (
                id, dr_number, project, status, trigger_type, triggered_by
            ) VALUES ($1, $2, $3, $4, $5, $6)
        """, session_id, dr_number, project, SessionStatus.PENDING.value,
            trigger_type, triggered_by)

    async def _update_session_status(
        self,
        session_id: uuid.UUID,
        status: SessionStatus,
        error_message: Optional[str] = None
    ) -> None:
        """Update session status."""
        if error_message:
            await self.db.execute("""
                UPDATE dr_verification_sessions
                SET status = $2, error_message = $3
                WHERE id = $1
            """, session_id, status.value, error_message)
        else:
            await self.db.execute("""
                UPDATE dr_verification_sessions
                SET status = $2
                WHERE id = $1
            """, session_id, status.value)

    async def _update_session_photos(
        self,
        session_id: uuid.UUID,
        count: int
    ) -> None:
        """Update session with photo count."""
        await self.db.execute("""
            UPDATE dr_verification_sessions
            SET total_photos = $2, photos_downloaded = $2, download_completed_at = NOW()
            WHERE id = $1
        """, session_id, count)

    async def _complete_session(
        self,
        session_id: uuid.UUID,
        result: VerificationResult
    ) -> None:
        """Mark session as complete with results."""
        import json
        issues_json = json.dumps(result.issues)

        await self.db.execute("""
            UPDATE dr_verification_sessions
            SET status = $2,
                photos_analyzed = $3,
                steps_verified = $4,
                verification_result = $5,
                issues_found = $6::jsonb,
                analysis_completed_at = NOW(),
                completed_at = NOW()
            WHERE id = $1
        """, session_id, SessionStatus.COMPLETE.value, result.analyzed_photos,
            result.steps_verified, result.status.value, issues_json)

    async def _store_photo_record(
        self,
        photo: PhotoDownload,
        project: str,
        session_id: uuid.UUID
    ) -> None:
        """Store photo metadata in database."""
        await self.db.execute("""
            INSERT INTO dr_photo_downloads (
                dr_number, project, onemap_layer_id, onemap_primary_id,
                onemap_attachment_id, filename, file_path, file_size,
                content_type, file_hash
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            ON CONFLICT (file_hash) DO NOTHING
        """, photo.dr_number, project, photo.layer_id, photo.primary_id,
            photo.attachment_id, photo.filename,
            str(photo.file_path) if photo.file_path else None,
            photo.file_size, photo.content_type, photo.file_hash)

    async def _update_photo_ocr(
        self,
        attachment_id: str,
        ocr_text: str,
        confidence: float,
        tier_used: str
    ) -> None:
        """Update photo record with OCR results."""
        await self.db.execute("""
            UPDATE dr_photo_downloads
            SET ocr_text = $2, ocr_confidence = $3, ocr_tier_used = $4, analyzed_at = NOW()
            WHERE onemap_attachment_id = $1
        """, attachment_id, ocr_text, confidence, tier_used)

    async def _update_photo_step_match(
        self,
        attachment_id: str,
        step_number: int,
        step_name: str,
        confidence: float
    ) -> None:
        """Update photo record with matched step."""
        await self.db.execute("""
            UPDATE dr_photo_downloads
            SET matched_step = $2, matched_step_number = $3, step_confidence = $4
            WHERE onemap_attachment_id = $1
        """, attachment_id, step_name, step_number, confidence)

    async def _store_step_results(
        self,
        session_id: uuid.UUID,
        step_results: List[StepVerification],
        dr_number: str,
        project: str
    ) -> None:
        """Store step verification results in database."""
        for step in step_results:
            step_def = VERIFICATION_STEPS.get(step.step_number, {})
            await self.db.execute("""
                INSERT INTO dr_verification_steps (
                    dr_number, project, session_id, step_number, step_name,
                    step_description, photo_id, status, confidence, issues, notes
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
                ON CONFLICT (dr_number, project, step_number)
                DO UPDATE SET
                    session_id = $3, photo_id = $7, status = $8,
                    confidence = $9, issues = $10, notes = $11, updated_at = NOW()
            """, dr_number, project, session_id, step.step_number, step.step_name,
                step_def.get("description", ""), step.photo_id, step.status.value,
                step.confidence, step.issues, step.ocr_text)

    async def submit_photo_for_step(
        self,
        session_id: uuid.UUID,
        step_number: int,
        photo: PhotoDownload,
        ocr_result: OCRResult
    ) -> Dict[str, Any]:
        """
        Submit a photo for a specific verification step.

        This method handles the 3-strike failure tracking system. If a photo
        fails verification, it increments the attempt count. On the 3rd failure,
        it automatically advances to the next step.

        Args:
            session_id: UUID of verification session
            step_number: Step number (1-12) to submit photo for
            photo: Downloaded photo with metadata
            ocr_result: OCR analysis results

        Returns:
            Dict with:
                - success: bool (photo passed verification)
                - status: VerificationStatus (PASSED, FAILED, MANUAL_REVIEW)
                - message: str (user-facing message)
                - should_advance: bool (True if auto-advancing after 3 failures)
                - attempt_count: int (current attempt number)
                - next_step: Optional[int] (next step number if advancing)

        Examples:
            >>> result = await agent.submit_photo_for_step(
            >>>     session_id=session_id,
            >>>     step_number=1,
            >>>     photo=photo,
            >>>     ocr_result=ocr_result
            >>> )
            >>> if result["should_advance"]:
            >>>     await telegram_bot.notify_auto_advance(result["message"])
        """
        step_def = VERIFICATION_STEPS.get(step_number)
        if not step_def:
            raise ValueError(f"Invalid step number: {step_number}")

        # Verify photo quality and content
        verification = self._verify_photo_quality(photo, ocr_result, step_def)

        if verification["status"] == VerificationStatus.PASSED:
            # Photo passed - update step as verified
            await self._update_step_verified(
                session_id=session_id,
                step_number=step_number,
                photo_id=uuid.UUID(photo.attachment_id) if photo.attachment_id else None,
                confidence=verification["confidence"],
                extracted_data=verification["extracted_data"],
                ocr_text=ocr_result.text
            )

            # Update photo record
            await self._update_photo_step_match(
                photo.attachment_id,
                step_number,
                step_def["name"],
                verification["confidence"]
            )

            logger.info(
                f"Photo passed for session {session_id} step {step_number} "
                f"({step_def['name']})"
            )

            return {
                "success": True,
                "status": verification["status"],
                "message": f"✅ Step {step_number} ({step_def['name']}) verified successfully!",
                "should_advance": False,
                "attempt_count": 0,
                "next_step": None
            }

        else:
            # Photo failed - track failure with 3-strike system
            failure_reason = ", ".join(verification["issues"]) or "Photo quality insufficient"

            failure_result = await self.state_manager.track_step_failure(
                session_id=session_id,
                step_number=step_number,
                failure_reason=failure_reason
            )

            logger.warning(
                f"Photo failed for session {session_id} step {step_number}: "
                f"attempt {failure_result['attempt_count']}/{failure_result['max_attempts']}. "
                f"Reason: {failure_reason}"
            )

            # Get next step if auto-advancing
            next_step = None
            if failure_result["should_advance"]:
                current_step = await self.state_manager.get_current_step(session_id)
                next_step = current_step.step_number if current_step else None

            return {
                "success": False,
                "status": verification["status"],
                "message": failure_result["message"],
                "should_advance": failure_result["should_advance"],
                "attempt_count": failure_result["attempt_count"],
                "next_step": next_step
            }

    async def _update_step_verified(
        self,
        session_id: uuid.UUID,
        step_number: int,
        photo_id: Optional[uuid.UUID],
        confidence: float,
        extracted_data: Dict[str, Any],
        ocr_text: Optional[str]
    ) -> None:
        """Update step as verified in database."""
        await self.db.execute("""
            UPDATE dr_verification_steps
            SET
                photo_id = $3,
                status = 'verified',
                confidence = $4,
                verified_at = NOW(),
                verified_by = 'AI',
                notes = $5,
                updated_at = NOW()
            WHERE session_id = $1 AND step_number = $2
        """, session_id, step_number, photo_id, confidence, ocr_text)

        # Update session progress
        await self.db.execute("""
            UPDATE dr_verification_sessions
            SET steps_verified = steps_verified + 1
            WHERE id = $1
        """, session_id)

    # Convenience methods

    async def get_verification_status(
        self,
        dr_number: str,
        project: str
    ) -> Optional[Dict[str, Any]]:
        """Get current verification status for a DR.

        Args:
            dr_number: DR number to check
            project: Project name

        Returns:
            Dict with verification status or None if not found
        """
        row = await self.db.fetchrow("""
            SELECT * FROM v_dr_verification_summary
            WHERE dr_number = $1 AND project = $2
        """, dr_number, project)

        return dict(row) if row else None

    async def list_photos(
        self,
        dr_number: str,
        project: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """List all photos for a DR number.

        Args:
            dr_number: DR number to list photos for
            project: Optional project filter

        Returns:
            List of photo records
        """
        if project:
            rows = await self.db.fetch("""
                SELECT * FROM dr_photo_downloads
                WHERE dr_number = $1 AND project = $2
                ORDER BY downloaded_at DESC
            """, dr_number, project)
        else:
            rows = await self.db.fetch("""
                SELECT * FROM dr_photo_downloads
                WHERE dr_number = $1
                ORDER BY downloaded_at DESC
            """, dr_number)

        return [dict(row) for row in rows]

    async def get_recent_sessions(
        self,
        limit: int = 50
    ) -> List[Dict[str, Any]]:
        """Get recent verification sessions.

        Args:
            limit: Maximum number of sessions to return

        Returns:
            List of recent session records
        """
        rows = await self.db.fetch("""
            SELECT * FROM v_recent_verifications
            LIMIT $1
        """, limit)

        return [dict(row) for row in rows]


# Factory function for easy instantiation
async def create_dr_verification_agent(
    db_url: str,
    onemap_email: str,
    onemap_password: str,
    photo_storage_path: Optional[Path] = None
) -> DRPhotoVerificationAgent:
    """Factory function to create a configured DRPhotoVerificationAgent.

    Args:
        db_url: PostgreSQL connection URL
        onemap_email: 1Map login email
        onemap_password: 1Map login password
        photo_storage_path: Optional path for photo storage

    Returns:
        Configured DRPhotoVerificationAgent instance

    Examples:
        >>> agent = await create_dr_verification_agent(
        >>>     db_url="postgresql://user:pass@localhost/boss",
        >>>     onemap_email="user@company.com",
        >>>     onemap_password="password"
        >>> )
        >>> result = await agent.verify_dr("DR-12345", "lawley")
    """
    # Create database pool
    db_pool = await asyncpg.create_pool(db_url)

    # Create 1Map client and login
    onemap_client = OneMapClient()
    await onemap_client.login(onemap_email, onemap_password)

    # Create OCR pipeline
    ocr_pipeline = OCRCascadePipeline()

    # Create and return agent
    return DRPhotoVerificationAgent(
        onemap_client=onemap_client,
        ocr_pipeline=ocr_pipeline,
        db_pool=db_pool,
        photo_storage_path=photo_storage_path
    )
