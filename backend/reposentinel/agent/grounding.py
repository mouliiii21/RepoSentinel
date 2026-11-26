"""Checks every finding against stored tool output. A code guardrail, with no model involved.

A valid observation id is not enough, because a model can cite a real observation for something it
does not contain. These checks run on each finding:

1. The cited observation exists and succeeded. Otherwise the finding is dropped.
2. If a file is named, that observation mentions exactly that file. Otherwise it is dropped.
3. If a line is named, that observation places something at that line of that file. Otherwise the
   line is removed and the rest of the finding is kept.
4. The excerpt occurs in the observation. Otherwise it is replaced by text that does.
5. Each finding is labelled with what it rests on. It counts as confirmed only if the model says so
   and the agent read that line of the source. A finding that is not confirmed may not be rated
   above what the cited analyzer reported there.
6. A dismissed warning must cite an observation that contains source. Otherwise it is left out.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from reposentinel.agent.report import (
    Basis,
    DismissedWarning,
    Finding,
    FindingDraft,
    Recommendation,
    RecommendationDraft,
    Severity,
)
from reposentinel.agent.state import Observation, ObservationStore

_FILE_KEYS = ("file", "path", "manifest")
_MIN_EXCERPT = 8
_MAX_EXCERPT = 600
_SEVERITIES = list(Severity)


@dataclass(frozen=True)
class DroppedFinding:
    """A finding that was removed, and why."""

    title: str
    evidence_ref: str
    reason: str


@dataclass
class GroundingResult:
    """Findings that survived, and what was changed."""

    findings: list[Finding] = field(default_factory=list)
    dropped: list[DroppedFinding] = field(default_factory=list)
    locations_removed: int = 0
    severity_changes: list[tuple[Finding, Severity]] = field(default_factory=list)
    id_by_number: dict[int, str] = field(default_factory=dict)

    def recommendations(self, drafts: list[RecommendationDraft]) -> list[Recommendation]:
        """Translate positions to ids, leaving out advice that rests only on dropped findings."""
        kept = []
        for draft in drafts:
            ids = [self.id_by_number[n] for n in draft.finding_numbers if n in self.id_by_number]
            if ids or not draft.finding_numbers:
                kept.append(Recommendation(action=draft.action, finding_ids=ids))
        return kept


def ground_findings(drafts: list[FindingDraft], store: ObservationStore) -> GroundingResult:
    """Keep the findings that the evidence supports, most severe first."""
    result = GroundingResult()
    kept: list[tuple[int, Finding]] = []
    for number, draft in enumerate(drafts, start=1):
        observation = store.get(draft.evidence_ref.strip())
        reason = _rejection(draft, observation)
        if reason or observation is None:
            result.dropped.append(DroppedFinding(draft.title, draft.evidence_ref, reason or ""))
        else:
            kept.append((number, _check(draft, observation, store, result)))
    # Recommendations refer to the model's own numbering, so it is remembered across the sort.
    kept.sort(key=lambda pair: _SEVERITIES.index(pair[1].severity))
    for index, (number, finding) in enumerate(kept, start=1):
        finding.id = f"F{index}"
        result.id_by_number[number] = finding.id
        result.findings.append(finding)
    return result


def ground_dismissed(
    drafts: list[DismissedWarning], store: ObservationStore
) -> list[DismissedWarning]:
    """Keep dismissals that rest on source the agent has seen."""
    kept = []
    for draft in drafts:
        observation = store.get(draft.evidence_ref.strip())
        if observation and any("content" in record for record in _dicts(observation.full)):
            kept.append(draft.model_copy(update={"evidence_ref": observation.id}))
    return kept


def _rejection(draft: FindingDraft, observation: Observation | None) -> str | None:
    if observation is None:
        return f"{draft.evidence_ref!r} is not an observation of this run"
    if not observation.ok:
        return f"{observation.id} is a failed call and is not evidence about the code"
    if draft.file and not _mentions_file(observation, _clean(draft.file)):
        return f"{observation.id} does not mention {draft.file!r}"
    return None


def _check(
    draft: FindingDraft, observation: Observation, store: ObservationStore, result: GroundingResult
) -> Finding:
    file = _clean(draft.file) if draft.file else None
    line = draft.line if file else None
    if file and line is not None and not any(_records_at(observation, file, line)):
        line = None
    if draft.line is not None and line is None:
        result.locations_removed += 1

    severity, basis = draft.severity, None
    if file and line is not None:
        basis = Basis.ANALYZER
        if _was_read(store, file, line):
            basis = Basis.CONFIRMED if draft.confirmed else Basis.READ
        if basis is not Basis.CONFIRMED:
            ceiling = _reported_severity(store, file, line)
            if ceiling and _SEVERITIES.index(severity) < _SEVERITIES.index(ceiling):
                severity = ceiling
    checked = {"file", "line", "severity", "confirmed", "evidence_ref", "evidence_excerpt"}
    finding = Finding(
        **draft.model_dump(exclude=checked),
        id="",
        file=file,
        line=line,
        severity=severity,
        basis=basis,
        evidence_ref=observation.id,
        evidence_excerpt=_excerpt(draft.evidence_excerpt, observation, file, line),
    )
    if severity is not draft.severity:
        result.severity_changes.append((finding, draft.severity))
    return finding


def _mentions_file(observation: Observation, file: str) -> bool:
    return any(_clean(text) == file for text in _strings(observation.full))


def _records_at(observation: Observation, file: str, line: int) -> Iterator[dict[str, Any]]:
    """Yield the parts of an output that are about this line of this file."""
    for record in _dicts(observation.full):
        names = [record[key] for key in _FILE_KEYS if isinstance(record.get(key), str)]
        if not any(_clean(name) == file for name in names):
            continue
        start, end = record.get("start_line"), record.get("end_line")
        in_range = isinstance(start, int) and isinstance(end, int) and start <= line <= end
        if record.get("line") == line or in_range:
            yield record


def _was_read(store: ObservationStore, file: str, line: int) -> bool:
    """Whether any observation of the run contains the source at this location."""
    return any(
        "content" in record
        for observation in store.all()
        for record in _records_at(observation, file, line)
    )


def _reported_severity(store: ObservationStore, file: str, line: int) -> Severity | None:
    """Return the worst severity any analyzer gave this location, if one did."""
    reported = [
        record["severity"]
        for observation in store.all()
        for record in _records_at(observation, file, line)
        if record.get("severity") in set(Severity)
    ]
    return min(map(Severity, reported), key=_SEVERITIES.index) if reported else None


def _excerpt(proposed: str, observation: Observation, file: str | None, line: int | None) -> str:
    """Return the proposed excerpt if it really occurs, and otherwise the best matching line."""
    text = proposed.strip()
    sources = [observation.summary, *_strings(observation.full)]
    if len(text) >= _MIN_EXCERPT and any(_squash(text) in _squash(s) for s in sources):
        return text[:_MAX_EXCERPT]
    if file and line is not None:
        for record in _records_at(observation, file, line):
            source = record.get("content", "").split("\n")
            index = line - record.get("start_line", line)
            if "content" in record and index < len(source):
                return source[index][:_MAX_EXCERPT]
    lines = observation.summary.splitlines()
    needles = [f"{file}:{line}" if file and line else None, file]
    for needle in filter(None, needles):
        match = next((candidate for candidate in lines if needle in candidate), None)
        if match:
            return match[:_MAX_EXCERPT]
    return "\n".join(lines[:2])[:_MAX_EXCERPT]


def _squash(text: str) -> str:
    """Remove whitespace and quoting marks, which models change without changing the meaning."""
    return re.sub(r"[\s`'\"]+", "", text).lower()


def _clean(path: str) -> str:
    return path.strip().strip("`").replace("\\", "/").removeprefix("./")


def _dicts(value: object) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _dicts(child)


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from _strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from _strings(child)
