import os
from pathlib import Path
import subprocess

SCRIPT = Path(__file__).resolve().parents[1] / "templates/env/setup-env.sh"


def test_cache_miss_then_hit_and_local(tmp_path):
    a, b = (tmp_path / key for key in ("first", "second"))
    for root in (a, b):
        (root / "scripts").mkdir(parents=True)
        (root / "moose-stack.yml").write_text("commit: abc\n")
        builder = root / "scripts/setup-moose.sh"
        builder.write_text(
            'set -eu\nmkdir -p "$RESEARCH_MOOSE_PREFIX"\n'
            'touch "$RESEARCH_MOOSE_PREFIX/proof"\necho BUILDER\n'
        )
        builder.chmod(0o755)
    env = dict(os.environ, RESEARCH_ENV_STORE=str(tmp_path / "store"),
               RESEARCH_ENV_COMPILER="fixture", SLURM_JOB_ID="123")

    def run(root, **settings):
        return subprocess.check_output(["bash", SCRIPT, root], env=env | settings, text=True)

    assert "BUILDER" in run(a)
    hit = run(b, SLURM_JOB_ID="")
    assert "reuse moose" in hit and "BUILDER" not in hit
    assert (a / ".agent-runtime/moose-stack").resolve() == (
        b / ".agent-runtime/moose-stack").resolve()
    assert len(list((tmp_path / "store").glob("moose/*/refs/*"))) == 2
    assert "BUILDER" in run(b, RESEARCH_ENV_STORE="", SLURM_JOB_ID="",
                            RESEARCH_MOOSE_PREFIX=str(tmp_path / "local"))
