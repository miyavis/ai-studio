import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_studio.web.reads.delivery import delivery_view, progress_view

H="a"*64

class DeliveryProjectionTest(unittest.TestCase):
    def test_formal_export_is_not_final_visual_qc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            post={"exports":[{"export_id":H,"source":"output/master.mp4","source_sha256":H}]}
            binding={"export_id":H,"relpath":"output/master.mp4","sha256":H,
                     "production_plan_id":H,"frames":24,"fps":24,"size":[32,32],"cuts":[]}
            record=root/f"output/production/director/exports/{H}/export.json"
            record.parent.mkdir(parents=True);record.write_text(json.dumps({"production_plan_id":H,"selection":[],"destination":"output/master.mp4","sha256":H}));(root/"output/master.mp4").write_bytes(b"master")
            with patch("ai_studio.core.postprocess.evidence.export_record",return_value=binding):
                result=delivery_view(root,{"plan_id":H},post)
            self.assertEqual(result["status"],"verified")
            self.assertEqual(result["formal_exports"][0]["current_plan"],True)
            self.assertFalse(result["formal_exports"][0].get("visual_qc_go",False))
            self.assertEqual(result["independent"],[])
            with patch("ai_studio.core.postprocess.evidence.export_record", side_effect=PermissionError):
                denied = delivery_view(root, {"plan_id": H}, post)
            self.assertEqual(denied["status"], "blocked")
            self.assertEqual(denied["formal_exports"][0]["verification"], "permission_denied")
            self.assertIn("读取权限不足", denied["reason"])

    def test_invalid_export_keeps_record_and_inflight_is_not_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            post={"exports":[{"export_id":H,"source":"output/master.mp4","source_sha256":H}]}
            with patch("ai_studio.core.postprocess.evidence.export_record",side_effect=ValueError("changed")):
                result=delivery_view(root,{"plan_id":H},post)
            self.assertEqual(result["status"],"blocked")
            self.assertFalse(result["formal_exports"][0]["verified"])
            formal={"plan_id":H,"status":"ready","approval_status":"approved",
                    "shots":[{"shot_id":1,"candidate_status":"submitted"}],
                    "unresolved_attempts":[{"shot_id":1,"plan_id":H,"current_plan":True,"status":"submitted"}]}
            progress,jobs=progress_view(root,formal,[],[{"shot_id":1}],{"phase":"video"},result)
            self.assertEqual(progress["inflight_shots"],1)
            self.assertEqual(jobs[0]["state"],"submitted")
            self.assertNotEqual(jobs[0]["state"],"running")

    def fixture(self,root, *, count=1, mode="song", derivatives=0, folder=None):
        from ai_studio.core.production.pipeline import _sha, _bytes
        sha=lambda b: hashlib.sha256(b).hexdigest()
        def put(path,payload):
            f=root/path;f.parent.mkdir(parents=True,exist_ok=True)
            f.write_bytes(payload if isinstance(payload,bytes) else json.dumps(payload).encode())
            return sha(f.read_bytes())
        pid,eid,take,render="a"*64,"b"*64,"c"*32,"d"*32
        shots, selections, cuts = [], [], []
        for sid in range(1, count + 1):
            art={"kind":"video","path":f"output/production/candidates/{sid}/{render}/candidate.mp4","sha256":sha(b"clip")}
            put(art["path"],b"clip")
            receipt={"plan_id":pid,"shot_id":sid,"attempt_id":take,"render_id":render,"status":"rendered","artifact":art}
            rp=f"output/production/attempts/{pid}/{sid}/{take}/result.json"
            rs=put(rp,{"receipt":receipt,"sha256":_sha(_bytes(receipt))})
            qp=f"output/production/video_visual_qc/{pid}/{sid:02d}-{take}.json"
            qs=put(qp,{"plan_id":pid,"shot_id":sid,"attempt_id":take,"artifact":art,"visual_result":"pass",
                       "dual_agent_visual":True,"actual_observation":"legacy combined dual review",
                       "job_id":"job1","source_sha256":"e"*64,"generated_frames":24,"edit_frames":24})
            selections.append({"shot_id":sid,"attempt_id":take,"artifact":art})
            cuts.append({"shot_id":sid,"start_frame":24*(sid-1),"end_frame":24*sid})
            shots.append({**cuts[-1],"selection":selections[-1],"source_result":{"path":rp,"sha256":rs},
                          "source_review":{"qc_path":qp,"qc_sha256":qs,"conclusion":"GO","source_attempt_id":take,"source_sha256":art["sha256"]}})
            if sid <= derivatives:
                shots[-1]["derivative"]={"shot":sid}
        master="output/master.mp4"; ms=put(master,b"master")
        ep=f"output/production/director/exports/{eid}/export.json"
        song="output/music/approved.flac"; song_sha=put(song,b"original song")
        track={"mode":mode,"relpath":song,"sha256":song_sha}
        es=put(ep,{"production_plan_id":pid,"selection":selections,"destination":master,"sha256":ms,"soundtrack":track})
        folder=folder or "output/最终交付"; final=put(folder+"/renamed.mp4",b"\x00\x00\x00\x18ftypisomfinal bytes")
        sidecars={"subtitle.srt":put(folder+"/subtitle.srt",b"srt")} if mode=="song" else {}
        frames=24*count
        md={"official_export":ep,"official_export_sha256":es,"official_mp4_sha256":ms,"timeline_id":H,
            "shots":shots,"result":{"frames":frames,"fps":24,"size":[32,32],"output_sha256":final},"sidecars":sidecars}
        m=put(folder+"/creative-manifest.json",md)
        report={"manifest_sha256":m,"file_sha256":final,"baseline_sha256":ms,
                "final_review":"GO","status":"independent_final_qc_GO_evidence_only_not_release",
                "video":{"nb_read_frames":str(frames),"width":32,"height":32},"sidecars":sidecars,
                "derivatives":[row["derivative"] for row in shots if "derivative" in row],
                "shot_sample_compare":[{"shot":row["shot_id"]} for row in shots]}
        report["approved_song_flac_sha256" if mode=="song" else "approved_audio_sha256"]=song_sha
        for flag in ("audio_exact_packet_equality","sidecar_byte_equality","all_selected_source_artifact_result_qc_hashes_verified",
                     "all_source_order_and_frame_intervals_verified"):
            report[flag]=True
        if derivatives:
            report["all_derivative_output_manifest_hashes_verified"]=True
        put(folder+"/independent-final-acceptance.json",report)
        proof={"relpath":master,"sha256":ms,"production_plan_id":pid,"frames":frames,"fps":24,"size":[32,32],"cuts":cuts}
        post={"exports":[{"export_id":eid,"source":master,"source_sha256":ms}]}
        return proof,post,art,qp,folder

    def test_instrumental_remix_requires_bound_user_go_and_unchanged_picture(self):
        from ai_studio.web.reads.timeline import timeline_evidence
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proof, post, _, _, folder = self.fixture(root, mode="instrumental")
            base = root / folder
            mp = base / "creative-manifest.json"
            rp = base / "independent-final-acceptance.json"
            manifest, report = json.loads(mp.read_bytes()), json.loads(rp.read_bytes())
            track = json.loads((root / manifest["official_export"]).read_bytes())["soundtrack"]
            audio = base / "remix.m4a"
            audio.write_bytes(b"new mix")
            digest = hashlib.sha256(audio.read_bytes()).hexdigest()
            approval = dict(user_decision="GO", export_id=post["exports"][0]["export_id"],
                            timeline_id=H, baseline_sha256=proof["sha256"], baseline_audio_sha256=track["sha256"],
                            file_sha256=report["file_sha256"], audio_sha256=digest)
            report.update(audio_mode="instrumental", approved_audio_sha256=digest, video_exact_packet_equality=True)
            formal = {"plan_id": H, "status": "ready", "approval_status": "approved"}

            def observe(timeline=H, **changes):
                data = json.dumps({**approval, **changes}).encode()
                (base / "remix-approval.json").write_bytes(data)
                manifest["remix_approval_sha256"] = hashlib.sha256(data).hexdigest()
                mp.write_bytes(json.dumps(manifest).encode())
                report["manifest_sha256"] = hashlib.sha256(mp.read_bytes()).hexdigest()
                rp.write_bytes(json.dumps(report).encode())
                with patch("ai_studio.core.postprocess.evidence.export_record", return_value=proof):
                    view = delivery_view(root, formal, post, music={"status":"approved","selected":track},
                        music_timeline={"status":"approved","timeline":{"audio":track,"timeline_id":timeline}})
                return timeline_evidence({"kind":"mv","production":formal,"delivery":view})["delivery"]["formal_status"]

            self.assertEqual(observe(), "accepted")
            self.assertNotEqual(observe(timeline="b"*64), "accepted")
            for field in approval:
                with self.subTest(field=field):
                    self.assertNotEqual(observe(**{field: None}), "accepted")
            report["video_exact_packet_equality"] = False
            self.assertNotEqual(observe(), "accepted")
            report["video_exact_packet_equality"] = True
            audio.write_bytes(b"changed")
            self.assertNotEqual(observe(), "accepted")

    def test_independent_dynamic_coverage_and_audio_mode(self):
        from ai_studio.web.reads.timeline import timeline_evidence
        for count, derivatives, mode in ((2, 1, "instrumental"), (6, 0, "instrumental"), (6, 2, "instrumental"), (3, 1, "song"), (36, 17, "song")):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                proof, post, _, _, folder = self.fixture(root, count=count, mode=mode, derivatives=derivatives)
                path = root / folder / "independent-final-acceptance.json"
                report = json.loads(path.read_bytes())
                manifest = json.loads((root / folder / "creative-manifest.json").read_bytes())
                audio = json.loads((root / manifest["official_export"]).read_bytes())["soundtrack"]
                formal = {"plan_id": H, "status": "ready", "approval_status": "approved"}
                def observe(data, timeline_id=H):
                    path.write_bytes(json.dumps(data).encode())
                    with patch("ai_studio.core.postprocess.evidence.export_record", return_value=proof):
                        delivery = delivery_view(root, formal, post, music={"status":"approved","selected":audio},
                            music_timeline={"status":"approved","timeline":{"audio":audio,"timeline_id":timeline_id}})
                    return timeline_evidence({"kind":"mv","production":formal,"delivery":delivery})["delivery"]
                if count == 36:
                    for n, field in ((36,"source_order_and_frame_intervals"),(17,"derivative_output_manifest_hashes")):
                        report[f"all_{n}_{field}_verified"] = report.pop(f"all_{field}_verified")
                self.assertEqual(observe(report)["formal_status"], "accepted")
                self.assertEqual(observe(report, "f"*64)["formal_status"], "composed")
                if derivatives and count != 36:
                    changed = report | {"derivatives":[{"shot": count}] * derivatives}
                    self.assertEqual(observe(changed)["formal_status"], "composed")
                for bad in ({"shot_sample_compare":[]}, {"audio_exact_packet_equality":False},
                            {"approved_audio_sha256":"f"*64}, {"audio_mode":"unsupported"},
                            {"all_source_order_and_frame_intervals_verified":False},
                            {"all_derivative_output_manifest_hashes_verified":False},
                            {"derivatives":[{},{}]}, {"final_review":"pending"}):
                    self.assertEqual(observe(report | bad)["formal_status"], "composed", bad)

                if count == 2:
                    for field in ("selection", "end_frame"):
                        altered = json.loads(json.dumps(manifest))
                        altered["shots"][0][field] = altered["shots"][1][field]
                        payload = json.dumps(altered).encode()
                        (root / folder / "creative-manifest.json").write_bytes(payload)
                        rebound = report | {"manifest_sha256": hashlib.sha256(payload).hexdigest()}
                        self.assertEqual(observe(rebound)["formal_status"], "composed", field)

    def test_independent_requires_exact_local_media_and_source_proofs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);proof,post,art,qp,folder=self.fixture(root)
            with patch("ai_studio.core.postprocess.evidence.export_record",return_value=proof):
                result=delivery_view(root,{"plan_id":H},post)
                self.assertEqual(result["independent_status"],"verified")
                self.assertEqual(result["independent"][0]["path"],folder+"/renamed.mp4")
                self.assertTrue(result["independent"][0]["visual_qc_go"])
                for rel in (folder+"/renamed.mp4",folder+"/subtitle.srt",art["path"],qp,"output/music/approved.flac",folder+"/independent-final-acceptance.json"):
                    f=root/rel;old=f.read_bytes();f.write_bytes(b"altered")
                    blocked=delivery_view(root,{"plan_id":H},post)
                    self.assertEqual(blocked["independent_status"],"blocked",rel)
                    self.assertEqual(blocked["independent"],[])
                    self.assertTrue(blocked["formal_exports"][0]["verified"])
                    f.write_bytes(old)

    def test_unrelated_delivery_entries_do_not_spend_evidence_slots(self):
        from ai_studio.web.reads import paths
        for folder in paths.LOCAL_DELIVERY_DIRS:
            with self.subTest(folder=folder), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                proof, post, _, _, _ = self.fixture(root, folder=folder)
                local = root / folder
                for i in range(70):
                    (local / f"work-{i:02}.bak").touch()
                with patch("ai_studio.core.postprocess.evidence.export_record", return_value=proof):
                    result = delivery_view(root, {"plan_id": H}, post)
                    self.assertEqual(result["independent_status"], "verified", result["reason"])
                    self.assertEqual(result["independent"][0]["path"], folder + "/renamed.mp4")
                    evidence = folder + "/independent-final-acceptance.json"
                    old = dict(paths.local_delivery_observation(root))
                    self.assertIn(evidence, old)
                    (root / evidence).write_bytes(b"changed proof")
                    new = dict(paths.local_delivery_observation(root))
                    self.assertNotEqual(old[evidence], new[evidence])
                    changed = delivery_view(root, {"plan_id": H}, post)
                    self.assertEqual(changed["independent_status"], "blocked")

    def test_delivery_scan_limits_block_instead_of_accepting_partial_evidence(self):
        from ai_studio.web.reads import paths
        for count, suffix, reason in ((64, ".srt", "可核验条目"),
                                      (1024, ".bak", "扫描")):
            with self.subTest(count=count, suffix=suffix), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                proof, post, _, _, folder = self.fixture(root, folder="output/delivery")
                for i in range(count):
                    (root / folder / f"work-{i:04}{suffix}").touch()
                with patch("ai_studio.core.postprocess.evidence.export_record", return_value=proof):
                    result = delivery_view(root, {"plan_id": H}, post)
                self.assertEqual(result["independent_status"], "blocked")
                self.assertEqual(result["independent"], [])
                self.assertTrue(result["formal_exports"][0]["verified"])
                self.assertIn(reason, result["reason"])
                self.assertEqual(dict(paths.local_delivery_observation(root))[folder], "unavailable")

    def test_missing_report_never_becomes_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);proof,post,art,qp,folder=self.fixture(root)
            (root/folder/"independent-final-acceptance.json").unlink()
            with patch("ai_studio.core.postprocess.evidence.export_record",return_value=proof):
                r=delivery_view(root,{"plan_id":H},post)
            self.assertEqual(r["independent_status"],"blocked")
            self.assertEqual(r["independent"],[])

    def test_manifest_path_traversal_blocks_even_if_report_rebound(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);proof,post,art,qp,folder=self.fixture(root)
            mf=root/folder/"creative-manifest.json";report=root/folder/"independent-final-acceptance.json"
            m=json.loads(mf.read_bytes());m["shots"][0]["source_result"]["path"]="../outside.json"
            mf.write_text(json.dumps(m));a=json.loads(report.read_bytes())
            a["manifest_sha256"]=hashlib.sha256(mf.read_bytes()).hexdigest()
            report.write_text(json.dumps(a))
            with patch("ai_studio.core.postprocess.evidence.export_record",return_value=proof):
                result=delivery_view(root,{"plan_id":H},post)
            self.assertEqual(result["independent_status"],"blocked")

    def test_qc_counts_unique_shots_and_never_calls_old_history_current(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);proof,post,art,qp,_=self.fixture(root)
            current={"type":"production","stage":"video","plan_id":H,"shot_id":1,"status":"needs_human_qc","path":art["path"],
                     "sha256":art["sha256"],"attempt_id":"c"*32,"route_id":"e"*64,"job_id":"job1"}
            old={**current,"plan_id":"e"*64}
            formal={"plan_id":H,"status":"ready","approval_status":"approved","shots":[{"shot_id":1,"route_id":"e"*64,"visual_review_route":{
                        "route_id":"e"*64,"director_source":{"sha256":"e"*64},"timing":{"frames":24},"render_frames":24}},{"shot_id":2}]}
            with patch("ai_studio.core.postprocess.evidence.export_record",return_value=proof):
                d=delivery_view(root,formal,post)
            pr,_=progress_view(root,formal,[current,current,old],[{"shot_id":1},{"shot_id":2}],{"phase":"video"},d)
            self.assertEqual(pr["candidate_shots"],1);self.assertEqual(pr["go_shots"],1)
            self.assertEqual(pr["selected_shots"],1);self.assertEqual(pr["pending_shots"],1)

    def progress_fixture(self, root):
        proof, post, art, _, _ = self.fixture(root)
        pick = {"type":"production","stage":"video","plan_id":H,"shot_id":1,
                "status":"needs_human_qc","path":art["path"],"sha256":art["sha256"],
                "attempt_id":"c"*32,"route_id":"e"*64,"job_id":"job1"}
        shot = {"shot_id":1,"attempt_id":pick["attempt_id"],"route_id":"e"*64,
                "visual_review_route":{"route_id":"e"*64,"director_source":{"sha256":"e"*64},
                                       "timing":{"frames":24},"render_frames":24}}
        formal = {"plan_id":H,"status":"ready","approval_status":"approved","shots":[shot]}
        with patch("ai_studio.core.postprocess.evidence.export_record",return_value=proof):
            delivery = delivery_view(root,formal,post)
        return formal, shot, pick, delivery

    def test_new_attempt_does_not_inherit_old_unselected_go(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);formal,shot,pick,_=self.progress_fixture(root)
            new="0"*32
            for status in ("submitted", "failed"):
                with self.subTest(status=status):
                    shot["latest_attempt"]={"attempt_id":new,"status":status,"plan_id":H}
                    formal["unresolved_attempts"]=[
                        {"shot_id":1,"attempt_id":new,"plan_id":H,"current_plan":True,"status":status}
                    ] if status == "submitted" else []
                    p,_=progress_view(root,formal,[pick],[{"shot_id":1}],
                                      {"phase":"video"},{"formal_exports":[]})
                    self.assertEqual(p["go_shots"],0)
                    self.assertEqual(p["review_required_shots"],0)
                    self.assertEqual(p["inflight_shots"],int(status=="submitted"))
                    self.assertEqual(p["failed_shots"],int(status=="failed"))
                    self.assertEqual(p["pending_shots"],0)
                    self.assertEqual(p["shots"][0]["qc_status"],"pass")  # prior take remains viewable
                    self.assertFalse(p["shots"][0]["selected"])
                    self.assertFalse(p["shots"][0]["current"])

    def test_formally_selected_take_remains_go_even_with_new_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);formal,shot,pick,delivery=self.progress_fixture(root)
            shot["latest_attempt"]={"attempt_id":"0"*32,"status":"failed","plan_id":H}
            p,_=progress_view(root,formal,[pick],[{"shot_id":1}],{"phase":"video"},delivery)
            self.assertEqual((p["selected_shots"],p["go_shots"],p["failed_shots"]),(1,1,1))
            self.assertTrue(p["shots"][0]["selected"])
            self.assertTrue(p["shots"][0]["current"])

    def test_latest_rendered_attempt_requires_its_own_matching_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);formal,shot,pick,_=self.progress_fixture(root)
            new={**pick,"attempt_id":"0"*32}
            shot["latest_attempt"]={"attempt_id":new["attempt_id"],"status":"rendered","plan_id":H}
            p,_=progress_view(root,formal,[pick,new],[{"shot_id":1}],{"phase":"video"},{"formal_exports":[]})
            self.assertEqual((p["go_shots"],p["review_required_shots"]),(0,1))
            self.assertEqual([x["qc_status"] for x in p["shots"]],["pass","missing"])
            self.assertEqual([x["current"] for x in p["shots"]],[False,True])

    def test_absent_latest_is_legacy_but_malformed_latest_cannot_reuse_go(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);formal,shot,pick,_=self.progress_fixture(root)
            def read():
                return progress_view(root,formal,[pick],[{"shot_id":1}],{"phase":"video"},{"formal_exports":[]})[0]
            self.assertEqual(read()["go_shots"],1)
            for value in (None, "untrusted", {}, {"attempt_id":pick["attempt_id"],"status":"rendered","plan_id":"e"*64},
                          {"attempt_id":None,"status":"failed","plan_id":H}):
                with self.subTest(latest=value):
                    shot["latest_attempt"]=value
                    p=read()
                    self.assertEqual((p["go_shots"],p["failed_shots"]),(0,0))

    def test_final_covers_require_matching_pair_and_movie(self):
        from ai_studio.web.reads.model import open_media
        from ai_studio.web.reads.paths import ReadBoundary
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proof, post, _, _, folder = self.fixture(root)
            (root / "project.json").write_bytes(b'{"shots":[]}')
            base = root / folder
            digest = hashlib.sha256((base / "renamed.mp4").read_bytes()).hexdigest()
            covers = {}
            for name in ("cover-3x4.png", "cover-4x3.png"):
                data = b"\x89PNG\r\n\x1a\n" + name.encode()
                (base / name).write_bytes(data)
                covers[name] = hashlib.sha256(data).hexdigest()
            record = base / "short-covers.json"
            with patch("ai_studio.core.postprocess.evidence.export_record", return_value=proof), \
                    patch("ai_studio.core.postprocess.status", return_value=post):
                for movie in ("0"*64, digest):
                    record.write_bytes(json.dumps(dict(file_sha256=movie, covers=covers)).encode())
                    item = delivery_view(root, {}, post)["independent"][0]
                    self.assertEqual([c["name"] for c in item["covers"]], list(covers) if movie == digest else [])
                cover = item["covers"][0]
                with open_media(root, cover["path"], expected_sha256=cover["sha256"]) as (stream, _):
                    self.assertEqual(stream.read(), (root / cover["path"]).read_bytes())
                (base / "cover-4x3.png").write_bytes(b"changed")
                with self.assertRaises(ReadBoundary):
                    with open_media(root, cover["path"], expected_sha256=cover["sha256"]):
                        self.fail("Unbound cover pair")
                self.assertEqual(delivery_view(root, {}, post)["independent"][0]["covers"], [])

    def test_direct_independent_media_needs_verified_report_and_expected_sha(self):
        from ai_studio.web.reads.model import open_media
        from ai_studio.web.reads.paths import open_media_file, ReadBoundary
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);proof,post,art,qp,folder=self.fixture(root)
            rel=folder+"/renamed.mp4";data=(root/rel).read_bytes();digest=hashlib.sha256(data).hexdigest()
            (root/"project.json").write_text(json.dumps({"shots":[],"character_ref_image":rel}))
            with patch("ai_studio.core.postprocess.evidence.export_record",return_value=proof), patch("ai_studio.core.postprocess.status",return_value=post):
                with open_media(root,rel,expected_sha256=digest) as (stream,info):
                    self.assertEqual(stream.read(),data)
                with self.assertRaises(ReadBoundary):
                    with open_media(root,rel):pass
                with self.assertRaises(ReadBoundary):
                    with open_media_file(root,rel,{rel}):pass
                (root/folder/"independent-final-acceptance.json").unlink()
                with self.assertRaises(ReadBoundary):
                    with open_media(root,rel,expected_sha256=digest):pass

    def test_independent_http_media_requires_fresh_bound_sha(self):
        try:
            from fastapi.testclient import TestClient
            from ai_studio.web.app import create_app
        except (ImportError, RuntimeError):
            self.skipTest("optional HTTP dependency not installed")
        from ai_studio.web.reads.model import observation_revision
        from ai_studio.web.reads.paths import observe_media
        with tempfile.TemporaryDirectory() as tmp:
            projects=Path(tmp).resolve()/"projects";root=projects/"mv"/"test"
            root.mkdir(parents=True);proof,post,art,qp,folder=self.fixture(root)
            rel=folder+"/renamed.mp4";f=root/rel;raw=f.read_bytes()
            digest=hashlib.sha256(raw).hexdigest()
            # An authored path alone must not grant access to this private output namespace.
            (root/"project.json").write_text(json.dumps({"shots":[],"character_ref_image":folder+"/cover.jpg"}))
            (root/folder/"cover.jpg").write_bytes(b"\xff\xd8\xffunbound cover")
            with patch("ai_studio.core.postprocess.evidence.export_record",return_value=proof), \
                 patch("ai_studio.core.postprocess.status",return_value=post), \
                 TestClient(create_app(projects),base_url="http://127.0.0.1",client=("127.0.0.1",50001)) as client:
                params={"project":"mv/test","path":rel,"sha256":digest}
                get=client.get("/api/media",params=params)
                self.assertEqual(get.status_code,200,get.text[:100])
                self.assertEqual(get.content,raw);self.assertEqual(get.headers["cache-control"],"no-store")
                head=client.head("/api/media",params=params);self.assertEqual(head.status_code,200)
                self.assertEqual(int(head.headers["content-length"]),len(raw))
                rng=client.get("/api/media",params=params,headers={"Range":"bytes=4-7"})
                self.assertEqual(rng.status_code,206);self.assertEqual(rng.content,raw[4:8])
                self.assertNotEqual(client.get("/api/media",params={"project":"mv/test","path":rel}).status_code,200)
                self.assertNotEqual(client.get("/api/media",params={**params,"sha256":"f"*64}).status_code,200)
                self.assertNotEqual(client.get("/api/media",params={**params,"path":folder+"/../master.mp4"}).status_code,200)
                cover=folder+"/cover.jpg"; cover_sha=hashlib.sha256((root/cover).read_bytes()).hexdigest()
                self.assertNotEqual(client.get("/api/media",params={**params,"path":cover,"sha256":cover_sha}).status_code,200)
                snap=client.get("/api/project",params={"project":"mv/test"}).json()
                rev=snap["observation_revision"];self.assertEqual(rev,observation_revision(root))
                self.assertTrue(client.get("/api/project",params={"project":"mv/test","if_observed":rev}).json().get("unchanged"))
                old_media=observe_media(root,set())[2]
                report=root/folder/"independent-final-acceptance.json";before=report.read_bytes()
                report.write_bytes(b"changed proof")
                self.assertNotEqual(observe_media(root,set())[2],old_media)
                changed=client.get("/api/project",params={"project":"mv/test","if_observed":rev}).json()
                self.assertFalse(changed.get("unchanged",False))
                self.assertEqual(changed["delivery"]["independent_status"],"blocked")
                self.assertNotEqual(client.get("/api/media",params=params).status_code,200)
                report.write_bytes(before);f.write_bytes(b"\x00\x00\x00\x18ftypisomchanged")
                self.assertNotEqual(client.get("/api/media",params=params).status_code,200)
                f.write_bytes(raw);report.unlink()
                self.assertNotEqual(client.head("/api/media",params=params).status_code,200)

    def test_sidecar_size_and_total_read_budget(self):
        from ai_studio.web.reads import delivery
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);proof,post,art,qp,folder=self.fixture(root)
            manifest=root/folder/"creative-manifest.json";report=root/folder/"independent-final-acceptance.json"
            side=root/folder/"subtitle.srt"
            for size,budget in ((delivery.MAX_SIDECAR_BYTES+1,delivery.MAX_VERIFY_BYTES),(4<<20,3<<20)):
                side.write_bytes(b"a"*size)
                digest=hashlib.sha256(side.read_bytes()).hexdigest()
                m=json.loads(manifest.read_bytes());m["sidecars"]["subtitle.srt"]=digest
                manifest.write_text(json.dumps(m))
                a=json.loads(report.read_bytes());a["sidecars"]=m["sidecars"]
                a["manifest_sha256"]=hashlib.sha256(manifest.read_bytes()).hexdigest()
                report.write_text(json.dumps(a))
                with patch("ai_studio.core.postprocess.evidence.export_record",return_value=proof), patch.object(delivery,"MAX_VERIFY_BYTES",budget):
                    result=delivery_view(root,{"plan_id":H},post)
                self.assertEqual(result["independent_status"],"blocked")
                self.assertEqual(result["independent"],[])
                self.assertTrue(result["formal_exports"][0]["verified"])
                self.assertIn("预算",result["reason"])

    def test_blocked_current_plan_never_claims_selected(self):
        formal={"plan_id":H,"status":"blocked","approval_status":"approved","shots":[{"shot_id":1}]}
        with tempfile.TemporaryDirectory() as tmp:
            p,j=progress_view(Path(tmp),formal,[],[{"shot_id":1}],{"phase":"video"},{"formal_exports":[{"plan_id":H,"verified":True,"selected_shot_ids":[1]}]})
        self.assertEqual(p["proof_status"],"blocked")
        self.assertIsNone(p["selected_shots"])
        self.assertIsNone(p["go_shots"])

if __name__=="__main__":unittest.main()
