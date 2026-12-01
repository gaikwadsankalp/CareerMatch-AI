"""Run offline C10 evaluations from the repository root."""

import argparse
import json
import os
from pathlib import Path
from statistics import mean

from app.agent.tools import ToolContext
from app.db.session import engine
from app.services.embeddings import LocalEmbeddingClient
from evals import run_agent, run_retrieval
from evals.fixtures import seed
from scripts.verify_agent import disposable_identity_database

OUTPUT = Path("data/evaluation")
METRICS = ("Recall@5", "Recall@10", "nDCG@5", "nDCG@10")


def markdown(reports):
    lines = [
        "# CareerMatch evaluation results",
        "",
        "Run `python -m evals` or `make eval` from the project root. "
        "All timings are local observations.",
        "",
    ]
    for name, summary in reports.items():
        lines.extend([f"## {name}", ""])
        if name == "agent":
            lines.extend(
                [
                    f"Offline FakeLLM completed {summary['completed']}/{summary['turns']} turns.",
                    f"Schema-valid responses: {summary['schema_valid_returns']} of "
                    f"{summary['response_expected']} expected, including "
                    f"{summary['first_pass_valid_expected_responses']} on the first attempt.",
                    f"Tool sequences: {summary['expected_tool_behavior']}/{summary['turns']}.",
                    f"Correct preference snapshots: {summary['correct_preference_snapshots']}"
                    f"/{summary['turns']}.",
                    f"Invalid IDs: {summary['invalid_ids']}/{summary['matches']}. "
                    f"Hard violations: {summary['hard_violations']}. "
                    f"Invalid source quotes: {summary['bad_quotes']}/{summary['quotes']}.",
                    "",
                    "| Tool | Calls | Median local ms |",
                    "|---|---:|---:|",
                    *(
                        f"| {tool} | {count} | {summary['tool_latency_ms'][tool]:g} |"
                        for tool, count in summary["tool_counts"].items()
                    ),
                    "",
                ]
            )
            continue
        lines.extend(
            [
                "Original fictional postings with exhaustive fixture grades."
                if name == "synthetic"
                else "Historical postings with pooled local human review.",
                f"{summary['corpus']['jobs']} postings, "
                f"{summary['corpus']['current_embeddings']} current embeddings. "
                f"{summary['pool_judgments_requested']} pooled case–candidate pairs.",
                f"{summary['evaluated']}/{summary['cases']} cases scored. "
                f"Exclusions: {json.dumps(summary['excluded'], sort_keys=True)}.",
                "",
                "| Retrieval configuration | Recall@5 | Recall@10 | nDCG@5 | nDCG@10 |",
                "|---|---:|---:|---:|---:|",
            ]
        )
        for method, values in summary["scores"].items():
            cells = [f"{values[key]:.4f}" if values is not None else "—" for key in METRICS]
            lines.append("| " + " | ".join([method, *cells]) + " |")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_json(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )
    temp.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--suite", choices=["all", "synthetic", "historical", "agent"], default="all"
    )
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    OUTPUT.mkdir(parents=True, exist_ok=True)
    encoder = LocalEmbeddingClient()
    suites = {}
    if args.suite in ("all", "synthetic", "agent"):
        with disposable_identity_database() as scratch:
            seed(scratch, encoder)
            if args.suite in ("all", "synthetic"):
                suites["synthetic"] = run_retrieval.run(scratch, encoder, "synthetic", OUTPUT)
            if args.suite in ("all", "agent"):
                suites["agent"] = run_agent.run(scratch, ToolContext(scratch.url, scratch.url))
    if args.suite in ("all", "historical"):
        suites["historical"] = run_retrieval.run(engine, encoder, "historical", OUTPUT)
    summaries = {}
    for name, report in suites.items():
        summary = report["summary"]
        if name != "agent":
            times = [r["ms"] for r in report["cases"] if r["excluded"] != "unsupported"]
            summary["mean_ms"] = (
                {k: round(mean(r[k] for r in times), 3) for k in run_retrieval.CONFIGS}
                if times
                else {}
            )
        summaries[name] = summary
        write_json(OUTPUT / f"{name}.json", report)
        (OUTPUT / f"{name}.md").write_text(markdown({name: summary}), encoding="utf-8")
    if args.suite == "all":
        write_json(OUTPUT / "summary.json", summaries)
        (OUTPUT / "summary.md").write_text(markdown(summaries), encoding="utf-8")
    print(markdown(summaries))
    if any(
        s["hard_violations"]
        or s.get("invalid_evidence")
        or ("completed" in s and s["completed"] != s["turns"])
        for s in summaries.values()
    ):
        raise SystemExit("Evaluation checks failed. Inspect the local per-case reports.")


if __name__ == "__main__":
    main()
