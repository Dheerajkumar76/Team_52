"""Decision engine. Owner: Member 2.

STUB: returns a fixed NEEDS_INFO decision so the API and evaluation (Member 3) can be
built before the real engine exists. Keep the signature when replacing it.
"""

from app.config import MODEL_VERSION, POLICY_VERSION
from app.schemas import ClaimInput, Decision, DecisionLabel


def decide(claim: ClaimInput, conn=None) -> Decision:
    return Decision(
        claim_id=claim.claim_id,
        decision=DecisionLabel.NEEDS_INFO,
        rule_id="R1.1",
        reason="Stub decision: the decision engine is not implemented yet.",
        policy_version=POLICY_VERSION,
        model_version=f"stub-{MODEL_VERSION}",
    )
