from pathlib import Path
from uuid import uuid4

import pytest
from test_v3_findings import report

from researchassistant.contracts.v3_capture import DocumentProvenance
from researchassistant.contracts.v3_pursuit import Target
from researchassistant.storage.v3_pursuits import Visits


def test_capture_matches_assigned_work_across_provisional_doi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with report(tmp_path / "identity.db", monkeypatch, uuid4()) as (_, assignment):
        snapshot = assignment.snapshot
        document = DocumentProvenance(
            doi="10.1088/1748-9326/adcfb5",
            access="full_text",
            route="fixture",
        )
        captured = snapshot.model_copy(
            update={"mapping": snapshot.mapping.model_copy(update={"document": document})}
        )
        visits = Visits()
        url_alias = Target(url=str(snapshot.source_url)).aliases[0]
        doi_alias = Target(doi=document.doi).aliases[0]
        visits.aliases[url_alias] = "assigned-url"
        visits.aliases[doi_alias] = "provisional-doi"
        visits.aliases["source:" + str(assignment.source.source_id)] = "assigned-url"
        with pytest.raises(ValueError, match="ambiguous alias bridge"):
            visits.resolve(Target(url=str(snapshot.source_url), doi=document.doi))
        assert visits.capture_matches(captured, (assignment,)) == [assignment]
        visits.aliases["doi:10.1234/other"] = "assigned-url"
        with pytest.raises(ValueError, match="conflicting captured stable"):
            visits.capture_matches(captured, (assignment,))
