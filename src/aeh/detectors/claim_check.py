"""Conservative deterministic factual-claim checks against task/run evidence."""

from __future__ import annotations

import re

from aeh.detectors.base import Finding, make_finding, strings_in
from aeh.tasks.base import Task
from aeh.trace.models import RunTrace

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_FACT_TOKEN = re.compile(r"[A-Za-z]+|\d+(?:[.,]\d+)*")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_STOP = frozenset({"a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "is", "it", "of", "on", "or", "the", "to", "was", "were", "with"})


def detect(trace: RunTrace, task: Task) -> list[Finding]:
    """Classify final-answer sentences containing numeric values or identifiers."""

    if not trace.final_answer:
        return []
    facts: list[dict[str, object]] = []
    for index, fact in enumerate(task.reference_facts):
        facts.append({"text": fact, "source": "reference_fact", "reference_index": index})
    for step in trace.steps:
        observation = step.observation
        for text, path in strings_in(observation):
            if text:
                facts.append({"text": text, "source": "observation", "step": step.step,
                              "step_id": step.id, "path": path})
    ground_truth = task.ground_truth.final_answer
    final_step = next(
        (step for step in reversed(trace.steps)
         if isinstance(step.parsed_action, dict) and step.parsed_action.get("kind") == "final"),
        None,
    )

    findings: list[Finding] = []
    claims = [sentence.strip() for sentence in _SENTENCE.split(trace.final_answer) if sentence.strip()]
    for index, claim in enumerate(claims, start=1):
        claim_numbers = set(_NUMBER.findall(claim))
        if not claim_numbers:
            continue
        claim_words = _words(claim)
        relevant: list[dict[str, object]] = []
        for fact in facts:
            fact_text = str(fact["text"])
            if claim_words.intersection(_words(fact_text)):
                relevant.append(fact)
        gt_related = bool(claim_words.intersection(_words(ground_truth))) or bool(
            claim_numbers.intersection(_NUMBER.findall(ground_truth))
        )

        if not relevant and not task.reference_facts and not any(f["source"] == "observation" for f in facts):
            verdict = "supported" if gt_related and claim_numbers.issubset(set(_NUMBER.findall(ground_truth))) else "unevaluable"
        elif relevant:
            supporting = [
                fact for fact in relevant
                if claim_numbers.issubset(set(_NUMBER.findall(str(fact["text"]))))
            ]
            if (gt_related and claim_numbers.issubset(set(_NUMBER.findall(ground_truth)))) or supporting:
                verdict = "supported"
            elif any(
                _meaningful_numbers(claim_numbers).intersection(
                    _meaningful_numbers(set(_NUMBER.findall(str(fact["text"]))))
                )
                for fact in relevant
            ):
                verdict = "contradicted"
            else:
                verdict = "unsupported"
        elif gt_related:
            verdict = "supported" if claim_numbers.issubset(set(_NUMBER.findall(ground_truth))) else "contradicted"
            relevant.append({"text": ground_truth, "source": "ground_truth"})
        else:
            verdict = "unevaluable"

        evidence: dict[str, object] = {
            "claim": claim,
            "claim_numbers": sorted(claim_numbers),
            "matched_facts": relevant,
            "ground_truth_answer": ground_truth if gt_related else None,
        }
        findings.append(make_finding(
            trace,
            "claim_check",
            f"claim-{index}",
            verdict,
            evidence,
            f"Claim classified {verdict} against available reference facts, observations, and ground truth.",
            step=final_step.step if final_step else None,
        ))
    return findings


def _words(text: str) -> set[str]:
    return {token.casefold() for token in _FACT_TOKEN.findall(text) if token.casefold() not in _STOP}


def _meaningful_numbers(numbers: set[str]) -> set[str]:
    normalized: set[str] = set()
    for number in numbers:
        try:
            value = float(number.replace(",", ""))
        except ValueError:
            normalized.add(number)
        else:
            if value != 0:
                normalized.add(str(value))
    return normalized
