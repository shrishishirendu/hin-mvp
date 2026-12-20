"""RPT-01..05 reports, approval, amendment, PDF export and search; PLT-04 AI-draft labelling."""
import json

from app.models import Report

from .test_extraction import find, run_extraction, transcribed, with_gp_transcript

REVIEWER = {"reviewer_email": "reviewer@hin.test"}


def gp_session(client, clin):
    s = transcribed(client, clin, **REVIEWER)
    with_gp_transcript(client, s)
    run_extraction(client)
    return s


def section(rep, key):
    return next(x for x in rep["report"]["sections"] if x["key"] == key)


def test_report_is_drafted_with_every_line_sourced(client, clin):
    s = gp_session(client, clin)
    rep = client.get(f"/api/sessions/{s['id']}/report", headers=clin).json()
    r = rep["report"]
    assert r["revision"] == 1 and r["status"] == "draft" and r["ai_draft"] and r["engine"] == "report-rules-v1"
    assert [x["key"] for x in r["sections"]] == ["summary", "observations", "instructions", "actions", "unclear"]
    assert set(rep["header"]) >= {"Date", "Time", "Department", "Participants", "Interaction type", "Consent"}
    assert "Patient A (synthetic) (Patient)" in rep["header"]["Participants"] and "given (verbal)" in rep["header"]["Consent"]
    for sec in r["sections"]:
        for b in sec["bullets"]:
            assert b["sources"] and all("start" in src for src in b["sources"])
    summary = " ".join(b["text"] for b in section(rep, "summary")["bullets"])
    assert "Reports cough" in summary and "No " in summary and "fever" in summary and "Past history: pneumonia" in summary
    assert "Allergy: penicillin (reaction: rash)" in summary
    obs = " ".join(b["text"] for b in section(rep, "observations")["bullets"])
    assert "Blood pressure 142/88 (unit not stated)" in obs and "Investigations requested: chest X-ray, full blood count and C-reactive protein" in obs
    instr = " ".join(b["text"] for b in section(rep, "instructions")["bullets"])
    assert "Book a review in two weeks (due: 2 weeks)" in instr and "emergency department" in instr
    assert any("Owner: Clinician" in b["text"] for b in section(rep, "actions")["bullets"])
    # The misheard medicine is still open for review, so it shows under unclear rather than as a current medicine.
    unclear = " ".join(b["text"] for b in section(rep, "unclear")["bullets"])
    assert "amlody pine" in unclear and "Current medicines" not in summary


def test_empty_sections_say_none_stated_and_unsourced_lines_are_dropped(client, clin, admin):
    from app.report import service
    from app.report.compose import build_sections

    class Writer:
        name = "stub"

        def write(self, segments, items, speakers):
            return {"summary": [{"text": "Grounded.", "segment_ids": ["s0"]}, {"text": "Invented.", "segment_ids": []},
                                {"text": "Bad line.", "segment_ids": ["s99"]}]}

    service.set_writer(Writer())
    s = transcribed(client, clin)
    run_extraction(client)
    r = client.get(f"/api/sessions/{s['id']}/report", headers=clin).json()["report"]
    assert [b["text"] for b in r["sections"][0]["bullets"]] == ["Grounded."] and r["dropped"] == 2
    assert all(x["bullets"] == [] and x["none"] == "None stated" for x in r["sections"][1:])
    ev = client.get("/api/audit", params={"object_type": "report", "action": "create"}, headers=admin).json()
    assert ev[0]["detail"]["dropped_without_source"] == 2
    assert build_sections({}, [])[0][0]["none"] == "None stated"


def test_review_flow_lock_amend_and_audit(client, clin, reviewer, admin):
    s = gp_session(client, clin)
    base = f"/api/sessions/{s['id']}/report"
    x = client.get(f"/api/sessions/{s['id']}/extraction", headers=clin).json()
    bullet = section(client.get(base, headers=clin).json(), "summary")["bullets"][0]
    r = client.patch(f"{base}/bullets/{bullet['id']}", json={"text": "Three weeks of dry cough with occasional clear sputum."}, headers=clin)
    edited = section(r.json(), "summary")["bullets"][0]
    assert edited["edited"] and edited["sources"] == bullet["sources"]
    assert client.post(f"{base}/approve", headers=reviewer).status_code == 409  # not yet sent for review
    assert client.post(f"{base}/submit", headers=reviewer).status_code == 403
    assert client.post(f"{base}/submit", headers=clin).json()["report"]["status"] == "in_review"
    assert client.post(f"{base}/approve", headers=clin).status_code == 403  # only a reviewer approves
    r = client.post(f"{base}/approve", headers=reviewer)
    assert r.status_code == 409 and "still open" in r.json()["detail"]
    for i in [i for i in x["findings"] + x["actions"] if i["review_status"] == "open"]:
        client.post(f"/api/sessions/{s['id']}/extraction/items/{i['id']}/review", json={"decision": "correct", "text": "amlodipine"}, headers=reviewer)
    r = client.post(f"{base}/approve", headers=reviewer)
    assert r.status_code == 409 and "regenerate" in r.json()["detail"]  # the draft predates the review decisions
    rep = client.post(f"{base}/generate", headers=reviewer).json()
    summary = " ".join(b["text"] for b in section(rep, "summary")["bullets"])
    assert "Current medicines: amlodipine 5 milligrams" in summary and rep["report"]["status"] == "in_review"
    rep = client.post(f"{base}/approve", headers=reviewer).json()
    assert rep["report"]["status"] == "approved" and not rep["report"]["ai_draft"]
    assert rep["report"]["approval"].startswith("Approved by Demo Clinical Reviewer")
    assert client.get(f"/api/sessions/{s['id']}", headers=clin).json()["status"] == "approved"
    # Locked: edits and regeneration are refused; a change is an amendment with a reason.
    b = section(rep, "summary")["bullets"][0]
    assert client.patch(f"{base}/bullets/{b['id']}", json={"text": "x"}, headers=clin).status_code == 409
    assert client.post(f"{base}/generate", headers=clin).status_code == 409
    assert client.post(f"{base}/amend", json={"reason": ""}, headers=clin).status_code == 422
    rep = client.post(f"{base}/amend", json={"reason": "Patient later confirmed the cough is productive"}, headers=clin).json()
    assert rep["report"]["revision"] == 2 and rep["report"]["status"] == "draft" and rep["report"]["ai_draft"]
    client.patch(f"{base}/bullets/{section(rep, 'summary')['bullets'][0]['id']}", json={"text": "Three weeks of productive cough."}, headers=clin)
    client.post(f"{base}/submit", headers=clin)
    rep = client.post(f"{base}/approve", headers=reviewer).json()
    assert [(v["revision"], v["status"]) for v in rep["revisions"]] == [(1, "superseded"), (2, "approved")]
    old = client.get(base, params={"revision": 1}, headers=clin).json()["report"]
    assert old["status"] == "superseded" and "since amended" in old["approval"]
    events = client.get("/api/audit", params={"object_type": "report"}, headers=admin).json()
    states = [e["detail"].get("state") for e in events if e["action"] == "edit"]
    assert states.count("in_review") == 2 and "amendment" in states
    assert sum(1 for e in events if e["action"] == "approve") == 2
    assert "productive" not in json.dumps([e for e in events if e["action"] != "edit" or e["detail"].get("state") != "amendment"])


def test_pdf_export_watermark_audit_and_access(client, clin, clin2, admin):
    s = gp_session(client, clin)
    r = client.get(f"/api/sessions/{s['id']}/report/pdf", headers=clin)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content[:4] == b"%PDF"
    assert "DRAFT" in r.headers["content-disposition"]
    assert client.get(f"/api/sessions/{s['id']}/report/pdf", headers=clin2).status_code == 404
    assert client.get(f"/api/sessions/{s['id']}/report/pdf", headers=admin).status_code == 403
    ev = client.get("/api/audit", params={"action": "export"}, headers=admin).json()
    assert len(ev) == 1 and ev[0]["detail"]["status"] == "draft"


def test_pdf_text_has_watermark_and_sources():
    from app.report.pdf import render
    sections = [{"key": "summary", "title": "Summary", "bullets": [{"id": "a", "text": "Reports cough.", "sources": [{"segment_id": "s1", "start": 65}]}], "none": "None stated"},
                {"key": "actions", "title": "Actions", "bullets": [], "none": "None stated"}]
    draft = render({"Date": "20 Dec 2026"}, sections, "draft", None)
    final = render({"Date": "20 Dec 2026"}, sections, "approved", "Approved by Dr R on 20 Dec 2026 13:00 AEDT")
    assert draft[:4] == final[:4] == b"%PDF" and draft != final


def test_withdrawal_removes_reports(client, clin):
    s = gp_session(client, clin)
    client.post(f"/api/sessions/{s['id']}/withdraw-consent", json={"participant_id": s["participants"][1]["id"], "method": "verbal"}, headers=clin)
    with client.db_factory() as db:
        assert db.query(Report).count() == 0


def test_search_by_term_filters_and_access(client, clin, clin2, reviewer, admin):
    s = gp_session(client, clin)
    other = transcribed(client, clin, department="Cardiology", interaction_type="Specialist appointment")
    run_extraction(client)
    r = client.get("/api/search", params={"q": "CRP"}, headers=clin).json()
    assert "c-reactive protein" in r["terms"]
    assert [x["id"] for x in r["results"]] == [s["id"]]
    hits = r["results"][0]["hits"]
    assert any(h["kind"] == "transcript" and "CRP" in h["snippet"] and h["start"] >= 0 for h in hits)
    assert any(h["kind"] == "finding" and h["text"] == "C-reactive protein" for h in hits)
    assert r["results"][0]["report_status"] == "draft"
    assert [x["id"] for x in client.get("/api/search", params={"department": "Cardiology"}, headers=clin).json()["results"]] == [other["id"]]
    assert len(client.get("/api/search", params={"role": "Patient"}, headers=clin).json()["results"]) == 2
    assert client.get("/api/search", params={"role": "Nurse"}, headers=clin).json()["results"] == []
    assert client.get("/api/search", params={"date_from": "2099-01-01"}, headers=clin).json()["results"] == []
    # Access rules hold: another clinician and an admin see nothing; the assigned reviewer sees only their session.
    assert client.get("/api/search", params={"q": "cough"}, headers=clin2).json()["results"] == []
    assert client.get("/api/search", params={"q": "cough"}, headers=admin).json()["results"] == []
    assert [x["id"] for x in client.get("/api/search", params={"q": "cough"}, headers=reviewer).json()["results"]] == [s["id"]]
    ev = client.get("/api/audit", params={"object_type": "search"}, headers=admin).json()
    assert ev and "cough" not in json.dumps(ev)


def test_untouched_draft_follows_reextraction_but_edited_one_is_kept(client, clin):
    s = gp_session(client, clin)
    base = f"/api/sessions/{s['id']}/report"
    first = client.get(base, headers=clin).json()["report"]
    client.post(f"/api/sessions/{s['id']}/extraction/run", headers=clin)
    run_extraction(client)
    second = client.get(base, headers=clin).json()["report"]
    assert second["revision"] == 1 and second["generated_at"] != first["generated_at"]
    b = second["sections"][0]["bullets"][0]
    client.patch(f"{base}/bullets/{b['id']}", json={"text": "Edited by hand."}, headers=clin)
    client.post(f"/api/sessions/{s['id']}/extraction/run", headers=clin)
    run_extraction(client)
    third = client.get(base, headers=clin).json()["report"]
    assert third["sections"][0]["bullets"][0]["text"] == "Edited by hand." and third["stale"]


def test_startup_adds_columns_new_in_this_release(engine):
    """Staging and production databases predate reports.generated_at and clinical_items.updated_at."""
    from sqlalchemy import inspect, text
    from app.main import init_db
    with engine.begin() as conn:
        conn.execute(text('ALTER TABLE clinical_items DROP COLUMN updated_at'))
    assert "updated_at" not in {c["name"] for c in inspect(engine).get_columns("clinical_items")}
    init_db(bind=engine, seed=False)
    assert "updated_at" in {c["name"] for c in inspect(engine).get_columns("clinical_items")}


def test_evaluation_runs_and_guards_the_gp_baseline():
    from eval.run_eval import main
    r = main()
    gp = next(s for s in r["scenarios"] if s["id"] == "SYN-GP-01")
    assert r["overall"]["report_lines_without_source"] == 0
    assert gp["script"]["findings"]["recall"] >= 0.9 and gp["script"]["actions"]["recall"] >= 0.8
    assert 0 < gp["asr"]["wer"] < 0.3 and "amlodipine" in gp["asr"]["terms_lost"]
