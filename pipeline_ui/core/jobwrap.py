"""Detached wrapper: python -m pipeline_ui.core.jobwrap <job_dir> -- <cmd...>
Runs the command, appends output to stdout.log, writes exit_code. Survives Flask restarts."""
import os
import subprocess
import sys


def main():
    jd = sys.argv[1]
    cmd = sys.argv[sys.argv.index("--") + 1:]
    env = dict(os.environ, PIPELINE_JOB_DIR=jd, PYTHONUNBUFFERED="1")
    pkg_parent = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    env["PYTHONPATH"] = pkg_parent + os.pathsep + env.get("PYTHONPATH", "")
    with open(os.path.join(jd, "stdout.log"), "ab") as out:
        rc = subprocess.call(cmd, stdout=out, stderr=subprocess.STDOUT, env=env, cwd=env.get("PIPELINE_CWD") or None)
    with open(os.path.join(jd, "exit_code"), "w") as f:
        f.write(str(rc))
    sys.exit(rc)


if __name__ == "__main__":
    main()
