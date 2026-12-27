"""R9 Pepper Potts: deterministic, side-effect-free marketing continuity policy.

Inputs must be reconciled by the caller against the existing ledger, provider
inventory and independently verified technical/final asset review. No publishing,
credential retrieval, rendering or paid API calls are performed here.
"""
from datetime import datetime, timedelta
from typing import Mapping

CHANNELS = ("LinkedIn", "Instagram", "YouTube")
MAX_BUFFER_DAYS = 7

def _review_binding_ok(val,fp):
    if isinstance(val,dict):
        return val.get("fingerprint")==fp and isinstance(val.get("signature"),str)
    return val==fp

def plan(now: datetime, channels: Mapping, assets: list[dict], *, budget_ok: bool,
         inventory_complete: bool, monthly_remaining: int | None) -> dict:
    """Return at most one candidate per channel; never authorize a side effect.

    A ready asset must have a distinct immutable fingerprint, rights clearance,
    technical acceptance and existing owner approval bound to that fingerprint.
    Video additionally requires exact-final-media THOR acceptance. Callers must
    atomically reserve a slot before publishing, recheck budget/capacity and
    handle unknown outcomes via reconciliation. A blocked channel cannot block
    other healthy channels.
    """
    if now.utcoffset() is None:
        raise ValueError("timezone required")
    result = {}
    for channel in CHANNELS:
        state = channels.get(channel, {})
        if not inventory_complete or state.get("inventory_complete") is not True:
            result[channel] = {"action": "RECONCILE", "reason": "inventory unknown"}
            continue
        if state.get("uncertain") is not False:
            result[channel] = {"action": "RECONCILE", "reason": "delivery uncertain"}
            continue
        if state.get("connected") is not True:
            result[channel] = {"action": "HOLD_CHANNEL", "reason": "connection unavailable"}
            continue
        if budget_ok is not True:
            result[channel] = {"action": "HOLD_CHANNEL", "reason": "budget unverified"}
            continue
        if type(monthly_remaining) is not int or monthly_remaining <= 0:
            result[channel] = {"action": "PREPARE_ONLY", "reason": "capacity unavailable"}
            continue
        scheduled = state.get("next_scheduled")
        if scheduled is not None:
            try:
                due = datetime.fromisoformat(scheduled)
                if due.utcoffset() is None or due < now:
                    raise ValueError()
            except (TypeError, ValueError):
                result[channel] = {"action": "RECONCILE", "reason": "invalid schedule"}
                continue
            if due <= now + timedelta(days=MAX_BUFFER_DAYS):
                result[channel] = {"action": "BUFFERED", "reason": "next slot covered"}
                continue
        candidates = []
        used = state.get("used_fingerprints")
        if not isinstance(used, (list, set, tuple)):
            result[channel] = {"action": "RECONCILE", "reason": "usage ledger unknown"}
            continue
        for asset in assets:
            fp = asset.get("fingerprint")
            if not isinstance(fp, str) or len(fp) != 64 or any(c not in "0123456789abcdef" for c in fp):
                continue
            if (asset.get("channel") != channel or fp in used or
                not _review_binding_ok(asset.get("technical_review"),fp) or not _review_binding_ok(asset.get("owner_approval"),fp) or
                asset.get("rights_clear") is not True):
                continue
            kind = asset.get("kind")
            if kind == "video":
                if not _review_binding_ok(asset.get("thor_final_review"),fp) or type(asset.get("thor_score")) is not int or not 95 <= asset["thor_score"] <= 100:
                    continue
                # R10.1: actual rendered opening evidence, not script scoring.
                opening = asset.get("thor_opening_review")
                dimensions = ("specificity", "curiosity", "visible_proof", "truthfulness", "audience_fit")
                if (not isinstance(opening, dict) or opening.get("fingerprint") != fp
                    or opening.get("reviewer") != "THOR" or opening.get("stage") != "FINAL_MEDIA"
                    or opening.get("critical_defects") is not False):
                    continue
                scores = opening.get("scores")
                if (not isinstance(scores, dict) or set(scores) != set(dimensions)
                    or any(type(scores[k]) is not int or not 0 <= scores[k] <= 4 for k in dimensions)
                    or sum(scores.values()) < 18):
                    continue
            elif kind != "text" or channel != "LinkedIn":
                continue
            candidates.append((0 if kind == "video" else 1, fp, kind))
        if not candidates:
            result[channel] = {"action": "BUILD_BUFFER", "reason": "no approved unused asset"}
            continue
        _, fp, kind = min(candidates)
        result[channel] = {"action": "PROPOSE_RESERVATION", "fingerprint": fp, "kind": kind}
    return result
