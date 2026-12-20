"""scripts/predeploy_checks.py: passes on the real repo, and catches each kind of mistake."""
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import predeploy_checks as pc  # noqa: E402


@pytest.fixture
def repo(tmp_path):
    for f in ("render.yaml", "config.py", "Dockerfile"):
        shutil.copy(ROOT / f, tmp_path / f)
    (tmp_path / "docs").mkdir()
    shutil.copy(ROOT / "docs" / "DEPLOY.md", tmp_path / "docs" / "DEPLOY.md")
    shutil.copytree(ROOT / "frontend" / "src", tmp_path / "frontend" / "src")
    shutil.copy(ROOT / "frontend" / "vercel.json", tmp_path / "frontend" / "vercel.json")
    shutil.copy(ROOT / "frontend" / ".env.example", tmp_path / "frontend" / ".env.example")
    return tmp_path


def test_real_repo_passes_every_static_check():
    for title, fn in pc.CHECKS:
        assert fn(ROOT) == [], title


def test_unknown_env_var_in_render_yaml_is_caught(repo):
    p = repo / "render.yaml"
    p.write_text(p.read_text() + "      - key: MADE_UP_SETTING\n        value: \"1\"\n")
    problems = pc.check_env_documented(repo)
    assert any("MADE_UP_SETTING" in x and "config.py" in x for x in problems)
    assert any("MADE_UP_SETTING" in x and "DEPLOY.md" in x for x in problems)


def test_undocumented_variable_is_caught(repo):
    p = repo / "docs" / "DEPLOY.md"
    p.write_text(p.read_text().replace("PROXY_HOPS", "PROXY_H0PS"))
    assert any("PROXY_HOPS" in x and "DEPLOY.md" in x for x in pc.check_env_documented(repo))


def test_real_looking_value_and_secret_named_value_are_caught(repo):
    p = repo / "render.yaml"
    p.write_text(p.read_text().replace('value: "false"            # public demo stays mock-only',
                                       'value: "gsk_' + "a" * 30 + '"', 1))
    assert any("looks like a secret" in x for x in pc.check_no_real_values(repo))
    q = repo / "render.yaml"
    q.write_text(q.read_text().replace("- key: GATEWAY_API_KEY      # long random string; required for real-provider traffic\n        sync: false",
                                       "- key: GATEWAY_API_KEY\n        value: hunter2"))
    assert any("GATEWAY_API_KEY" in x and "sync: false" in x for x in pc.check_no_real_values(repo))


def test_redis_url_must_not_have_a_value(repo):
    p = repo / "render.yaml"
    p.write_text(p.read_text().replace("- key: REDIS_URL            # Upstash rediss://... URL\n        sync: false",
                                       "- key: REDIS_URL\n        value: rediss://default:pw@x.upstash.io:6379"))
    assert any("REDIS_URL" in x for x in pc.check_no_real_values(repo))


def test_broken_vercel_json_is_caught(repo):
    (repo / "frontend" / "vercel.json").write_text("{ not json")
    assert pc.check_vercel_json(repo)


def test_secret_in_a_vite_variable_is_caught(repo):
    (repo / "frontend" / ".env.example").write_text("VITE_API_KEY=abc\nVITE_GATEWAY_URL=http://localhost:8000\n")
    problems = pc.check_vite_vars(repo)
    assert any("VITE_API_KEY" in x for x in problems) and not any("VITE_GATEWAY_URL" in x for x in problems)


def test_secret_named_vite_variable_used_in_source_is_caught(repo):
    (repo / "frontend" / "src" / "leak.js").write_text("export const t = import.meta.env.VITE_ADMIN_TOKEN\n")
    assert any("VITE_ADMIN_TOKEN" in x for x in pc.check_vite_vars(repo))
