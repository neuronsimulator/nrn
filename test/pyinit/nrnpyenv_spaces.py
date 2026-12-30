"""Verify nrnpyenv.sh and nrniv handle Python paths containing spaces (issue #3825)."""

import os
import shlex
import stat
import subprocess
import sys
import tempfile


def without_sanitizer_preload(env):
    cleaned = env.copy()
    for key in ("LD_PRELOAD", "DYLD_INSERT_LIBRARIES"):
        cleaned.pop(key, None)
    return cleaned


def write_spaced_wrapper(wrapper_path, real_python):
    """Create a wrapper executable at a path with spaces.

    When nrnpyenv.sh probes sys.executable in try_python, report wrapper_path so
    nrnpyenv.sh assigns a path with spaces to PYTHON (matching Windows installs
    under C:\\Program Files\\Python313\\python.exe). For all other invocations
    (including the heredoc), exec the real Python interpreter.
    """
    q_real = shlex.quote(real_python)
    q_wrap = shlex.quote(wrapper_path)
    content = (
        "#!/bin/sh\n"
        'if [ "$1" = "-S" ] && [ "$2" = "-c" ] && '
        'case "$3" in *sys.executable*) true;; *) false;; esac; then\n'
        f"  ver=$({q_real} -S -c 'import sys; print(\"{{}}.{{}}\".format(*sys.version_info[:2]))')\n"
        f'  printf "%s %s\\n" "$ver" {q_wrap}\n'
        "  exit 0\n"
        "fi\n"
        f'exec {q_real} "$@"\n'
    )
    with open(wrapper_path, "w", encoding="ascii", newline="\n") as fh:
        fh.write(content)
    os.chmod(
        wrapper_path,
        os.stat(wrapper_path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH,
    )


def fail(message, proc):
    sys.stderr.write(f"{message}\n")
    sys.stderr.write(f"returncode: {proc.returncode}\n")
    sys.stderr.write("stdout:\n" + proc.stdout.decode("utf-8", "replace") + "\n")
    sys.stderr.write("stderr:\n" + proc.stderr.decode("utf-8", "replace") + "\n")
    raise SystemExit(1)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: nrnpyenv_spaces.py nrniv python")

    nrniv = sys.argv[1]
    pyexe = sys.argv[2]
    script = os.path.join(os.path.dirname(nrniv), "nrnpyenv.sh")
    if not os.path.isfile(script):
        # MSVC builds use nrnpyenv.py instead of nrnpyenv.sh
        print("nrnpyenv-spaces-ok")
        return

    base_env = os.environ.copy()
    for key in ("NRN_PYLIB", "NRN_PYTHONEXE", "NRN_PYTHONVERSION"):
        base_env.pop(key, None)
    sh_env = without_sanitizer_preload(base_env)

    with tempfile.TemporaryDirectory(prefix="nrn-spaces-") as tmp:
        spaced_dir = os.path.join(tmp, "Program Files", "Python Test")
        os.makedirs(spaced_dir)
        spaced_python = os.path.join(spaced_dir, "python")
        write_spaced_wrapper(spaced_python, pyexe)

        # 1. Explicit argument to nrnpyenv.sh
        proc = subprocess.run(
            ["bash", script, spaced_python],
            env=sh_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        out = proc.stdout.decode("utf-8", "replace")
        expected_export = f'export NRN_PYTHONEXE="{spaced_python}"'
        if (
            proc.returncode != 0
            or expected_export not in out
            or "export NRN_PYLIB=" not in out
        ):
            fail("nrnpyenv.sh failed with explicit spaced Python path", proc)

        # 2. Discovered via PATH (no explicit argument — mirrors issue #3825)
        path_env = sh_env.copy()
        path_env["PATH"] = spaced_dir + os.pathsep + path_env.get("PATH", "")
        proc = subprocess.run(
            ["bash", script],
            env=path_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        out = proc.stdout.decode("utf-8", "replace")
        if (
            proc.returncode != 0
            or expected_export not in out
            or "export NRN_PYLIB=" not in out
        ):
            fail("nrnpyenv.sh failed when discovering spaced Python from PATH", proc)

        # 3. End-to-end launch via nrniv -pyexe with a spaced path
        proc = subprocess.run(
            [
                nrniv,
                "-nogui",
                "-pyexe",
                spaced_python,
                "-python",
                "-c",
                "print('NRNIV-SPACES-OK'); quit()",
            ],
            env=base_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        out = proc.stdout.decode("utf-8", "replace")
        if proc.returncode != 0 or "NRNIV-SPACES-OK" not in out:
            fail("nrniv -pyexe failed with spaced Python path", proc)

    print("nrnpyenv-spaces-ok")


if __name__ == "__main__":
    main()
