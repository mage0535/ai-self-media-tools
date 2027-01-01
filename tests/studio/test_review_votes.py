"""Which reviewer replies may be voted on again, replayed through the real audit."""
import json
from unittest.mock import patch

import pytest

from content_platform import cover_quality
from content_platform.studio import poster, visual_sync as sync
from tests.studio.test_visual_consistency110 import _config, _plate, _reply


def _audit(tmp_path, *replies, beats=()):
    pack = _plate(tmp_path, ("Old: floor 1", "New: floor 2"), "The floor changed.", "We started on floor 1.")
    pack["scenes"][1]["beats"] = list(beats)
    queue = iter(replies)
    sent = []

    def replay(url, *, data, **kwargs):
        request = json.loads(data)
        if json.loads(request["input"][0]["content"][0]["text"])["is_opening"]:
            return _reply()
        sent.append((request["instructions"], request["text"]))
        return next(queue)

    with patch.object(poster, "http_fetch", side_effect=replay):
        row = sync.audit(_config(False), pack)["rows"][1]
    assert all(s == sent[0] for s in sent)  # identical instructions and schema on every vote
    return row, len(sent)


def _close(cause):
    return _reply(score=.70, specific_visual=False, diagnostic="evidence", subcause=cause)


@pytest.mark.parametrize("named", [dict(subcause="wrong_value"), dict(diagnostic="values"), dict(subcause="unclear_hierarchy")])
def test_an_approval_that_names_a_defect_is_rejected_without_a_second_vote(tmp_path, named):
    row, calls = _audit(tmp_path, _reply(**named))
    assert calls == 1 and not sync.approved(row)
    assert row["subcause"] == "contradictory_verdict" and "majority_rule" not in row["review"]


@pytest.mark.parametrize("cause", ["insufficient_fit", "wrong_value", "wrong_unit", "missing_source",
                                   "reversed_change", "unsubstantiated_claim", "none"])
def test_named_defects_are_final_on_the_first_vote(tmp_path, cause):
    row, calls = _audit(tmp_path, _close(cause))
    assert calls == 1 and not sync.approved(row)


def test_unclear_hierarchy_gets_two_more_votes(tmp_path):
    row, calls = _audit(tmp_path, _close("unclear_hierarchy"), _reply(score=.9), _reply(score=.8))
    assert calls == 3 and sync.approved(row) and row["score"] == .8


def _words(*lines):
    return dict(available=True, words=[
        dict(text=text, confidence=90, left=10, top=top, width=200, height=30, block=i, line=1)
        for i, (text, top) in enumerate(lines)])


BEAT = [dict(text="The floor changed.", at=1, end=2)]
CELLS = (("Old: floor 1", 60), ("New: floor 2", 130))


@pytest.mark.parametrize("frame,peak,votes", [
    (_words(*CELLS), _words(("The floor changed.", 200)), 3),
    (_words(*CELLS), _words(("The floor changed.", 140)), 1),      # the subtitle covers one side
    (_words(CELLS[0]), _words(("The floor changed.", 200)), 1),    # one side is missing
    (_words(*CELLS), _words(), 1),                                 # the subtitle cannot be located
    (dict(available=False, words=[]), _words(), 1),                # no local OCR, no proof
])
def test_missing_contrast_needs_pixel_proof_before_a_second_vote(tmp_path, frame, peak, votes):
    with patch.object(cover_quality, "_run_ocr", side_effect=[frame, peak]):
        row, calls = _audit(tmp_path, _close("missing_contrast"), _reply(score=.9), _reply(score=.9), beats=BEAT)
    assert calls == votes and sync.approved(row) is (votes == 3)
