"""Replay the same alias, depth and distinct-target decisions before every write."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING
from uuid import UUID, uuid5

from researchassistant.contracts.v3_actions import Action, Assignment, Proposal
from researchassistant.contracts.v3_capture import MappedSnapshot
from researchassistant.contracts.v3_pursuit import Lead, Pursuit, Status, Target
from researchassistant.contracts.v3_references import MappedReference
from researchassistant.contracts.v3_transition import ExpansionGrant
from researchassistant.evidence.v3_references import local_candidates

if TYPE_CHECKING:
    from researchassistant.storage.v3_checkpoint import Replay


class AliasConflict(ValueError):
    """A candidate identifies incompatible works or versions."""


class Visits:
    def __init__(self) -> None:
        self.aliases: dict[str, str] = {}
        self.depth: dict[str, int] = {}
        self.seeds: set[str] = set()
        self.debits: set[tuple[str, str, str]] = set()
        self.extended: set[str] = set()
        self.mapped: dict[tuple[UUID, bool], tuple[MappedReference, ...]] = {}

    def resolve(self, target: Target) -> str | None:
        found = {self.aliases[a] for a in target.aliases if a in self.aliases}
        if len(found) > 1:
            raise AliasConflict("ambiguous alias bridge")
        work = next(iter(found), None)
        if work:
            for alias in target.aliases:
                prefix = alias.split(":")[0] + ":"
                if prefix != "url:" and any(
                    v == work and k.startswith(prefix) and k != alias
                    for k, v in self.aliases.items()
                ):
                    raise AliasConflict("conflicting stable identifiers")
        return work

    def remember(self, target: Target, work: str, depth: int) -> None:
        known = self.resolve(target)
        if known and known != work:
            raise ValueError("work already visited")
        self.depth.setdefault(work, depth)
        for alias in target.aliases:
            self.aliases[alias] = work

    def capture_matches(
        self, snapshot: MappedSnapshot, assignments: Iterable[Assignment]
    ) -> list[Assignment]:
        """Resolve captured identifiers against assigned works only.

        A discovery-only alias can have a separate provisional work key. It
        cannot override an existing assignment or bridge two assigned works.
        """
        from researchassistant.evidence.v3_document import captured_target

        target = captured_target(snapshot)
        assigned = tuple(assignments)
        works = {
            self.aliases["source:" + str(a.source.source_id)]
            for a in assigned
            if self.aliases.get("source:" + str(a.source.source_id))
        }
        found = {self.aliases[a] for a in target.aliases if self.aliases.get(a) in works}
        if len(found) > 1:
            raise AliasConflict("captured identifiers match multiple assigned works")
        if not found:
            return []
        work = next(iter(found))
        for alias in target.aliases:
            prefix = alias.split(":")[0] + ":"
            if prefix != "url:" and any(
                value == work and key.startswith(prefix) and key != alias
                for key, value in self.aliases.items()
            ):
                raise AliasConflict("conflicting captured stable identifiers")
        matches = [
            a for a in assigned if self.aliases.get("source:" + str(a.source.source_id)) == work
        ]
        for assignment in matches:
            prior = assignment.snapshot
            if not isinstance(prior, MappedSnapshot) or prior.source_url == snapshot.source_url:
                continue
            old, new = prior.mapping.document, snapshot.mapping.document
            if not old or not new or old.version == "unknown" or old.version != new.version:
                raise AliasConflict("captured work versions cannot be established as identical")
        return matches

    def decide(
        self, r: Replay, lead: Lead, grant: UUID | None = None, *, policy: str = "v3-pursuit-2"
    ) -> Pursuit:
        source = lead.parent
        assignment = r.assigned.get(source.source_id)
        if not assignment or assignment.source != source or lead.relation == "search":
            raise ValueError("unowned parent")
        if lead.sentence_id and not any(
            p.sentence_id == lead.sentence_id and p.text.startswith(lead.context)
            for p in assignment.selected
        ):
            raise ValueError("unmapped reference context")
        if not lead.lookup_id and isinstance(assignment.snapshot, MappedSnapshot):
            extraction = r.extracted.get(source.source_id)
            cache_key = (source.source_id, extraction is not None)
            if cache_key not in self.mapped:
                self.mapped[cache_key] = local_candidates(
                    assignment, extraction, r.identity.raw_claim, ()
                )
            matched = False
            for item in self.mapped[cache_key]:
                if (item.sentence_id, item.pointer[:4096], item.context[:4096], item.uncertain) != (
                    lead.sentence_id,
                    lead.pointer,
                    lead.context,
                    lead.uncertain,
                ):
                    continue
                try:
                    candidate = item.reference.target()
                except ValueError:
                    continue
                if candidate != lead.target or lead.relation not in {"original", "cited"}:
                    continue
                if (
                    lead.relation == "original"
                    and not item.attributed
                    and not (
                        extraction
                        and any(
                            ptr.sentence_id == lead.sentence_id
                            and ptr.literal.casefold()
                            in {
                                v.casefold()
                                for v in (lead.pointer, lead.target.doi, lead.target.url)
                                if v
                            }
                            for c in extraction.candidates
                            for ptr in c.pointers
                        )
                    )
                ):
                    continue
                matched = True
                break
            if not matched:
                raise ValueError("unverified local pointer")
        origin = assignment.origin_ids[0]
        parent = self.aliases.get("source:" + str(source.source_id), source.work_id)
        depth = min(3, self.depth[parent] + 1)
        trace = lead.relation == "original"
        kind = "trace" if trace else "citation"
        permissions = r.identity.settings.expansion_permissions
        enabled = (
            permissions.original_source_tracing_enabled if trace else permissions.citation_enabled
        )
        status: Status = "accepted"
        target = lead.target
        reason = None
        try:
            known = self.resolve(target)
        except AliasConflict:
            known = None
            status = "unresolved"
            if policy == "v3-pursuit-2":
                reason = "alias_conflict"
        work = known or (target.aliases[0] if target.aliases else lead.key)
        key = (parent, kind, work)
        used = sum(p == parent and k == kind for p, k, _ in self.debits)
        debit = False
        action = None
        if not enabled:
            status = "disabled"
        elif lead.uncertain or status == "unresolved":
            status = "unresolved"
        elif key in self.debits or known and self.depth[known] < depth:
            status = "duplicate"
        elif not target.location:
            status = "missing_identity"
        elif depth > 2 or parent in self.extended or depth == 2 and not grant:
            status = "depth"
        elif not grant and (
            used >= (2 if trace else 3)
            or not trace
            and parent not in self.seeds
            and len(self.seeds) >= 6
        ):
            status = "quota"
        else:
            debit = True
            if known:
                status = "duplicate"
            else:
                action = Action(
                    run=r.ref,
                    action_id=uuid5(r.ref.run_id, lead.key),
                    kind=kind,
                    round_number=assignment.round_number,
                    direction=assignment.direction,
                    parent_id=origin,
                    input_sha256=lead.key,
                    proposal=Proposal(gap_ids=(), rationale="Explicit linked work"),
                    authorized_by="director" if grant else "rules",
                    reason="linked_work",
                )
        if grant:
            auth = r.events.get("ExpansionGrant")
            if (
                not action
                or not isinstance(auth, ExpansionGrant)
                or (auth.review_id, auth.parent_id, auth.kind, auth.target_sha256, auth.depth)
                != (grant, origin, kind, lead.key, depth)
            ):
                raise ValueError("invalid or reused Director grant")
        return Pursuit(
            **lead.model_dump(),
            policy=policy,
            reason=reason,
            status=status,
            work_id=work,
            depth=depth,
            action=action,
            debit=debit,
            grant=grant,
        )

    def apply(self, r: Replay, p: Pursuit) -> None:
        if self.decide(r, p.lead, p.grant, policy=p.policy) != p:
            raise ValueError("changed pursuit decision")
        if p.status in {"accepted", "duplicate"}:
            self.remember(p.target, p.work_id, p.depth)
        if p.debit:
            parent = self.aliases["source:" + str(p.parent.source_id)]
            kind = "trace" if p.relation == "original" else "citation"
            self.debits.add((parent, kind, p.work_id))
            if p.grant:
                self.extended.add(p.work_id)
            elif kind == "citation":
                self.seeds.add(parent)
