from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

COMMIT = "0123456789abcdef0123456789abcdef01234567"
TAG = "v1.2.3"
FAKE_GH = r"""
import hashlib,json,os,shutil,sys
from pathlib import Path
from urllib.parse import parse_qs,urlparse
root=Path(os.environ['FAKE_GH_ROOT']);args=sys.argv[1:]
config=json.loads((root/'config.json').read_text());mode=config['mode']
state=json.loads((root/'state.json').read_text());server=root/'server'
def trace(event):
 with (root/'trace.jsonl').open('a') as output:output.write(json.dumps({'event':event,'argv':args})+'\n')
def save(): (root/'state.json').write_text(json.dumps(state))
def assets():
 result=[]
 for index,path in enumerate(sorted(server.iterdir())):
  result.append({'id':index+100,'name':path.name,'size':path.stat().st_size,'state':'uploaded','digest':'sha256:'+hashlib.sha256(path.read_bytes()).hexdigest()})
 if mode=='api_extra':result.append({'id':999,'name':'unreported.bin','size':1,'state':'uploaded'})
 return result
def metadata():
 result=dict(state['release']);result['assets']=assets();return result
def publish():
 trace('publish');state['release']['draft']=False;state['release']['immutable']=mode not in ('published_mutable','new_public_mutable');save()
if args[0]=='attestation':
 trace('attestation');sys.exit(66 if mode=='attestation_error' else 0)
assert args[0]=='api',args
endpoint=next(a for a in args if a.startswith(('repos/','https://uploads.github.com/')))
method=args[args.index('--method')+1] if '--method' in args else 'GET'
if '/commits/' in endpoint:
 trace('resolve-tag');counter=root/'tag-count';count=int(counter.read_text())+1 if counter.exists() else 1;counter.write_text(str(count))
 print('f'*40 if (mode=='tag_moves' and count>1) or (mode=='tag_moves_late' and count>4) else config['commit']);sys.exit(0)
if '/releases/tags/' in endpoint:
 print('by-tag lookup cannot discover this draft (HTTP 404)',file=sys.stderr);sys.exit(1)
if endpoint.startswith('https://uploads.github.com/'):
 trace('upload');assert method=='POST' and '/releases/42/assets?' in endpoint
 name=parse_qs(urlparse(endpoint).query)['name'][0];source=Path(args[args.index('--input')+1])
 assert not (server/name).exists();shutil.copyfile(source,server/name)
 if len(list(server.iterdir()))==5 and not (root/'injected').exists():
  (root/'injected').touch();names=sorted(server.iterdir())
  if mode=='new_mismatch':names[-1].write_bytes(b'changed asset')
  if mode=='new_partial':names[-1].unlink()
  if mode=='new_extra':(server/'unexpected.bin').write_bytes(b'extra')
 if mode=='upload_error':sys.exit(18)
 print(json.dumps({'id':100,'name':name}));sys.exit(0)
if endpoint.endswith('/releases') and method=='POST':
 trace('create');assert state['release'] is None and 'draft=true' in args and 'prerelease=false' in args
 assert 'target_commitish='+config['commit'] in args
 state['release']={'id':42,'tag_name':config['tag'],'draft':True,'prerelease':False,'immutable':False,'target_commitish':config['commit']};save()
 if mode=='create_error':sys.exit(17)
 print(json.dumps(metadata()));sys.exit(0)
if endpoint.endswith('/releases'):
 trace('list-releases');assert method=='GET' and '--paginate' in args and '--slurp' in args
 if mode=='lookup_error':print('permission denied (HTTP 403)',file=sys.stderr);sys.exit(1)
 records=[metadata()] if state['release'] else []
 if mode=='duplicate_draft':records.append(dict(metadata(),id=43))
 print(json.dumps([records]));sys.exit(0)
if endpoint.endswith('/releases/42/assets'):
 trace('list-assets');assert method=='GET' and '--paginate' in args and '--slurp' in args
 counter=root/'asset-list-count';count=int(counter.read_text())+1 if counter.exists() else 1;counter.write_text(str(count))
 if mode=='asset_race' and count==2:next(server.iterdir()).write_bytes(b'changed after byte readback')
 print(json.dumps([assets()]));sys.exit(0)
if '/releases/assets/' in endpoint:
 trace('download');assert 'Accept: application/octet-stream' in args
 asset_id=int(endpoint.rsplit('/',1)[1]);asset=next(a for a in assets() if a['id']==asset_id)
 sys.stdout.buffer.write((server/asset['name']).read_bytes());sys.exit(0)
if endpoint.endswith('/releases/42') and method=='PATCH':
 assert 'draft=false' in args;publish()
 if mode=='publish_error':sys.exit(19)
 print(json.dumps(metadata()));sys.exit(0)
if endpoint.endswith('/releases/42'):
 trace('read-release');counter=root/'release-read-count';count=int(counter.read_text())+1 if counter.exists() else 1;counter.write_text(str(count))
 if mode=='prerelease_race' and count==3:state['release']['prerelease']=True;save()
 if mode=='readback_error' and not state['release']['draft']:
  print('permission denied (HTTP 403)',file=sys.stderr);sys.exit(1)
 print(json.dumps(metadata()));sys.exit(0)
raise RuntimeError('unexpected GH invocation: '+repr(args))
"""


class PublicationBoundary:
    def __init__(self, root: Path, mode: str) -> None:
        self.root = root
        self.mode = mode
        self.dist = root / "dist"
        self.dist.mkdir()
        (root / "server").mkdir()
        (root / "bin").mkdir()
        (root / "scripts").mkdir()
        repository = Path(__file__).resolve().parents[1]
        for name in (
            "validate_release_metadata.py",
            "verify_release_assets.py",
            "release_metadata_helpers.py",
            "publish_github_release.py",
        ):
            shutil.copyfile(repository / "scripts" / name, root / "scripts" / name)
        (root / "VERSION").write_text("1.2.3\n")
        (root / "README.md").write_text("synthetic workflow fixture\n")
        wheel = "base_cli-1.2.3-py3-none-any.whl"
        sdist = "base_cli-1.2.3.tar.gz"
        (self.dist / wheel).write_bytes(b"reviewed wheel")
        (self.dist / sdist).write_bytes(b"reviewed sdist")
        (self.dist / "SHA256SUMS").write_text(
            "".join(
                f"{hashlib.sha256((self.dist / name).read_bytes()).hexdigest()}  {name}\n" for name in (wheel, sdist)
            )
        )
        (self.dist / "SBOM.spdx.json").write_text(
            json.dumps(
                {
                    "spdxVersion": "SPDX-2.3",
                    "dataLicense": "CC0-1.0",
                    "name": "base-cli-1.2.3",
                    "documentNamespace": f"https://example.invalid/sbom/1.2.3/{COMMIT}",
                    "documentComment": f"Source revision: {COMMIT}",
                    "packages": [{"name": "base-cli"}],
                }
            )
        )
        (self.dist / "RELEASE-BOM-ROW.json").write_text(
            json.dumps(
                {
                    "repository": "basefoundry/base-cli",
                    "version": "1.2.3",
                    "tag": TAG,
                    "commit": COMMIT,
                    "readme_sha256": hashlib.sha256((root / "README.md").read_bytes()).hexdigest(),
                    "source_mode": "release",
                    "required": True,
                    "result": "passed",
                    "evidence": "fixture://workflow",
                }
            )
        )
        state: dict[str, Any] = {"release": None}
        if mode.startswith("existing_") or mode.startswith("published") or mode == "duplicate_draft":
            state["release"] = {
                "id": 42,
                "tag_name": TAG,
                "draft": mode.startswith("existing_") or mode == "duplicate_draft",
                "prerelease": False,
                "immutable": mode == "published",
                "target_commitish": COMMIT,
            }
            for path in self.dist.iterdir():
                shutil.copyfile(path, root / "server" / path.name)
            if mode == "existing_wrong_target":
                state["release"]["target_commitish"] = "f" * 40
            elif mode == "existing_prerelease":
                state["release"]["prerelease"] = True
            if mode == "existing_mismatch":
                (root / "server" / sdist).write_bytes(b"changed asset")
            elif mode == "existing_partial":
                (root / "server" / sdist).unlink()
            elif mode == "existing_extra":
                (root / "server" / "extra.bin").write_bytes(b"extra asset")
        (root / "state.json").write_text(json.dumps(state))
        (root / "config.json").write_text(json.dumps({"mode": mode, "commit": COMMIT, "tag": TAG}))
        gh = root / "bin" / "gh"
        gh.write_text(f"#!{sys.executable}\n" + FAKE_GH)
        gh.chmod(0o755)
        workflow = yaml.safe_load((repository / ".github/workflows/package.yml").read_text())
        self.script = next(
            step["run"]
            for step in workflow["jobs"]["release"]["steps"]
            if step.get("name") == "Verify and create immutable GitHub Release"
        )

    def run(self) -> subprocess.CompletedProcess[str]:
        bash = shutil.which("bash")
        assert bash is not None
        return subprocess.run(
            [bash, "-c", self.script],
            cwd=self.root,
            env={
                **{
                    name: value
                    for name, value in os.environ.items()
                    if not name.startswith("COV_CORE_")
                    and name not in {"COVERAGE_PROCESS_START", "COVERAGE_PROCESS_CONFIG"}
                },
                "PATH": str(self.root / "bin")
                + os.pathsep
                + str(Path(sys.executable).parent)
                + os.pathsep
                + os.environ["PATH"],
                "FAKE_GH_ROOT": str(self.root),
                "RUNNER_TEMP": str(self.root),
                "SOURCE_REVISION": COMMIT,
                "SOURCE_COMMIT": COMMIT,
                "SOURCE_REF": "refs/tags/" + TAG,
                "RELEASE_TAG": TAG,
                "GITHUB_REPOSITORY": "basefoundry/base-cli",
            },
            text=True,
            capture_output=True,
            timeout=30,
        )

    def events(self) -> list[str]:
        return [json.loads(line)["event"] for line in (self.root / "trace.jsonl").read_text().splitlines()]

    def snapshot(self) -> dict[str, str]:
        return {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in (self.root / "server").iterdir()
        } | {"state": (self.root / "state.json").read_text()}


pytestmark = pytest.mark.skipif(os.name == "nt", reason="Actual release Bash boundary runs on Ubuntu")


@pytest.mark.parametrize("mode", ["new_mismatch", "new_partial", "new_extra", "api_extra"])
def test_new_invalid_assets_never_publish(tmp_path: Path, mode: str) -> None:
    boundary = PublicationBoundary(tmp_path, mode)
    result = boundary.run()
    assert result.returncode != 0, result.stdout + result.stderr
    assert "publish" not in boundary.events()


def test_complete_new_draft_is_verified_before_publication_and_read_back(tmp_path: Path) -> None:
    boundary = PublicationBoundary(tmp_path, "new")
    result = boundary.run()
    assert result.returncode == 0, result.stdout + result.stderr
    events = boundary.events()
    assert events.index("download") < events.index("publish")
    assert events.count("download") == 10
    trace = (tmp_path / "trace.jsonl").read_text()
    assert '"draft=true"' in trace and '"target_commitish=' + COMMIT + '"' in trace
    assert "/releases/tags/" not in trace
    assert events.count("resolve-tag") >= 3


@pytest.mark.parametrize(
    "mode",
    [
        "existing_mismatch",
        "existing_partial",
        "existing_extra",
        "existing_wrong_target",
        "existing_prerelease",
        "duplicate_draft",
    ],
)
def test_invalid_existing_draft_stays_untouched(tmp_path: Path, mode: str) -> None:
    boundary = PublicationBoundary(tmp_path, mode)
    before = boundary.snapshot()
    assert boundary.run().returncode != 0
    assert boundary.snapshot() == before
    assert "publish" not in boundary.events() and "create" not in boundary.events()


def test_complete_existing_draft_can_resume_without_asset_changes(tmp_path: Path) -> None:
    boundary = PublicationBoundary(tmp_path, "existing_identical")
    before = boundary.snapshot()
    result = boundary.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "create" not in boundary.events() and boundary.events().count("publish") == 1
    after = boundary.snapshot()
    assert {k: v for k, v in before.items() if k != "state"} == {k: v for k, v in after.items() if k != "state"}


def test_published_immutable_replay_is_untouched(tmp_path: Path) -> None:
    boundary = PublicationBoundary(tmp_path, "published")
    before = boundary.snapshot()
    result = boundary.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert boundary.snapshot() == before
    assert "publish" not in boundary.events() and "create" not in boundary.events()


@pytest.mark.parametrize(
    "mode",
    [
        "published_mutable",
        "tag_moves",
        "attestation_error",
        "lookup_error",
        "create_error",
        "upload_error",
        "tag_moves_late",
        "asset_race",
        "prerelease_race",
    ],
)
def test_publication_gates_and_errors_are_preserved(tmp_path: Path, mode: str) -> None:
    boundary = PublicationBoundary(tmp_path, mode)
    result = boundary.run()
    assert result.returncode != 0, result.stdout + result.stderr
    assert "publish" not in boundary.events()
    if mode == "create_error":
        assert result.returncode == 17
    if mode == "upload_error":
        assert result.returncode == 18


@pytest.mark.parametrize("mode", ["publish_error", "readback_error", "new_public_mutable"])
def test_postpublication_error_is_not_reported_as_success(tmp_path: Path, mode: str) -> None:
    boundary = PublicationBoundary(tmp_path, mode)
    result = boundary.run()
    assert result.returncode != 0, result.stdout + result.stderr
    assert boundary.events().count("publish") == 1
    if mode == "publish_error":
        assert result.returncode == 19
