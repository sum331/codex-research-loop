"""Regression tests for mathematical method discovery and its real execution paths."""
import contextlib
import io
import importlib.util
import os
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
EXAMPLE = ROOT / "examples" / "correlated_channels"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(EXAMPLE))
import discovery_evaluation as ev
import install_project_skill
import mcp_server
import method_discovery as md
import replay


class MethodDiscoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.project = Path(folder.name).resolve()
        self.study = md.study_path(self.project, "s")
        self.judge = self.project / "judge"
        shutil.copytree(EXAMPLE, self.judge)
        self.protocol = self.judge / "protocol.json"

    def begin(self, maximum=2, trusted=True):
        return md.start(self.project, self.study, "How can two noisy channels estimate a common signal?",
                        "Unit response and mean variance ratio at most 0.4", maximum,
                        self.protocol if trusted else None)

    def reply(self, data):
        return md.submit(self.project, self.study, data, md.load_state(self.study)["revision"])

    def step(self):
        state = md.load_state(self.study)
        packet = md.next_task(self.study, state)
        if packet["action"] == "evaluate":
            return md.evaluate(self.project, self.study, state["revision"])
        return self.reply(replay.response(packet))

    def until(self, phase):
        for _ in range(30):
            state = md.load_state(self.study)
            if state["phase"] == phase:
                return state
            self.step()
        self.fail(f"Did not reach {phase}")

    def test_resume_scripted_search_and_held_out_measurements(self):
        self.begin()
        adapter = json.dumps([sys.executable, str(EXAMPLE / "replay.py")])
        self.assertEqual(md.drive(self.project, self.study, 3, adapter, 15)["paused_by"], "run_step_limit")
        final = md.drive(self.project, self.study, None, adapter, 15)
        self.assertEqual(final["phase"], "validated_for_protocol")
        state = md.load_state(self.study)
        first, second = state["trials"]
        self.assertEqual(second["parent"], first["id"])
        self.assertIn("diagnosis", first)
        self.assertEqual([x["phase"] for x in first["evidence"]], ["math", "development"])
        self.assertAlmostEqual(first["evidence"][-1]["metrics"]["mean_variance_ratio"]["candidate"], .5212093101703492)
        confirmation = second["evidence"][-1]
        self.assertAlmostEqual(confirmation["metrics"]["mean_variance_ratio"]["candidate"], .1978465859558768)
        self.assertEqual(confirmation["protocol_id"], state["protocol"]["id"])
        self.assertTrue((self.study / confirmation["artifacts"] / "judge" / "stdout.log").is_file())
        self.assertEqual(md.report(state)["accepted_trial"], second["id"])
        with self.assertRaises(ValueError):
            md.evaluate(self.project, self.study)

    def test_rejected_derivation_counts_toward_budget_without_executing(self):
        self.begin(1)
        self.until("review")
        state = self.reply({"decision": "revise", "reason": "Cross term omitted",
                            "boundary_case": "Perfect correlation", "independent_check": "Different derivative"})
        self.assertEqual(state["phase"], "budget_exhausted")
        self.assertFalse((self.study / "runs").exists())
        self.assertIsNone(md.report(state)["accepted_trial"])

    def test_stale_revision_and_duplicate_start_preserve_existing_study(self):
        s = self.begin()
        self.reply(replay.FRAME)
        with self.assertRaisesRegex(ValueError, "Stale"):
            md.submit(self.project, self.study, replay.FRAME, s["revision"])
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.begin()
        self.assertEqual(md.load_state(self.study)["phase"], "derive")
        with md.writer(self.study):
            with self.assertRaisesRegex(ValueError, "Another process"):
                self.reply({})

    def test_invalid_paths_and_metric_claims_fail_closed(self):
        for files in ({"../outside": "bad"}, {"x": "", "x/file": ""}, {"a\\b": ""}, {"x": "", "X": ""}):
            with self.assertRaises(ValueError):
                ev.write_bundle(self.project / "unused", files)
        rule = {"x": {"direction": "max", "target": 1, "min_gain": .2}}
        for payload in ({"passed": True}, {"candidate": {"x": True}}, {"candidate": {"x": 2}},
                        {"candidate": {"x": float("nan")}, "baseline": {"x": 0}}):
            with self.assertRaises(ValueError):
                ev.grade(payload, rule)
        self.assertFalse(ev.grade({"candidate": {"x": 1}, "baseline": {"x": .95}, "passed": True}, rule)["passed"])
        (self.judge / "confirmation.json").write_bytes((self.judge / "development.json").read_bytes())
        with self.assertRaisesRegex(ValueError, "distinct"):
            self.begin()

    def test_confirmation_failure_is_terminal(self):
        (self.judge / "confirmation.json").write_text('{"covariances":[[1,1,0]]}', encoding="utf-8")
        self.begin()
        state = self.until("confirmation_failed")
        self.assertIsNone(md.report(state)["accepted_trial"])
        self.assertEqual(state["trials"][-1]["evidence"][-1]["metrics"]["mean_variance_ratio"]["candidate"], 1)
        self.assertTrue(md.next_task(self.study, state)["stop"])

    def test_drift_detected_before_confirmation_is_spent(self):
        self.begin()
        s = self.until("confirmation")
        path = self.judge / "development.json"
        original = path.read_bytes()
        path.write_bytes(original + b" ")
        with self.assertRaisesRegex(ValueError, "changed"):
            md.evaluate(self.project, self.study)
        self.assertEqual(s["revision"], md.load_state(self.study)["revision"])
        path.write_bytes(original)
        self.assertEqual(self.step()["phase"], "validated_for_protocol")

    def test_interrupted_final_attempt_cannot_be_reused(self):
        self.begin()
        self.until("confirmation")
        with mock.patch.object(md, "measure", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.step()
        self.assertIn("running", md.load_state(self.study))
        s = self.step()
        self.assertEqual(s["phase"], "inconclusive")
        self.assertIsNone(md.report(s)["accepted_trial"])

    def test_evaluator_error_is_distinct_from_a_refutation(self):
        self.begin()
        self.until("development")
        with mock.patch.object(md, "measure", side_effect=OSError("missing instrument")):
            with self.assertRaisesRegex(ValueError, "evaluator error"):
                self.step()
        state = md.load_state(self.study)
        self.assertEqual(state["phase"], "development")
        self.assertNotIn("outcome", state["trials"][0])
        self.assertTrue(state["diagnostics"])
        self.assertEqual(self.step()["phase"], "diagnose")

    def test_new_protocol_runs_a_negative_control_before_candidate_search(self):
        self.begin(trusted=False)
        self.reply(replay.FRAME)
        files = {n: (self.judge / n).read_text(encoding="utf-8") for n in
                 ["protocol.json", "development.json", "confirmation.json", "judge.py"]}
        review = {"decision": "approve", "goal_alignment": "Exact decision loss", "baseline_check": "Matched",
                  "split_check": "Separate conditions", "failure_probe": "Equal weights must exceed 0.4"}
        self.reply({"files": files, "rationale": "Analytic ground truth for this closed synthetic problem."})
        packet = md.next_task(self.study, md.load_state(self.study))
        self.assertIn("judge.py", packet["files"])
        self.assertNotIn("confirmation.json", packet["files"])
        self.assertIn("confirmation.json", packet["confirmation_manifests"])
        self.reply(review)
        control = {"files": {"candidate.py": "import sys,json\nprint(json.dumps([[.5,.5] for v in json.load(sys.stdin)]))"},
                   "metric": "mean_variance_ratio", "expected_failure": "Equal weights give exactly 1 > 0.4"}
        self.reply(control)
        s = self.step()
        self.assertEqual(s["phase"], "derive")
        self.assertTrue(s["protocol_reviews"][-1]["calibration"]["discriminates"])
        self.assertEqual(s["trials"], [])
        self.assertNotIn("covariances", json.dumps(md.next_task(self.study, s)["archive"]))

    def test_broken_judge_is_sent_back_to_protocol_design(self):
        self.begin(trusted=False)
        self.reply(replay.FRAME)
        files = {n: (self.judge / n).read_text(encoding="utf-8") for n in
                 ["protocol.json", "development.json", "confirmation.json", "judge.py"]}
        files["judge.py"] = 'print(\'{"candidate":{"mean_variance_ratio":0,"max_bias_coefficient":0},"baseline":{"mean_variance_ratio":1}}\')'
        self.reply({"files": files, "rationale": "Fault injection"})
        self.reply({"decision": "approve", "goal_alignment": "Initial review",
                    "baseline_check": "Matched", "split_check": "Distinct", "failure_probe": "Equal weights"})
        self.reply({"files": {"candidate.py": "pass"}, "metric": "mean_variance_ratio",
                    "expected_failure": "Registered negative control"})
        s = self.step()
        self.assertEqual(s["phase"], "design_protocol")
        self.assertIsNone(s["protocol"])
        self.assertFalse(s["protocol_reviews"][-1]["calibration"]["discriminates"])

    def test_project_install_mcp_and_legacy_resume(self):
        skill = install_project_skill.install_project_skill(self.project)
        entry = skill / "scripts" / "research_loop.py"
        (self.project / "notes.md").write_text("目标保持无偏。", encoding="utf-8")
        result = subprocess.run([sys.executable, "-X", "utf8", str(entry), "--cwd", str(self.project),
                                 "discover", "start", "--study", "s", "--question", "通道", "--goal", "无偏",
                                 "--context", "notes.md"], text=True, encoding="utf-8", capture_output=True, check=True)
        revision = json.loads(result.stdout)["revision"]
        options = {"cwd": str(self.project), "study": "s"}
        answer = mcp_server.call_tool("research_method_discovery", {**options, "action": "next"})
        task = json.loads(answer["content"][0]["text"])
        self.assertEqual(task["context"][0]["text"], "目标保持无偏。")
        answer = mcp_server.call_tool("research_method_discovery", {**options, "action": "submit",
                                      "revision": revision, "response": replay.FRAME})
        self.assertFalse(answer["isError"], answer)
        before = (self.study / "state.json").read_bytes()
        summary = subprocess.check_output([sys.executable, "-X", "utf8", str(entry), "--cwd",
                                           str(self.project), "resume", "--read-only"], encoding="utf-8")
        self.assertIn("discover next --study s", summary)
        self.assertIn("通道", summary)
        self.assertEqual(before, (self.study / "state.json").read_bytes())
        self.assertFalse((self.project / ".research-loop" / "passport.json").exists())

    def test_confirmation_reserve_masks_feedback_and_consumes_new_panel(self):
        original = (self.judge / "confirmation.json").read_bytes()
        (self.judge / "reserve.json").write_bytes(original)
        (self.judge / "confirmation.json").write_text('{"covariances":[[1,1,0]]}', encoding="utf-8")
        spec = ev.read_object(self.protocol)
        spec["confirmation_reserve"] = ["reserve.json"]
        self.protocol.write_text(json.dumps(spec), encoding="utf-8")
        self.begin(3)
        self.until("confirmation")
        s = self.step()
        self.assertEqual(s["phase"], "diagnose")
        exposed = md.next_task(self.study, s)["observed"][-1]
        self.assertEqual(exposed["phase"], "confirmation")
        self.assertNotIn("observations", exposed)
        self.assertNotIn("metrics", exposed)
        self.reply({"mismatch": "Confirmation rejected", "cause": "Development may be unrepresentative",
                    "competing_cause": "Numerical instability", "discriminating_evidence": "Use development sensitivity checks",
                    "next_change": "Try the same constrained optimum in a centered expression",
                    "revised_frame": dict(replay.FRAME, objective="Stable constrained variance minimization")})
        s = md.load_state(self.study)
        proposal = replay.response(md.next_task(self.study, s))
        proposal.update(route="centered contrast", derivation=["Set t=w1-1/2 and minimize quadratic in t."],
                        method="Compute the centered contrast correction.")
        self.reply(proposal)
        self.step()
        self.reply({"correspondence": "Centered stationarity equation.", "files": {"candidate.py":
            "import sys,json\npairs=[]\nfor v,u,c in json.load(sys.stdin):\n    t=(u-v)/(2*(v+u-2*c))\n    pairs.append([.5+t,.5-t])\nprint(json.dumps(pairs))"}})
        s = self.until("validated_for_protocol")
        self.assertEqual(s["confirmations_used"], 2)
        self.assertEqual(s["trials"][-1]["frame_revision"], 2)
        self.assertNotEqual(s["trials"][1]["evidence"][-1]["panel_sha256"], s["trials"][2]["evidence"][-1]["panel_sha256"])

    def test_driver_requests_correction_for_malformed_answer(self):
        self.begin()
        with mock.patch.object(md, "model_response", side_effect=[{"bad": "fields"}, replay.FRAME]) as driver:
            result = md.drive(self.project, self.study, 1, '["placeholder"]', 10)
        self.assertEqual(result["phase"], "derive")
        self.assertEqual(driver.call_count, 2)
        self.assertIn("objects", driver.call_args.args[0]["correction"])

    def test_project_upgrade_preserves_prior_skill_contents(self):
        path = install_project_skill.install_project_skill(self.project)
        (path / "local-notes.txt").write_text("user note", encoding="utf-8")
        install_project_skill.install_project_skill(self.project, upgrade=True)
        backups = list((self.project / ".agents" / "research-loop-backups").iterdir())
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "local-notes.txt").read_text(), "user note")
        self.assertTrue((path / "scripts" / "method_discovery.py").is_file())

    def test_portable_router_uses_only_current_or_configured_projects(self):
        path = ROOT / "portable/plugins/prompt-submit-skill-router/scripts/user_prompt_submit_router.py"
        spec = importlib.util.spec_from_file_location("test_router", path)
        router = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {spec.name: router}):
            spec.loader.exec_module(router)
        with mock.patch.dict(os.environ, clear=True):
            self.assertEqual(router.roots_from_payload({"cwd": str(self.project)}),
                             [self.project, Path.cwd().resolve()])
            os.environ["CODEX_RESEARCH_LOOP_PROJECT"] = str(self.judge)
            self.assertEqual(router.roots_from_payload({})[-1], self.judge.resolve())

    def test_real_missing_data_can_block_and_resume(self):
        self.begin(trusted=False)
        self.reply(replay.FRAME)
        s = self.reply({"blocker": "No observations", "evidence": "Manifest empty", "needed": "Data release"})
        self.assertEqual(s["phase"], "blocked")
        args = type("Args", (), dict(cwd=str(self.project), study="s", action="unblock",
                                    revision=s["revision"], resolution="Release manifest now in data/"))()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(md.command(args), 0)
        state = md.load_state(self.study)
        self.assertEqual(state["phase"], "design_protocol")
        self.assertIn("Release manifest", md.next_task(self.study, state)["context"][-1]["text"])
