"""THOR local asset review. No publication authority."""
import hashlib,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"launchlayer-operations"))
from render_narrated import probe
WEIGHTS={"hook":20,"visual":20,"education":15,"retention":15,"accuracy":10,"narration":10,"brand":5,"cta":5}
HARD=("watched_exact_video","technical_demo_reproduced","captions_readable","natural_voice_verified","rights_and_privacy_clear","no_fake_claims","owner_exact_asset_approved")
def assess(video,manifest,review):
    actual=hashlib.sha256(Path(video).read_bytes()).hexdigest()
    if manifest.get("video_sha256")!=actual or review.get("video_sha256")!=actual:raise ValueError("asset mismatch")
    facts=probe(video)
    if facts!=manifest.get("format") or not 20<=facts["duration_seconds"]<=60 or facts["mean_audio_db"]< -35:raise ValueError("decoded media mismatch")
    if manifest.get("voice_mode")!="OWNER_SUPPLIED_UNVERIFIED":return {"state":"HOLD_SYNTHETIC_PREVIEW","publication_authorized":False}
    if any(review.get(k) is not True for k in HARD):return {"state":"HOLD_HARD_GATE","publication_authorized":False}
    scores=review.get("scores")
    if not isinstance(scores,dict) or set(scores)!=set(WEIGHTS) or any(type(scores[k]) is not int or not 0<=scores[k]<=w for k,w in WEIGHTS.items()):raise ValueError("review scores")
    if not isinstance(review.get("reviewer"),str) or not review["reviewer"].strip() or not isinstance(review.get("notes"),str) or len(review["notes"].strip())<30:raise ValueError("review evidence")
    total=sum(scores.values())
    return {"state":"READY_FOR_INDEPENDENT_RELEASE_REVIEW" if total>=85 else "HOLD_SCORE","score":total,"publication_authorized":False,"scope":"Reviewer assertions not independently authenticated; no auto-publish"}
