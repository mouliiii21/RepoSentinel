import pytest
from fakes import finding

from reposentinel.agent.grounding import ground_dismissed, ground_findings
from reposentinel.agent.report import Basis, DismissedWarning, FindingDraft, RecommendationDraft
from reposentinel.agent.state import ObservationStore

SUMMARY = "Top issues (1 of 1):\n[high] bandit:B602 pkg/a.py:3 subprocess call with `shell=True`"


@pytest.fixture
def store():
    store = ObservationStore()
    issue = {"rule_id": "B602", "file": "pkg/a.py", "line": 3, "severity": "high"}
    store.add(
        step_id="s1",
        tool="static_analysis",
        args={},
        ok=True,
        summary=SUMMARY,
        full={"issues": [issue]},
    )
    store.add(step_id="s2", tool="x", args={}, ok=False, summary="Error", error={"kind": "timeout"})
    store.add(
        step_id="s3",
        tool="github_repo",
        args={},
        ok=True,
        summary="pkg/b.py lines 10-20 of 90\ncode",
        full={"file": {"path": "pkg/b.py", "start_line": 10, "end_line": 20}},
    )
    return store


def ground(store, *overrides):
    drafts = [FindingDraft(**finding(**({"evidence_ref": "obs_1"} | o))) for o in overrides]
    return ground_findings(drafts, store)


def test_a_supported_finding_is_kept(store):
    result = ground(store, {})
    assert [(f.id, f.file, f.line) for f in result.findings] == [("F1", "pkg/a.py", 3)]
    assert result.dropped == []


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"evidence_ref": "obs_99"}, "not an observation of this run"),
        ({"evidence_ref": "obs_2"}, "failed call"),
        ({"file": "pkg/invented.py"}, "does not mention"),
        ({"evidence_ref": "obs_3"}, "does not mention"),
    ],
)
def test_an_unsupported_finding_is_dropped(store, overrides, reason):
    result = ground(store, overrides)
    assert result.findings == []
    assert reason in result.dropped[0].reason


def test_an_invented_line_is_removed_but_the_finding_stays(store):
    result = ground(store, {"line": 77})
    assert result.findings[0].line is None
    assert result.locations_removed == 1


def test_a_line_inside_a_file_that_was_read_is_supported(store):
    read = {"evidence_ref": "obs_3", "file": "pkg/b.py"}
    result = ground(store, read | {"line": 15}, read | {"line": 21})
    assert [f.line for f in result.findings] == [15, None]


def test_an_unconfirmed_finding_is_not_rated_above_its_evidence(store):
    result = ground(store, {"severity": "critical"})
    assert result.findings[0].severity == "high"
    assert result.findings[0].basis is Basis.ANALYZER
    assert [(f.id, old) for f, old in result.severity_changes] == [("F1", "critical")]


def test_a_finding_may_be_rated_below_its_evidence(store):
    result = ground(store, {"severity": "low"})
    assert result.findings[0].severity == "low"
    assert result.severity_changes == []


def test_reading_the_code_confirms_a_finding_and_lifts_the_cap(store):
    store.add(
        step_id="s4",
        tool="github_repo",
        args={},
        ok=True,
        summary="pkg/a.py lines 1-9 of 9",
        full={"file": {"path": "pkg/a.py", "start_line": 1, "end_line": 9, "content": "..."}},
    )
    result = ground(store, {"severity": "critical", "confirmed": True})
    assert result.findings[0].severity == "critical"
    assert result.findings[0].basis is Basis.CONFIRMED
    unsure = ground(store, {"severity": "critical"})
    assert unsure.findings[0].severity == "high"
    assert unsure.findings[0].basis is Basis.READ


def test_a_claim_to_have_confirmed_unread_code_is_not_believed(store):
    result = ground(store, {"severity": "critical", "confirmed": True})
    assert result.findings[0].basis is Basis.ANALYZER
    assert result.findings[0].severity == "high"


def test_the_cap_holds_whichever_observation_is_cited(store):
    read = {"path": "pkg/a.py", "start_line": 1, "end_line": 9, "content": "..."}
    store.add(step_id="s4", tool="x", args={}, ok=True, summary="", full={"file": read})
    result = ground(store, {"evidence_ref": "obs_4", "severity": "critical"})
    assert result.findings[0].severity == "high"


def test_the_excerpt_of_code_that_was_read_is_the_line_itself(store):
    store.add(
        step_id="s4",
        tool="github_repo",
        args={},
        ok=True,
        summary="pkg/a.py lines 2-4 of 9",
        full={
            "file": {
                "path": "pkg/a.py",
                "start_line": 2,
                "end_line": 4,
                "content": "def f():\n    run(cmd)\n    return 1",
            }
        },
    )
    read = {"evidence_ref": "obs_4", "line": 3}
    invented = ground(store, read | {"evidence_excerpt": "something else entirely"})
    assert invented.findings[0].evidence_excerpt == "    run(cmd)"
    several = ground(store, read | {"evidence_excerpt": "run(cmd)\nreturn 1"})
    assert several.findings[0].evidence_excerpt == "run(cmd)\nreturn 1"


def test_a_warning_can_only_be_dismissed_on_the_strength_of_source(store):
    read = store.add(
        step_id="s4",
        tool="github_repo",
        args={},
        ok=True,
        summary="",
        full={"file": {"path": "pkg/a.py", "start_line": 1, "end_line": 1, "content": "x"}},
    )
    drafts = [
        DismissedWarning(warning="w", evidence_ref=ref, reason="r")
        for ref in ("obs_1", "obs_2", "obs_99", read.id)
    ]
    assert [item.evidence_ref for item in ground_dismissed(drafts, store)] == [read.id]


def test_a_finding_without_a_location_is_neither_confirmed_nor_unconfirmed(store):
    result = ground(store, {"file": None, "line": None, "severity": "critical"})
    assert result.findings[0].basis is None
    assert result.findings[0].severity == "critical"


def test_findings_are_ordered_by_their_final_severity(store):
    result = ground(
        store,
        {"title": "capped", "severity": "critical"},
        {"title": "general", "severity": "critical", "file": None, "line": None},
    )
    assert [f.title for f in result.findings] == ["general", "capped"]


def test_paths_are_compared_in_one_spelling(store):
    assert ground(store, {"file": "./pkg\\a.py"}).findings[0].file == "pkg/a.py"


def test_a_real_excerpt_is_kept_despite_changed_quoting(store):
    excerpt = 'subprocess call with "shell=True"'
    assert ground(store, {"evidence_excerpt": excerpt}).findings[0].evidence_excerpt == excerpt


def test_an_invented_excerpt_is_replaced_by_the_real_line(store):
    result = ground(store, {"evidence_excerpt": "os.system(user_input) on line 3"})
    assert result.findings[0].evidence_excerpt == SUMMARY.splitlines()[1]


def test_recommendations_follow_findings_through_sorting_and_dropping(store):
    result = ground(
        store,
        {"title": "low one", "severity": "low"},
        {"title": "dropped", "evidence_ref": "obs_99"},
        {"title": "high one", "severity": "high"},
    )
    assert [f.title for f in result.findings] == ["high one", "low one"]
    kept = result.recommendations(
        [
            RecommendationDraft(action="fix low", finding_numbers=[1]),
            RecommendationDraft(action="fix dropped", finding_numbers=[2]),
            RecommendationDraft(action="fix high", finding_numbers=[3, 2]),
            RecommendationDraft(action="general", finding_numbers=[]),
        ]
    )
    assert [(r.action, r.finding_ids) for r in kept] == [
        ("fix low", ["F2"]),
        ("fix high", ["F1"]),
        ("general", []),
    ]
