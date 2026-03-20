"""
=============================================================================
 OpenFMR HWR Sync Worker — FastAPI Application
=============================================================================
 This is the main entry-point for the Health Worker Registry sync worker.

 The service exposes a single webhook endpoint:

     POST /sync/worker

 It is called by the External Master Worker Registry whenever a
 Practitioner or PractitionerRole resource is created or updated
 upstream.  The worker:

   1. Validates the incoming payload (must be Practitioner or
      PractitionerRole with at least one identifier).
   2. Extracts the primary professional identifier from the
      ``identifier`` array.
   3. Queries the local HAPI FHIR server to check if a resource with
      that identifier already exists.
   4. If NO match → creates the resource on the local server.
   5. If YES → compares the incoming vs. local state.  If they differ,
      the conflict is quarantined in the staging database for manual
      review by a Data Steward (to avoid overwriting locally-modified
      information such as phone numbers or role statuses).
=============================================================================
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from .fhir_client import (
    close_client,
    create_resource,
    search_resource_by_identifier,
)
from .models import FHIRSyncPayload, WorkerConflictRecord
from .staging_db import close_pool, ensure_table, init_pool, insert_conflict

# ---------------------------------------------------------------------------
# Logging configuration
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(name)-20s | %(levelname)-7s | %(message)s",
)
logger = logging.getLogger("hwr.main")

# ---------------------------------------------------------------------------
# Allowed FHIR resource types for this module
# ---------------------------------------------------------------------------
_ALLOWED_RESOURCE_TYPES = {"Practitioner", "PractitionerRole"}

# ---------------------------------------------------------------------------
# Preferred identifier system for matching health workers.
# The Nepal Medical Council licence number is used as the canonical
# example; adjust as needed for your jurisdiction.
# ---------------------------------------------------------------------------
_PREFERRED_IDENTIFIER_SYSTEM = "http://nmc.org.np/fhir/sid/license-number"


# =============================================================================
# Application Lifespan — startup / shutdown hooks
# =============================================================================
@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Manage long-lived resources:
      • On startup:  open the staging DB pool and ensure the table exists.
      • On shutdown: close the DB pool and the FHIR HTTP client.
    """
    # --- Startup -----------------------------------------------------------
    logger.info("HWR Sync Worker starting up …")
    await init_pool()
    await ensure_table()
    logger.info("HWR Sync Worker ready.")

    yield  # ← application runs here

    # --- Shutdown ----------------------------------------------------------
    logger.info("HWR Sync Worker shutting down …")
    await close_pool()
    await close_client()
    logger.info("HWR Sync Worker stopped.")


# =============================================================================
# FastAPI Application
# =============================================================================
app = FastAPI(
    title="OpenFMR HWR Sync Worker",
    description=(
        "Receives push webhooks from the External Master Worker Registry "
        "and reconciles Practitioner / PractitionerRole resources with the "
        "local HAPI FHIR server."
    ),
    version="1.0.0",
    lifespan=lifespan,
)


# =============================================================================
# Health Check Endpoint
# =============================================================================
@app.get("/health", tags=["ops"])
async def health_check():
    """Simple liveness probe used by the Docker HEALTHCHECK."""
    return {"status": "healthy", "module": "hwr-sync-worker"}


# =============================================================================
# Identifier Extraction Helper
# =============================================================================
def extract_primary_identifier(
    identifiers: list[dict[str, Any]],
) -> tuple[str, str]:
    """
    Walk through the FHIR ``identifier`` array and return the primary
    professional identifier as a ``(system, value)`` tuple.

    Resolution strategy (ordered):
      1. Look for an identifier whose ``system`` matches the preferred
         system (e.g., Nepal Medical Council licence number).
      2. Fall back to the **first** identifier that has both ``system``
         and ``value`` populated.

    Parameters
    ----------
    identifiers : list[dict]
        The ``identifier`` array from the incoming FHIR resource.

    Returns
    -------
    tuple[str, str]
        ``(system, value)`` of the selected identifier.

    Raises
    ------
    HTTPException (422)
        If no usable identifier can be found.
    """
    # --- Pass 1: preferred system ------------------------------------------
    for ident in identifiers:
        system = ident.get("system", "")
        value = ident.get("value", "")
        if system == _PREFERRED_IDENTIFIER_SYSTEM and value:
            return system, value

    # --- Pass 2: first usable identifier -----------------------------------
    for ident in identifiers:
        system = ident.get("system", "")
        value = ident.get("value", "")
        if system and value:
            logger.warning(
                "Preferred identifier system not found; falling back to %s|%s",
                system,
                value,
            )
            return system, value

    # --- No usable identifier found ----------------------------------------
    raise HTTPException(
        status_code=422,
        detail=(
            "No usable identifier found in the incoming resource. "
            "Each resource must carry at least one identifier with both "
            "'system' and 'value' populated."
        ),
    )


# =============================================================================
# Resource Comparison Helper
# =============================================================================
def _resources_are_identical(
    local: dict[str, Any],
    incoming: dict[str, Any],
) -> bool:
    """
    Perform a shallow comparison of two FHIR resource payloads,
    ignoring server-managed metadata fields (``id``, ``meta``,
    ``text``).

    Returns ``True`` if the payloads are effectively identical and no
    conflict quarantine is needed.
    """
    IGNORED_KEYS = {"id", "meta", "text"}

    def _stripped(resource: dict) -> dict:
        return {k: v for k, v in resource.items() if k not in IGNORED_KEYS}

    return _stripped(local) == _stripped(incoming)


# =============================================================================
# Main Sync Endpoint
# =============================================================================
@app.post("/sync/worker", tags=["sync"])
async def sync_worker(request: Request):
    """
    Receive a push notification from the External Master Worker Registry.

    Expected body
    -------------
    A complete FHIR ``Practitioner`` or ``PractitionerRole`` JSON resource.

    Workflow
    --------
    1. Validate ``resourceType`` is Practitioner or PractitionerRole.
    2. Extract the primary professional identifier.
    3. Search the local FHIR server for a resource with that identifier.
    4. **No match** → create the resource locally (HTTP POST).
    5. **Match found** → compare incoming vs. local state.
       - If identical → skip (idempotent, no action needed).
       - If different → quarantine the conflict in the staging DB.

    Returns
    -------
    JSONResponse
        A summary of the action taken.
    """
    # --- 0. Parse & validate the raw request body --------------------------
    try:
        body: dict[str, Any] = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body.")

    # Validate via Pydantic (also stores extra FHIR fields)
    try:
        payload = FHIRSyncPayload(**body)
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Payload validation failed: {exc}",
        )

    resource_type = payload.resourceType
    logger.info("Received sync request for resourceType=%s", resource_type)

    # --- 1. Ensure the resource type is one we handle ---------------------
    if resource_type not in _ALLOWED_RESOURCE_TYPES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported resourceType '{resource_type}'. "
                f"This endpoint accepts: {', '.join(_ALLOWED_RESOURCE_TYPES)}."
            ),
        )

    # --- 2. Extract the primary professional identifier -------------------
    identifier_system, identifier_value = extract_primary_identifier(
        payload.identifier
    )
    logger.info(
        "Primary identifier: %s|%s",
        identifier_system,
        identifier_value,
    )

    # --- 3. Search local FHIR server for an existing resource -------------
    try:
        local_resource = await search_resource_by_identifier(
            resource_type=resource_type,
            identifier_system=identifier_system,
            identifier_value=identifier_value,
        )
    except Exception as exc:
        logger.error("FHIR search failed: %s", exc)
        raise HTTPException(
            status_code=502,
            detail=f"Failed to query local FHIR server: {exc}",
        )

    # --- 4. No existing resource → create it locally ----------------------
    if local_resource is None:
        try:
            created = await create_resource(resource_type, body)
            return JSONResponse(
                status_code=201,
                content={
                    "action": "created",
                    "resourceType": resource_type,
                    "id": created.get("id"),
                    "identifier": f"{identifier_system}|{identifier_value}",
                },
            )
        except Exception as exc:
            logger.error("FHIR create failed: %s", exc)
            raise HTTPException(
                status_code=502,
                detail=f"Failed to create resource on local FHIR server: {exc}",
            )

    # --- 5. Resource exists — compare states ------------------------------
    if _resources_are_identical(local_resource, body):
        # 5a. No differences detected — nothing to do.
        logger.info(
            "Incoming %s|%s is identical to local — skipping.",
            identifier_system,
            identifier_value,
        )
        return JSONResponse(
            status_code=200,
            content={
                "action": "skipped",
                "reason": "no_changes_detected",
                "resourceType": resource_type,
                "identifier": f"{identifier_system}|{identifier_value}",
            },
        )

    # 5b. Conflict detected — quarantine for manual review.
    logger.warning(
        "Conflict detected for %s %s|%s — quarantining.",
        resource_type,
        identifier_system,
        identifier_value,
    )

    conflict = WorkerConflictRecord(
        resource_type=resource_type,
        identifier_system=identifier_system,
        identifier_value=identifier_value,
        local_state_json=local_resource,
        incoming_state_json=body,
    )

    try:
        await insert_conflict(
            conflict_id=conflict.conflict_id,
            resource_type=conflict.resource_type,
            identifier_system=conflict.identifier_system,
            identifier_value=conflict.identifier_value,
            local_state=conflict.local_state_json,
            incoming_state=conflict.incoming_state_json,
        )
    except Exception as exc:
        logger.error("Staging DB insert failed: %s", exc)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to quarantine conflict: {exc}",
        )

    return JSONResponse(
        status_code=209,
        content={
            "action": "quarantined",
            "conflict_id": conflict.conflict_id,
            "resourceType": resource_type,
            "identifier": f"{identifier_system}|{identifier_value}",
            "message": (
                "The incoming resource differs from the locally-modified "
                "version. It has been quarantined for manual review by a "
                "Data Steward."
            ),
        },
    )
