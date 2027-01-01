"""Replay fixed comparison frames and independent verdicts without a model or network."""
import hashlib
import json
import urllib.error
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from content_platform.studio import poster, visual_sync as sync


def _config(support=None):
    route = dict(model=poster._MODEL, provider="openai-responses", base_url="http://localhost/responses")
    if support is not None:
        route["supports_temperature"] = support
    unrelated = dict(route, model="other", supports_temperature=True)
    return SimpleNamespace(llm_enabled=True, llm_base_url="", llm_api_key="fixture",
                           llm_fallbacks_json=json.dumps([unrelated, route]))


def _reply(score=.98, **overrides):
    verdict = dict.fromkeys(sync.REQUIRED, True)
    verdict.update(score=score, observations=["private reviewer comment"], diagnostic="none", subcause="none")
    verdict.update(overrides)
    return json.dumps(dict(output_text=json.dumps(verdict))).encode()


@pytest.mark.parametrize("capability", [True, None, False, "true"])
def test_temperature_only_for_explicitly_compatible_final_review(tmp_path, capability):
    src = tmp_path / "sample.png"
    src.write_bytes(b"image")
    trace = {}
    with patch.object(poster, "http_fetch", return_value=_reply()) as send:
        poster._visual(_config(capability), src, "check", "pair", audit_trace=trace)
        poster._visual(_config(capability), src, "check", "cover")
    request, other = [json.loads(c.kwargs["data"]) for c in send.call_args_list]
    if capability is True:
        assert request["temperature"] == trace["temperature_requested"] == 0
    else:
        assert "temperature" not in request and trace["temperature_requested"] is None
    assert "temperature" not in other
    assert request["store"] is False and request["stream"] is True
    assert trace["request_sha256"] == hashlib.sha256(send.call_args_list[0].kwargs["data"]).hexdigest()


def test_no_retry_without_sampling_parameter_on_bad_request(tmp_path):
    src = tmp_path / "sample.png"
    src.write_bytes(b"image")
    error = urllib.error.HTTPError("", 400, "unsupported", {}, None)
    with patch.object(poster, "http_fetch", side_effect=error) as send:
        with pytest.raises(ValueError, match="vision_transport_rejected"):
            poster._visual(_config(True), src, "check", "pair", audit_trace={})
        send.assert_called_once()


def _plate(tmp_path, rows, speech, earlier):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    path = tmp_path / "master.mp4"
    folder = tmp_path / "evidence"
    folder.mkdir()
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 8, (480, 240))
    assert writer.isOpened()
    scenes = []
    try:
        for i, (words, cells) in enumerate(((earlier, ("INPUT", "Check source")), (speech, rows))):
            board = dict(kind="compare", speech=words, items=list(cells), check="Inspect both records.")
            scenes.append(dict(narration=words, board=board, beats=[], i2v=False,
                               speech_start=i, speech_end=i+1, end_s=i+1))
            frame = np.full((240, 480, 3), 245, np.uint8)
            for j, cell in enumerate(cells):
                cv2.putText(frame, cell, (14, 82+j*72), cv2.FONT_HERSHEY_SIMPLEX, .8, (0, 0, 0), 2)
            for _ in range(8):
                writer.write(frame)
    finally:
        writer.release()
    cap = cv2.VideoCapture(str(path))
    try:
        for i in (0, 1):
            assert cap.set(cv2.CAP_PROP_POS_FRAMES, i*8+2)
            ok, image = cap.read()
            assert ok and cv2.imwrite(str(folder / f"shot_{i+1:02d}.png"), image)
    finally:
        cap.release()
    return dict(video=dict(path=str(path)), scenes=scenes)


@pytest.mark.parametrize("rows,speech,earlier,blocked", [
    (("Jacket: M", "Jacket: L"), "The jacket size changed.", "Original size M.", {}),
    (("Jacket", "Jacket"), "The jacket size changed.", "Original size M.",
     dict(score=.76, specific_visual=False, diagnostic="evidence")),
    (("Original: no date", "Summary: Friday"), "The deadline was added.", "The notes have no deadline.", {}),
    (("Meeting", "Friday"), "The deadline was added.", "The notes have no deadline.",
     dict(score=.82, readable=False, diagnostic="layout")),
    (("Old: floor 1", "New: floor 2"), "The floor changed.", "We started on floor 1.", {}),
    (("Old: floor 1", "New: floor 2"), "The floor changed.", "We started on floor 3.",
     dict(score=.76, meaning_matches=False, diagnostic="evidence")),
])
def test_fixed_pixels_stable_request_and_independent_veto(tmp_path, rows, speech, earlier, blocked):
    pack = _plate(tmp_path, rows, speech, earlier)
    packets = []

    def replay(url, *, data, **kwargs):
        request = json.loads(data)
        context = json.loads(request["input"][0]["content"][0]["text"])
        if context["is_opening"]:
            return _reply()
        assert context["previous_spoken_lines"] == [earlier]
        assert context["this_scene"]["speech"] == speech
        assert "specific_visual=false" in request["instructions"]
        assert "meaning_matches=false" in request["instructions"]
        packets.append(data)
        return _reply(**blocked) if len(packets) == 1 else _reply(score=.99, new_information=False)

    with patch.object(poster, "http_fetch", side_effect=replay) as send:
        first = sync.audit(_config(True), pack)["rows"][1]
        pack["scenes"][1]["board"] = dict(reversed(list(pack["scenes"][1]["board"].items())))
        second = sync.audit(_config(True), pack)["rows"][1]
    assert send.call_count == 4 and len(packets) == 2 and packets[0] == packets[1]
    assert first["frame"] == second["frame"] and first["pair"] == second["pair"]
    assert first["review"]["request_sha256"] == second["review"]["request_sha256"]
    assert first["review"]["later_frame"] == 14
    assert first["review"]["verdict_sha256"] != second["review"]["verdict_sha256"]
    assert "private reviewer comment" not in json.dumps([first, second])
    assert sync.approved(first) is (not blocked)
    assert first["diagnostic"] == blocked.get("diagnostic", "")
    assert not sync.approved(second)


@pytest.mark.parametrize("value,expected", [(0, 0), (.25, .25), (True, None), ("0", None), (9, None), (None, None)])
def test_only_response_envelope_can_report_sampling(value, expected):
    response = {"temperature": value, "output_text": json.dumps({"temperature": 1})}
    assert poster._reported_temperature(json.dumps(response)) == expected
    event = {"type": "response.completed", "response": response}
    assert poster._reported_temperature("data: " + json.dumps(event) + "\n\ndata: [DONE]\n") == expected
    assert poster._reported_temperature(json.dumps({"output_text": response["output_text"]})) is None


def test_visual_sync_separates_text_gates_from_visual_dimensions():
    assert sync.REQUIRED == ("image_observed", "meaning_matches", "specific_visual", "readable", "new_information")
    assert "hook_valid" not in sync.REQUIRED and "spoken_copy_clean" not in sync.REQUIRED


def test_tiebreak_2_of_3_filters_nondeterministic_single_flip_and_keeps_true_defects(tmp_path):
    pack = _plate(tmp_path, ("Old: floor 1", "New: floor 2"), "The floor changed.", "We started on floor 1.")

    def make_replay(scene1_replies):
        it = iter(scene1_replies)
        def _replay(url, *, data, **kwargs):
            ctx = json.loads(json.loads(data)["input"][0]["content"][0]["text"])
            return _reply(score=.96) if ctx["is_opening"] else next(it)
        return _replay

    # Case 1: Nondeterministic route (temperature=1.0), single subjective flip -> 2/3 passes conservatively.
    seq_noise = [
        _reply(score=.70, specific_visual=False, diagnostic="layout", subcause="unclear_hierarchy"),
        _reply(score=.94),
        _reply(score=.90),
    ]
    with patch.object(poster, "http_fetch", side_effect=make_replay(seq_noise)) as send:
        res = sync.audit(_config(False), pack)
    assert send.call_count == 4
    row = res["rows"][1]
    assert sync.approved(row)
    assert row["score"] == .90  # conservative minimum among passing votes
    assert row["review"]["majority_rule"] == "2_of_3" and len(row["review"]["votes"]) == 3

    # Case 2: True defect fails 2/3 votes -> stays rejected.
    seq_defect = [
        _reply(score=.70, specific_visual=False, diagnostic="layout", subcause="unclear_hierarchy"),
        _reply(score=.72, specific_visual=False, diagnostic="layout", subcause="unclear_hierarchy"),
        _reply(score=.92),
    ]
    with patch.object(poster, "http_fetch", side_effect=make_replay(seq_defect)) as send:
        res = sync.audit(_config(False), pack)
    assert send.call_count == 4
    row = res["rows"][1]
    assert not sync.approved(row)
    assert row["review"]["majority_rule"] == "2_of_3"

    # Case 3: Clearly low score (<0.65) or unreadable -> immediate 1-vote veto, no tiebreak.
    seq_hard = [
        _reply(score=.58, specific_visual=False, diagnostic="layout", subcause="unclear_hierarchy"),
    ]
    with patch.object(poster, "http_fetch", side_effect=make_replay(seq_hard)) as send:
        res = sync.audit(_config(False), pack)
    assert send.call_count == 2
    assert not sync.approved(res["rows"][1])
    assert "majority_rule" not in res["rows"][1]["review"]
