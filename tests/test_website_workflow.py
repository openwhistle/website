"""website-image.yml publishes only after its own test job passed, only from main, signed.

The publish job builds the image again, from the same commit and the release the test job
pinned: the tests and Trivy ran on that sibling build, not on the pushed bytes (security.txt's
Expires, written at build time, differs by the minutes between the two)."""

import subprocess
from pathlib import Path

import yaml

WF = yaml.safe_load((Path(__file__).parents[1] / ".github/workflows/website-image.yml").read_text())
JOBS = WF["jobs"]


def test_publish_waits_for_the_tests_and_never_runs_for_a_pull_request() -> None:
    publish = JOBS["publish"]
    assert publish["needs"] == "test" or publish["needs"] == ["test"]
    assert publish["if"] == "github.event_name != 'pull_request' && github.ref == 'refs/heads/main'"


def test_only_publish_may_write_packages_and_sign() -> None:
    assert JOBS["test"]["permissions"] == {"contents": "read"}
    assert JOBS["publish"]["permissions"] == {
        "contents": "read",
        "packages": "write",
        "id-token": "write",
    }


def test_the_image_is_signed_with_sbom_and_provenance_for_the_amd64_target() -> None:
    steps = JOBS["publish"]["steps"]
    build = next(s for s in steps if s.get("uses", "").startswith("docker/build-push-action@"))
    assert build["with"]["file"] == "website/Dockerfile"
    assert build["with"]["platforms"] == "linux/amd64"
    assert not any("setup-qemu-action" in s.get("uses", "") for s in steps)
    assert build["with"]["provenance"] is True and build["with"]["sbom"] is True
    assert build["with"]["push"] is True
    run = "\n".join(s.get("run", "") for s in steps)
    assert "cosign sign --yes" in run and "cosign verify" in run
    assert '--certificate-identity "${IDENTITY}"' in run
    assert "--certificate-oidc-issuer https://token.actions.githubusercontent.com" in run
    env = next(s["env"] for s in steps if s.get("name") == "Sign and verify")
    assert env["IDENTITY"] == (
        "https://github.com/${{ github.repository }}/.github/workflows/website-image.yml"
        "@refs/heads/main"
    )
    assert all("docker.io" not in str(s) and "quay.io" not in str(s) for s in steps)


def test_publishes_run_one_at_a_time_in_order() -> None:
    assert "concurrency" not in JOBS["publish"], "job level orders by test end, not push order"
    assert WF["concurrency"] == {
        "group": "website-image-${{ github.ref }}",
        "cancel-in-progress": False,
    }


def test_a_new_app_release_is_built_within_a_week() -> None:
    """The site documents the latest app release; the weekly run meets a new one (S-6)."""
    assert {"cron": "41 4 * * 1"} in WF[True]["schedule"]


def test_the_tests_and_the_image_read_one_fetched_release() -> None:
    test = {s.get("name"): s for s in JOBS["test"]["steps"]}
    fetch = next(s for s in JOBS["test"]["steps"] if s.get("id") == "release")
    assert fetch["env"] == {"GITHUB_TOKEN": "${{ github.token }}"}
    # resolved once, then pinned: two lookups of "latest" could straddle a release
    assert fetch["run"].startswith(
        "tag=$(python scripts/release_source.py --tag)\n"
        'dir=$(OW_RELEASE_TAG="$tag" python scripts/release_source.py --relative)\n'
    )
    assert 'echo "tag=$tag"' in fetch["run"] and 'echo "dir=$dir"' in fetch["run"]
    source = "${{ steps.release.outputs.dir }}"
    for name in ("The documentation matches the release (unit suite)", "Build the image"):
        assert test[name]["env"]["OW_APP_SOURCE"] == source, name
    assert "--build-arg OW_APP_SOURCE " in test["Build the image"]["run"]


def test_publish_builds_exactly_the_release_the_tests_tested() -> None:
    assert JOBS["test"]["outputs"]["tag"] == "${{ steps.release.outputs.tag }}"
    steps = JOBS["publish"]["steps"]
    fetch = next(s for s in steps if s.get("id") == "release")
    assert fetch["env"] == {
        "GITHUB_TOKEN": "${{ github.token }}",
        "OW_RELEASE_TAG": "${{ needs.test.outputs.tag }}",
    }
    # an empty tag would mean "latest" again
    assert fetch["run"].startswith('test -n "$OW_RELEASE_TAG"\n')
    assert "--relative" in fetch["run"] and "--tag" not in fetch["run"]
    build = next(s for s in steps if s.get("uses", "").startswith("docker/build-push"))
    assert build["with"]["build-args"] == (
        "OW_APP_SOURCE=${{ steps.release.outputs.dir }}\n"
        "OW_SECURITY_FEED=${{ steps.release.outputs.feed }}\n"
    )


def test_both_jobs_build_with_the_security_feed_they_fetched() -> None:
    """A build without OW_SECURITY_FEED asks GitHub without a token, from inside docker."""
    for job in ("test", "publish"):
        fetch = next(s for s in JOBS[job]["steps"] if s.get("id") == "release")
        assert "python scripts/security_feed.py .release/security.json\n" in fetch["run"]
        assert "feed=.release/security.json" in fetch["run"]
    build = next(s for s in JOBS["test"]["steps"] if s.get("name") == "Build the image")
    assert build["env"]["OW_SECURITY_FEED"] == "${{ steps.release.outputs.feed }}"
    assert "--build-arg OW_SECURITY_FEED" in build["run"]


def test_the_browser_tests_cannot_skip_in_the_website_job() -> None:
    step = next(
        s for s in JOBS["test"]["steps"] if s.get("name") == "Browser tests against the container"
    )
    assert step["env"] == {
        "OW_APP_SOURCE": "${{ steps.release.outputs.dir }}",
        "WEBSITE_URL": "http://127.0.0.1:8080",
        "WEBSITE_REQUIRED": "1",
    }


def test_the_browser_suite_fails_instead_of_skipping_when_required() -> None:
    # Read as text: importing the module needs Playwright, which the unit job lacks.
    suite = (Path(__file__).parent / "e2e/test_site_container.py").read_text()
    assert 'require_url(BASE, os.environ.get("WEBSITE_REQUIRED", ""))' in suite


def _run_start_step(tmp_path: Path, curl_exit: int) -> int:
    """The step's own script, with docker, curl and sleep stubbed: a loop that ends in `&& break`
    exits 0 whether or not the container ever answered."""
    step = next(s for s in JOBS["test"]["steps"] if s.get("name", "").startswith("Start it"))
    for tool, code in (("docker", 0), ("curl", curl_exit), ("sleep", 0)):
        stub = tmp_path / tool
        stub.write_text(f"#!/bin/sh\nexit {code}\n")
        stub.chmod(0o755)
    env = {"PATH": f"{tmp_path}:/usr/bin:/bin"}
    run = subprocess.run(["bash", "-e", "-c", step["run"]], env=env, check=False)  # noqa: S603, S607
    return run.returncode


def test_a_container_that_never_answers_fails_its_start_step(tmp_path: Path) -> None:
    assert _run_start_step(tmp_path, curl_exit=7) != 0
    assert _run_start_step(tmp_path, curl_exit=0) == 0
