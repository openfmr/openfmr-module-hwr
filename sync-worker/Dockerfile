# =============================================================================
# Dockerfile — HWR Sync Worker
# =============================================================================
# Lightweight Python image running the FastAPI sync worker that receives
# webhooks from the External Master Worker Registry and reconciles data
# with the local HAPI FHIR server.
# =============================================================================

FROM python:3.12-slim

# -- Metadata ----------------------------------------------------------------
LABEL maintainer="OpenFMR Team"
LABEL description="Health Worker Registry Sync Worker"

# -- Set working directory ----------------------------------------------------
WORKDIR /app

# -- Install dependencies first (layer caching) ------------------------------
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# -- Copy application code ----------------------------------------------------
COPY app/ ./app/

# -- Expose the FastAPI default port ------------------------------------------
EXPOSE 8000

# -- Health check (optional but recommended) ----------------------------------
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import httpx; httpx.get('http://localhost:8000/health')" || exit 1

# -- Run the application with Uvicorn -----------------------------------------
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
