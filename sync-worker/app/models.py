"""
=============================================================================
 OpenFMR HWR Sync Worker — Pydantic Models
=============================================================================
 This module defines the data-transfer objects used by the sync worker:

   • FHIRSyncPayload  — Accepts an incoming FHIR Practitioner or
                         PractitionerRole resource pushed from the external
                         Master Worker Registry.

   • WorkerConflictRecord — Schema for a row in the staging database's
                            `worker_conflicts` table, representing a data
                            conflict that requires manual review.
=============================================================================
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


# =============================================================================
# 1. Incoming FHIR Resource Payload
# =============================================================================
class FHIRSyncPayload(BaseModel):
    """
    Generic payload model for an incoming FHIR Practitioner or
    PractitionerRole resource.

    The sync endpoint accepts the raw FHIR JSON body — we model only
    the fields that are required for routing and conflict detection.
    The full resource body is forwarded as-is to the local HAPI FHIR
    server or stored verbatim in the staging database.

    Fields
    ------
    resourceType : str
        Must be either ``"Practitioner"`` or ``"PractitionerRole"``.
    id : str | None
        The logical FHIR resource ID (may be absent on first sync).
    identifier : list[dict]
        The array of FHIR Identifier objects. At least one entry is
        expected to carry the primary professional licence number
        (e.g., ``system = "http://nmc.org.np/fhir/sid/license-number"``).
    """

    resourceType: str = Field(
        ...,
        description="FHIR resource type — must be 'Practitioner' or 'PractitionerRole'.",
    )
    id: Optional[str] = Field(
        default=None,
        description="Logical FHIR resource ID (may be absent for new resources).",
    )
    identifier: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Array of FHIR Identifier objects attached to the resource.",
    )

    # Allow pass-through of every other FHIR field (active, name, telecom, …)
    model_config = {"extra": "allow"}


# =============================================================================
# 2. Staging Database — Conflict Record
# =============================================================================
class WorkerConflictRecord(BaseModel):
    """
    Represents a single quarantined conflict in the ``worker_conflicts``
    staging table.

    When the sync worker detects that an incoming resource from the
    Master Registry differs from the locally-modified version, it
    writes a record here so a Data Steward can compare both versions
    and decide which to keep.

    Fields
    ------
    conflict_id : str
        Unique UUID for this conflict record (auto-generated).
    resource_type : str
        Either ``"Practitioner"`` or ``"PractitionerRole"``.
    identifier_system : str
        The ``system`` URI of the primary professional identifier.
    identifier_value : str
        The ``value`` of the primary professional identifier.
    status : str
        Current review status — one of ``"pending"``, ``"resolved"``,
        ``"rejected"``.
    local_state_json : dict
        Snapshot of the resource as it currently exists on the local
        HAPI FHIR server.
    incoming_state_json : dict
        Snapshot of the resource as received from the external Master
        Worker Registry.
    created_at : datetime
        Timestamp when the conflict was first detected.
    """

    conflict_id: str = Field(
        default_factory=lambda: str(uuid.uuid4()),
        description="Unique UUID for the conflict record.",
    )
    resource_type: str = Field(
        ...,
        description="FHIR resource type (Practitioner or PractitionerRole).",
    )
    identifier_system: str = Field(
        ...,
        description="The 'system' URI of the primary professional identifier.",
    )
    identifier_value: str = Field(
        ...,
        description="The 'value' of the primary professional identifier.",
    )
    status: str = Field(
        default="pending",
        description="Review status: pending | resolved | rejected.",
    )
    local_state_json: dict[str, Any] = Field(
        ...,
        description="Local resource state snapshot (JSON).",
    )
    incoming_state_json: dict[str, Any] = Field(
        ...,
        description="Incoming resource state snapshot (JSON).",
    )
    created_at: datetime = Field(
        default_factory=datetime.utcnow,
        description="Timestamp when the conflict was first detected.",
    )
