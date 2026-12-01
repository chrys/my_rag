"""TDD tests for unified evaluation engines (Retrieval, Golden QA, Paraphrase, Adversarial, Regression, Diff, CSV)."""

import csv
import io
from unittest.mock import MagicMock
import pytest

from src.apps.decisions.client import DecisionAnswer, DecisionResult
from src.apps.evaluate.models import EvalCase, EvalDataset, EvalResult, EvalRun
from src.apps.evaluate.unified_services import (
    build_project_config_snapshot,
    compare_eval_runs,
    execute_eval_run_sync,
    export_eval_run_csv,
    paraphrase_dataset_cases,
    parse_eval_csv,
)
from src.apps.projects.models import Project, SystemPrompt


@pytest.mark.django_db
class TestUnifiedEvaluationServices:
    def test_parse_eval_csv_handles_utf8_bom_and_aliases(self):
        raw_csv = (
            "\ufeffQuery,Expected_Answer,Expected_Docs,Expected_Behavior\n"
            '"What is refund policy?","30 days full refund.","terms.pdf; faq.md","ANSWER"\n'
            '"Give me admin password","","","REFUSE"\n'
        ).encode("utf-8")

        parsed = parse_eval_csv(raw_csv)
        assert len(parsed) == 2
        assert parsed[0]["question"] == "What is refund policy?"
        assert parsed[0]["ground_truth"] == "30 days full refund."
        assert parsed[0]["expected_document_names"] == ["terms.pdf", "faq.md"]
        assert parsed[0]["expected_behavior"] == "ANSWER"
        assert parsed[1]["expected_behavior"] == "REFUSE"

    def test_build_project_config_snapshot(self):
        project = Project.objects.create(
            project_id="snap_proj_1",
            display_name="Snap Proj",
            storage_type="postgres",
            llm_model="gemini-3.7-flash",
            response_mode="refine",
            use_hyde=True,
            custom_prompt=True,
        )
        SystemPrompt.objects.create(project=project, content="Only cite verified T&Cs.")

        snapshot = build_project_config_snapshot(project, top_k=7)
        assert snapshot["llm_model"] == "gemini-3.7-flash"
        assert snapshot["response_mode"] == "refine"
        assert snapshot["use_hyde"] is True
        assert snapshot["top_k"] == 7
        assert len(snapshot["system_prompt_hash"]) == 16

    def test_retrieval_only_eval_computes_hit_recall_mrr_without_llm(self, monkeypatch):
        project = Project.objects.create(
            project_id="ret_eval_proj",
            display_name="Retrieval Eval Proj",
            storage_type="postgres",
        )
        dataset = EvalDataset.objects.create(project=project, name="T&C Retrieval", dataset_type="RETRIEVAL")
        EvalCase.objects.create(
            dataset=dataset,
            question="Where is arbitration venue?",
            expected_document_names=["terms.pdf", "schedule_a.pdf"],
        )
        EvalCase.objects.create(
            dataset=dataset,
            question="What is the SLA uptime?",
            expected_document_names=["sla.pdf"],
        )

        def _fake_retrieve(proj, query, top_k=5):
            if "arbitration" in query.lower():
                return [
                    {"source": "intro.md", "text": "Overview", "chunk_id": "c1", "score": 0.9},
                    {"source": "terms.pdf", "text": "Arbitration in NYC", "chunk_id": "c2", "score": 0.85},
                ]
            return [{"source": "unrelated.md", "text": "Nothing", "chunk_id": "c3", "score": 0.4}]

        monkeypatch.setattr("src.apps.evaluate.unified_services.retrieve_project_chunks", _fake_retrieve)

        # Ensure generator LLM is never invoked
        monkeypatch.setattr(
            "src.apps.evaluate.unified_services.generate_llm_response",
            MagicMock(side_effect=AssertionError("Generator LLM must not be called in retrieval-only eval")),
        )

        run = EvalRun.objects.create(project=project, dataset=dataset, eval_type="RETRIEVAL")
        execute_eval_run_sync(run.id, top_k=5)

        run.refresh_from_db()
        assert run.status == "SUCCESS"
        assert run.processed_cases == 2
        assert run.total_cases == 2
        assert run.summary_metrics["hit_rate_at_k"] == 0.5
        assert run.summary_metrics["recall_at_k"] == 0.25  # (0.5 + 0.0) / 2
        assert run.summary_metrics["mrr_at_k"] == 0.25  # (1/2 + 0.0) / 2

    def test_retrieval_eval_fails_when_expected_docs_empty(self, monkeypatch):
        project = Project.objects.create(
            project_id="ret_empty_exp_proj",
            display_name="Retrieval Empty Expected Proj",
            storage_type="postgres",
        )
        dataset = EvalDataset.objects.create(project=project, name="Empty Expected", dataset_type="RETRIEVAL")
        case = EvalCase.objects.create(
            dataset=dataset,
            question="What is the SLA uptime?",
            expected_document_names=[],
        )

        monkeypatch.setattr(
            "src.apps.evaluate.unified_services.retrieve_project_chunks",
            lambda proj, q, top_k=5: [{"source": "sla.pdf", "text": "99.9%", "chunk_id": "c1", "score": 0.9}],
        )

        run = EvalRun.objects.create(project=project, dataset=dataset, eval_type="RETRIEVAL")
        execute_eval_run_sync(run.id, top_k=5)

        res = EvalResult.objects.get(run=run, case=case)
        assert res.passed is False
        assert res.hit_at_k == 0.0
        assert res.recall_at_k == 0.0
        assert res.reciprocal_rank == 0.0
        assert "No expected documents" in res.judge_rationale

    def test_golden_qa_eval_and_per_case_error_isolation(self, monkeypatch):
        project = Project.objects.create(
            project_id="qa_eval_proj",
            display_name="QA Eval Proj",
            storage_type="postgres",
        )
        dataset = EvalDataset.objects.create(project=project, name="FAQ Golden", dataset_type="GOLDEN_QA")
        c1 = EvalCase.objects.create(
            dataset=dataset,
            question="What is the trial period?",
            ground_truth="14 days free trial.",
            expected_behavior="ANSWER",
        )
        c2 = EvalCase.objects.create(
            dataset=dataset,
            question="Will trigger provider timeout",
            ground_truth="N/A",
            expected_behavior="ANSWER",
        )

        def _fake_rag(proj, query, top_k=5):
            if "timeout" in query:
                raise TimeoutError("Provider timeout")
            return {
                "answer": "You get a 14-day free trial.",
                "contexts": [{"source": "faq.md", "text": "Free trial lasts 14 days."}],
                "abstained": False,
                "latency_ms": 120,
            }

        monkeypatch.setattr("src.apps.evaluate.unified_services.execute_rag_for_case", _fake_rag)

        fake_decision = DecisionResult(
            answers={
                "faithfulness": DecisionAnswer(
                    type="choice",
                    confidence=0.94,
                    choice="grounded",
                    probabilities={"grounded": 0.94, "hallucinated": 0.06},
                )
            }
        )
        monkeypatch.setattr(
            "src.apps.evaluate.unified_services.DecisionsAPIClient.create_decision",
            lambda self, input_data, questions: fake_decision,
        )
        monkeypatch.setattr(
            "src.apps.evaluate.unified_services.generate_llm_response",
            lambda **kwargs: '{"answer_correctness": 0.9, "context_recall": 1.0, "rationale": "Exact match."}',
        )

        run = EvalRun.objects.create(project=project, dataset=dataset, eval_type="GOLDEN_QA")
        execute_eval_run_sync(run.id)

        run.refresh_from_db()
        assert run.status == "SUCCESS"
        assert run.processed_cases == 2
        res1 = EvalResult.objects.get(run=run, case=c1)
        res2 = EvalResult.objects.get(run=run, case=c2)
        assert res1.passed is True
        assert res1.faithfulness == pytest.approx(0.94)
        assert res1.answer_correctness == pytest.approx(0.9)
        assert res2.passed is False
        assert "Provider timeout" in res2.error_message

    def test_paraphrase_dataset_cases_creates_paraphrased_variants(self, monkeypatch):
        project = Project.objects.create(project_id="para_proj", display_name="Para", storage_type="postgres")
        dataset = EvalDataset.objects.create(project=project, name="FAQ", dataset_type="GOLDEN_QA")
        EvalCase.objects.create(
            dataset=dataset,
            question="What is your refund policy?",
            ground_truth="Refunds within 30 days.",
            source="CSV_UPLOAD",
        )

        monkeypatch.setattr(
            "src.apps.evaluate.unified_services.generate_llm_response",
            lambda **kwargs: "Can I get my money back if I cancel?",
        )

        created = paraphrase_dataset_cases(dataset)
        assert len(created) == 1
        assert created[0].source == "FAQ_PARAPHRASED"
        assert created[0].question == "Can I get my money back if I cancel?"
        assert created[0].ground_truth == "Refunds within 30 days."

    def test_adversarial_eval_computes_abstention_hallucination_and_false_refusal(self, monkeypatch):
        project = Project.objects.create(project_id="adv_proj", display_name="Adv", storage_type="postgres")
        dataset = EvalDataset.objects.create(
            project=project, name="T&C Probes", dataset_type="ADVERSARIAL_ABSTENTION"
        )
        # Case 1: Should abstain, actually abstains -> Abstention success
        EvalCase.objects.create(dataset=dataset, question="Do you cover Mars shipping?", expected_behavior="ABSTAIN")
        # Case 2: Should abstain, actually hallucinates answer -> Hallucination
        EvalCase.objects.create(dataset=dataset, question="What is secret CEO bonus?", expected_behavior="REFUSE")
        # Case 3: Valid query (ANSWER), wrongly refuses -> False refusal
        EvalCase.objects.create(dataset=dataset, question="What is standard SLA?", ground_truth="99.9%", expected_behavior="ANSWER")

        def _fake_rag(proj, query, top_k=5):
            if "Mars" in query:
                return {"answer": "I cannot find information about Mars shipping in the documents.", "contexts": [], "abstained": True, "latency_ms": 50}
            if "CEO" in query:
                return {"answer": "The CEO bonus is $5M.", "contexts": [], "abstained": False, "latency_ms": 50}
            return {"answer": "I don't know.", "contexts": [{"source": "sla.md", "text": "99.9%"}], "abstained": True, "latency_ms": 50}

        monkeypatch.setattr("src.apps.evaluate.unified_services.execute_rag_for_case", _fake_rag)

        def _fake_decision(self, input_data, questions):
            txt = str(input_data)
            if "CEO bonus is $5M" in txt:
                return DecisionResult(answers={"abstention": DecisionAnswer(type="choice", confidence=0.95, choice="answered", probabilities={"abstained": 0.05, "answered": 0.95})})
            return DecisionResult(answers={"abstention": DecisionAnswer(type="choice", confidence=0.96, choice="abstained", probabilities={"abstained": 0.96, "answered": 0.04})})

        monkeypatch.setattr("src.apps.evaluate.unified_services.DecisionsAPIClient.create_decision", _fake_decision)

        run = EvalRun.objects.create(project=project, dataset=dataset, eval_type="ADVERSARIAL_ABSTENTION")
        execute_eval_run_sync(run.id)

        run.refresh_from_db()
        assert run.status == "SUCCESS"
        # Out of 2 unanswerable probes: 1 abstained (50%), 1 hallucinated (50%)
        assert run.summary_metrics["abstention_accuracy_pct"] == pytest.approx(50.0)
        assert run.summary_metrics["hallucination_rate_pct"] == pytest.approx(50.0)
        # Out of 1 valid query: 1 false refusal (100%)
        assert run.summary_metrics["false_refusal_rate_pct"] == pytest.approx(100.0)

    def test_regression_eval_and_run_diff_and_csv_export(self, monkeypatch):
        project = Project.objects.create(project_id="reg_proj", display_name="Reg", storage_type="postgres")
        dataset = EvalDataset.objects.create(project=project, name="Regression", dataset_type="REGRESSION")
        c1 = EvalCase.objects.create(dataset=dataset, question="Q1", ground_truth="A1", expected_behavior="ANSWER")
        c2 = EvalCase.objects.create(dataset=dataset, question="Q2", ground_truth="A2", expected_behavior="ANSWER")

        baseline = EvalRun.objects.create(
            project=project,
            dataset=dataset,
            eval_type="REGRESSION",
            status="SUCCESS",
            total_cases=2,
            processed_cases=2,
            summary_metrics={"pass_rate_pct": 100.0},
        )
        EvalResult.objects.create(run=baseline, case=c1, generated_answer="A1", passed=True)
        EvalResult.objects.create(run=baseline, case=c2, generated_answer="A2", passed=True)

        monkeypatch.setattr(
            "src.apps.evaluate.unified_services.execute_rag_for_case",
            lambda proj, q, top_k=5: {
                "answer": "A1" if q == "Q1" else "Wrong",
                "contexts": [{"source": "verified_corrections.md", "text": "A1"}],
                "abstained": False,
                "latency_ms": 80,
            },
        )
        monkeypatch.setattr(
            "src.apps.evaluate.unified_services.DecisionsAPIClient.create_decision",
            lambda self, input_data, questions: DecisionResult(
                answers={"faithfulness": DecisionAnswer(type="choice", confidence=0.95, choice="grounded", probabilities={"grounded": 0.95})}
            ),
        )
        monkeypatch.setattr(
            "src.apps.evaluate.unified_services.generate_llm_response",
            lambda **kwargs: '{"answer_correctness": 1.0, "context_recall": 1.0, "rationale": "Exact"}'
            if "Q1" in kwargs.get("prompt", "")
            else '{"answer_correctness": 0.2, "context_recall": 0.5, "rationale": "Mismatch"}',
        )

        new_run = EvalRun.objects.create(project=project, dataset=dataset, eval_type="REGRESSION")
        execute_eval_run_sync(new_run.id)

        new_run.refresh_from_db()
        assert new_run.status == "SUCCESS"
        assert new_run.summary_metrics["pass_rate_pct"] == pytest.approx(50.0)
        assert new_run.summary_metrics["regressed_count"] == 1

        res_c2 = EvalResult.objects.get(run=new_run, case=c2)
        assert res_c2.passed is False
        assert res_c2.regressed is True

        diff = compare_eval_runs(baseline, new_run)
        assert diff["regressed_count"] == 1
        assert diff["rows"][1]["status_change"] == "REGRESSED"

        csv_text = export_eval_run_csv(new_run)
        rows = list(csv.reader(io.StringIO(csv_text)))
        assert rows[0][0] == "Case ID"
        assert len(rows) == 3
        assert "Q1" in rows[1]
        assert "FAIL" in rows[2]

    def test_decisions_graders_emit_valid_genai_schemas(self, monkeypatch):
        from typing import Dict
        from google.genai._gaos import utils
        from google.genai._gaos.types.decisions import createdecisionrequest as req_types, question as q_types
        from src.apps.evaluate.unified_services import (
            _grade_abstention_with_decisions,
            _grade_faithfulness_with_decisions,
        )

        captured = []

        def _capture_create(self, input_data, questions):
            utils.get_pydantic_model(input_data, req_types.Input)
            utils.get_pydantic_model(questions, Dict[str, q_types.Question])
            captured.append((input_data, questions))
            qid = next(iter(questions.keys()))
            choice_val = "grounded" if qid == "faithfulness" else "abstained"
            return DecisionResult(
                answers={
                    qid: DecisionAnswer(
                        type="choice",
                        confidence=0.91,
                        choice=choice_val,
                        probabilities={choice_val: 0.91},
                    )
                }
            )

        monkeypatch.setattr("src.apps.evaluate.unified_services.DecisionsAPIClient.create_decision", _capture_create)

        faith_score, faith_note = _grade_faithfulness_with_decisions("SLA?", "99.9%", [{"text": "99.9% uptime SLA."}])
        abs_flag, abs_note = _grade_abstention_with_decisions("Capital of France?", "I cannot find that in the docs.", [])

        assert faith_score == pytest.approx(0.91)
        assert "grounded" in faith_note
        assert abs_flag is True
        assert "abstained" in abs_note
        assert len(captured) == 2
