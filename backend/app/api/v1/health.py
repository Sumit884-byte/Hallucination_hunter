"""
Health check and OCR/Upload routes.
"""
from fastapi import APIRouter, File, UploadFile, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import text
import structlog

from app.core.caller_keys import llm_key, search_key
from app.core.config import settings
from app.schemas.schemas import HealthResponse

router = APIRouter()
logger = structlog.get_logger()


@router.get("/health", response_model=HealthResponse)
async def health():
    """Service health check — verifies all dependencies."""
    db_status = "unknown"
    redis_status = "unknown"
    llm_status = "unknown"
    search_status = "unknown"

    # DB check
    try:
        from app.core.database import engine
        if engine is None:
            raise LookupError
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        db_status = "ok"
    except LookupError:
        db_status = "disabled"
    except Exception as e:
        db_status = f"error: {type(e).__name__}"

    # Redis check
    try:
        if settings.REDIS_URL:
            import redis.asyncio as aioredis
            async with aioredis.from_url(settings.REDIS_URL, socket_connect_timeout=2) as r:
                await r.ping()
            redis_status = "ok"
        else:
            redis_status = "in_memory"
    except Exception as e:
        redis_status = f"error: {type(e).__name__}"

    # Is a server-side key present? (Callers can also bring their own.)
    llm_status = "configured" if llm_key() else "not_configured"
    search_status = "configured" if search_key() else "wikipedia"

    return HealthResponse(
        status="ok",
        version="2.0.0",
        database=db_status,
        redis=redis_status,
        llm=llm_status,
        search=search_status,
    )


@router.post("/ocr")
async def ocr_image(file: UploadFile = File(...)):
    """Extract text from an uploaded image via OCR."""
    max_bytes = settings.MAX_FILE_SIZE_MB * 1024 * 1024
    content = await file.read()

    if len(content) > max_bytes:
        raise HTTPException(413, f"File too large. Max {settings.MAX_FILE_SIZE_MB}MB.")

    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(415, "Only image files are supported for OCR.")

    try:
        from app.services.ocr_service import ocr_service
        processed = ocr_service.preprocess_image(content)
        text, confidence = ocr_service.extract_text(processed)

        if not text:
            return JSONResponse(
                status_code=422,
                content={"error": "No text could be extracted from the image.", "ocr_confidence": 0.0}
            )

        return {
            "text": text,
            "ocr_confidence": confidence,
            "character_count": len(text),
            "low_confidence": confidence < 0.6,
            "warning": "OCR confidence is low. Please review the extracted text." if confidence < 0.6 else None,
        }
    except RuntimeError as e:
        logger.warning("ocr_unavailable", error=str(e)[:200])
        raise HTTPException(503, "Reading text from images is not available on this server.")


@router.post("/upload")
async def upload_document(file: UploadFile = File(...)):
    """Extract text from PDF, TXT, or DOCX."""
    max_bytes = settings.MAX_FILE_SIZE_MB * 1024 * 1024
    content = await file.read()

    if len(content) > max_bytes:
        raise HTTPException(413, f"File too large. Max {settings.MAX_FILE_SIZE_MB}MB.")

    filename = file.filename or ""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    try:
        if ext == "txt":
            text = content.decode("utf-8", errors="replace")

        elif ext == "pdf":
            from pypdf import PdfReader
            import io
            reader = PdfReader(io.BytesIO(content))
            pages = []
            for i, page in enumerate(reader.pages):
                page_text = page.extract_text() or ""
                pages.append({"page": i + 1, "text": page_text})
            text = "\n\n".join(p["text"] for p in pages)

        elif ext == "docx":
            import docx
            import io
            doc = docx.Document(io.BytesIO(content))
            text = "\n".join(p.text for p in doc.paragraphs)

        else:
            raise HTTPException(415, f"Unsupported file type: .{ext}. Supported: PDF, TXT, DOCX")

        if not text.strip():
            raise HTTPException(422, "No text could be extracted from the document.")

        return {
            "text": text[:settings.MAX_INPUT_LENGTH],
            "character_count": len(text),
            "truncated": len(text) > settings.MAX_INPUT_LENGTH,
            "file_type": ext,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.warning("upload_unreadable", error=type(e).__name__)
        raise HTTPException(422, "That document could not be read.")
