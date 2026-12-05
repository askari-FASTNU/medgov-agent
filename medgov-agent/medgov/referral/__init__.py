"""Exam use case: blockchain-governed data sharing between three referral agents.

Triage agent -> Specialist agent -> Scheduling agent, where every message goes through a governance
gateway that checks identity, authorisation and field-level access against an on-chain registry and
policy, delivers only permitted fields (encrypted to the recipient) and records an audit trail on chain.
"""
