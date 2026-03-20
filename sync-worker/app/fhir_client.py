"""
=============================================================================
 OpenFMR HWR Sync Worker — FHIR Client
=============================================================================
 Async helper functions for communicating with the local HAPI FHIR server
 (``hwr-fhir-server``) over HTTP using ``httpx``.

 Key capabilities:
   • Search for an existing Practitioner or PractitionerRole by a
     professional identifier (e.g., Medical Council licence number).
   • Create a new resource via POST.
   • Update an existing resource via PUT (conditional or by ID).
=============================================================================
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

import httpx

logger = logging.getLogger("hwr.fhir_client")

# ---------------------------------------------------------------------------
# Base URL — injected via the LOCAL_FHIR_URL environment variable.
# ---------------------------------------------------------------------------
_BASE_URL: str = os.getenv("LOCAL_FHIR_URL", "http://hwr-fhir-server:8080/fhir")

# ---------------------------------------------------------------------------
# Shared async HTTP client (re-used across requests for connection pooling).
# ---------------------------------------------------------------------------
_client: Optional[httpx.AsyncClient] = None


# =============================================================================
# Client Lifecycle
# =============================================================================
async def get_client() -> httpx.AsyncClient:
    """Return (and lazily create) the shared ``httpx.AsyncClient``."""
    global _client  # noqa: PLW0603
    if _client is None:
        _client = httpx.AsyncClient(
            base_url=_BASE_URL,
            timeout=30.0,
            headers={"Content-Type": "application/fhir+json"},
        )
        logger.info("FHIR HTTP client initialised — base URL: %s", _BASE_URL)
    return _client


async def close_client() -> None:
    """Gracefully close the shared HTTP client (called on app shutdown)."""
    global _client  # noqa: PLW0603
    if _client is not None:
        await _client.aclose()
        _client = None
        logger.info("FHIR HTTP client closed.")


# =============================================================================
# Search — Find a resource by professional identifier
# =============================================================================
async def search_resource_by_identifier(
    resource_type: str,
    identifier_system: str,
    identifier_value: str,
) -> Optional[dict[str, Any]]:
    """
    Search the local HAPI FHIR server for a resource matching a specific
    professional identifier.

    The search uses the FHIR ``identifier`` search parameter in the
    ``system|value`` token format, e.g.:

        GET /fhir/Practitioner?identifier=http://nmc.org.np/fhir/sid/license-number|12345

    Parameters
    ----------
    resource_type : str
        ``"Practitioner"`` or ``"PractitionerRole"``.
    identifier_system : str
        The ``system`` URI of the identifier to search by.
    identifier_value : str
        The ``value`` of the identifier to search by.

    Returns
    -------
    dict | None
        The first matching FHIR resource JSON, or ``None`` if no match
        was found.
    """
    client = await get_client()

    # Build the FHIR token search parameter: system|value
    search_token = f"{identifier_system}|{identifier_value}"

    logger.info(
        "Searching %s with identifier=%s",
        resource_type,
        search_token,
    )

    response = await client.get(
        f"/{resource_type}",
        params={"identifier": search_token},
    )
    response.raise_for_status()

    bundle = response.json()

    # A FHIR search returns a Bundle — check the total count.
    total = bundle.get("total", 0)
    entries = bundle.get("entry", [])

    if total == 0 or len(entries) == 0:
        logger.info("No existing %s found for %s", resource_type, search_token)
        return None

    # Return the first matching resource.
    resource = entries[0].get("resource", {})
    logger.info(
        "Found existing %s/%s for %s",
        resource_type,
        resource.get("id", "?"),
        search_token,
    )
    return resource


# =============================================================================
# Create — POST a new resource
# =============================================================================
async def create_resource(
    resource_type: str,
    resource_body: dict[str, Any],
) -> dict[str, Any]:
    """
    Create a new FHIR resource on the local server via HTTP POST.

    Parameters
    ----------
    resource_type : str
        ``"Practitioner"`` or ``"PractitionerRole"``.
    resource_body : dict
        The complete FHIR resource JSON to create.

    Returns
    -------
    dict
        The created resource as returned by the server (includes
        the server-assigned ``id``).
    """
    client = await get_client()

    logger.info("Creating new %s on local FHIR server.", resource_type)

    response = await client.post(f"/{resource_type}", json=resource_body)
    response.raise_for_status()

    created = response.json()
    logger.info(
        "Created %s/%s successfully.",
        resource_type,
        created.get("id", "?"),
    )
    return created


# =============================================================================
# Update — PUT an existing resource by ID
# =============================================================================
async def update_resource(
    resource_type: str,
    resource_id: str,
    resource_body: dict[str, Any],
) -> dict[str, Any]:
    """
    Update an existing FHIR resource on the local server via HTTP PUT.

    The resource ``id`` in the body is set to match the target URL to
    satisfy HAPI FHIR's consistency check.

    Parameters
    ----------
    resource_type : str
        ``"Practitioner"`` or ``"PractitionerRole"``.
    resource_id : str
        The logical ID of the resource to update.
    resource_body : dict
        The complete replacement FHIR resource JSON.

    Returns
    -------
    dict
        The updated resource as returned by the server.
    """
    client = await get_client()

    # Ensure the body's id matches the URL target.
    resource_body["id"] = resource_id

    logger.info(
        "Updating %s/%s on local FHIR server.",
        resource_type,
        resource_id,
    )

    response = await client.put(
        f"/{resource_type}/{resource_id}",
        json=resource_body,
    )
    response.raise_for_status()

    updated = response.json()
    logger.info(
        "Updated %s/%s successfully.",
        resource_type,
        resource_id,
    )
    return updated
