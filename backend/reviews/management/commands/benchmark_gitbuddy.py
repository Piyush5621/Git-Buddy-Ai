"""Django management command to run Phase 5A benchmarks and generate reports."""
import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.test.utils import setup_databases, teardown_databases

from reviews.evaluation.dataset import load_test_cases
from reviews.evaluation.runner import execute_benchmarks, write_benchmark_reports


class Command(BaseCommand):
    help = "Run GitBuddy AI Phase 5A evaluation and benchmark suite."

    def add_arguments(self, parser):
        parser.add_argument(
            "--cases",
            nargs="*",
            default=None,
            help="Optional list of test case IDs (e.g. TC01 TC06). Defaults to all 10 cases.",
        )
        parser.add_argument(
            "--runs",
            type=int,
            default=3,
            help="Number of local retrieval benchmark runs per test case (default: 3).",
        )
        parser.add_argument(
            "--live-gemini",
            action="store_true",
            help="Explicitly enable live Gemini API evaluation (Approach A vs Approach B).",
        )
        parser.add_argument(
            "--skip-indexing",
            action="store_true",
            help="Skip the ~100-file incremental indexing benchmark.",
        )
        parser.add_argument(
            "--skip-retrieval",
            action="store_true",
            help="Skip the retrieval quality and prompt size benchmark.",
        )
        parser.add_argument(
            "--output-dir",
            default=str(Path(settings.BASE_DIR).parent / "docs" / "benchmarks"),
            help="Directory to write benchmark_report.md and benchmark_report.json.",
        )

    def handle(self, *args, **options):
        cases = load_test_cases(options["cases"])
        live_gemini = bool(options["live_gemini"])
        if live_gemini:
            planned = len(cases) * 2
            self.stdout.write(
                f"Live Gemini evaluation enabled: planning {planned} Gemini requests "
                f"({len(cases)} Diff-only + {len(cases)} Structural RAG)."
            )
            if not os.getenv("GEMINI_API_KEY", "").strip():
                self.stdout.write(
                    self.style.WARNING(
                        "GEMINI_API_KEY is not configured; live Gemini evaluation will be skipped."
                    )
                )
        else:
            self.stdout.write(
                "Running local retrieval, prompt-size, and incremental indexing benchmarks "
                "(live Gemini skipped; pass --live-gemini to enable)."
            )

        old_db_config = setup_databases(verbosity=0, interactive=False)
        try:
            report = execute_benchmarks(
                case_ids=options["cases"],
                runs=max(1, int(options["runs"])),
                live_gemini=live_gemini,
                skip_indexing=bool(options["skip_indexing"]),
                skip_retrieval=bool(options["skip_retrieval"]),
            )
        finally:
            teardown_databases(old_db_config, verbosity=0)
        md_path, json_path = write_benchmark_reports(report, Path(options["output_dir"]))
        self.stdout.write(self.style.SUCCESS(f"Benchmark Markdown report: {md_path}"))
        self.stdout.write(self.style.SUCCESS(f"Benchmark JSON report: {json_path}"))
