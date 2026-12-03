from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from http.client import HTTPException, IncompleteRead
from pathlib import Path

from .version import GITHUB_OWNER, GITHUB_REPO, RELEASE_ASSET_NAME, release_asset_names


class UpdateError(Exception):
    pass


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    url: str
    digest: str
    size: int = 0


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    title: str
    body: str
    page_url: str
    asset: ReleaseAsset


def latest_release_api_url() -> str:
    return f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"


def is_newer_version(latest: str, current: str) -> bool:
    return _version_key(latest) > _version_key(current)


def _retry_network(operation):
    for delay in (0, 1, 2):
        if delay:
            time.sleep(delay)
        try:
            return operation()
        except urllib.error.HTTPError as exc:
            if delay == 2 or exc.code not in (408, 429, 500, 502, 503, 504):
                raise
            exc.close()
        except (urllib.error.URLError, HTTPException, ConnectionError, TimeoutError):
            if delay == 2:
                raise


def fetch_latest_release() -> ReleaseInfo:
    request = urllib.request.Request(
        latest_release_api_url(),
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "KiCadPartsCollector",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    def load():
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)

    try:
        data = _retry_network(load)
    except Exception as exc:
        raise UpdateError(f"업데이트 정보를 가져오지 못했습니다: {exc}") from exc

    asset = _release_asset(data.get("assets", []))
    if asset is None:
        expected = ", ".join(release_asset_names())
        raise UpdateError(f"Release에서 현재 운영체제용 파일을 찾지 못했습니다: {expected}")

    tag_name = str(data.get("tag_name", ""))
    return ReleaseInfo(
        version=tag_name.lstrip("vV"),
        title=str(data.get("name") or tag_name),
        body=str(data.get("body") or ""),
        page_url=str(data.get("html_url") or ""),
        asset=asset,
    )


def download_progress_text(received: int, total: int) -> str:
    progress = f"{min(100, received * 100 // total)}%" if total else f"{received / 1048576:.1f} MB"
    return f"업데이트 다운로드 중: {progress}"


def download_release_asset(asset: ReleaseAsset, on_progress=None) -> Path:
    target_dir = None
    try:
        target_dir = Path(tempfile.mkdtemp(prefix="KiCadPartsCollector_update_"))
        target = target_dir / asset.name
        partial = target.with_name(target.name + ".part")
        request = urllib.request.Request(asset.url, headers={"User-Agent": "KiCadPartsCollector"})

        def download():
            with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as dest:
                length = response.getheader("Content-Length")
                expected = asset.size or (int(length) if length and length.isdecimal() else 0)
                received = 0
                reported = time.monotonic()
                if on_progress:
                    on_progress(received, expected)
                while chunk := response.read(256 * 1024):
                    dest.write(chunk)
                    received += len(chunk)
                    now = time.monotonic()
                    if on_progress and now - reported >= 0.2:
                        on_progress(received, expected)
                        reported = now
                if expected and received != expected:
                    raise IncompleteRead(b"", max(0, expected - received))
                if on_progress:
                    on_progress(received, expected)

        _retry_network(download)
        _verify_digest(partial, asset.digest)
        partial.replace(target)
        return target
    except Exception as exc:
        if target_dir is not None:
            shutil.rmtree(target_dir, ignore_errors=True)
        if isinstance(exc, UpdateError):
            raise
        raise UpdateError(f"업데이트 파일을 다운로드하지 못했습니다: {exc}") from exc


def install_downloaded_update(downloaded_exe: Path, current_exe: Path) -> None:
    if sys.platform == "darwin":
        try:
            subprocess.run(["/usr/bin/open", str(downloaded_exe)], check=True, capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as exc:
            raise UpdateError(f"업데이트 파일을 열지 못했습니다: {exc}") from exc
        return

    if sys.platform != "win32":
        raise UpdateError("자동 교체 업데이트는 Windows와 macOS 패키지에서만 지원합니다.")

    app_dir = current_exe.parent
    staged = None
    try:
        # 원본과 같은 폴더에 준비해야 복사 중 실패해도 기존 실행 파일을 보존할 수 있다.
        with tempfile.NamedTemporaryFile(prefix=".kpc-update-", suffix=".tmp", dir=app_dir, delete=False) as temp:
            staged = Path(temp.name)
            with downloaded_exe.open("rb") as source:
                shutil.copyfileobj(source, temp, length=1024 * 1024)
        env = {**os.environ, "KPC_UPDATE_FILE": str(staged), "KPC_UPDATE_EXE": str(current_exe),
               "KPC_UPDATE_SOURCE": str(downloaded_exe), "KPC_UPDATE_PID": str(os.getpid()),
               "PYINSTALLER_RESET_ENVIRONMENT": "1"}
        system = Path(os.environ["SystemRoot"]) / "System32"
        command = base64.b64encode(_WINDOWS_INSTALL.encode("utf-16-le")).decode("ascii")
        subprocess.Popen(
            [str(system / "WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile", "-NonInteractive",
             "-EncodedCommand", command],
            cwd=system, creationflags=subprocess.CREATE_NO_WINDOW, env=env,
        )
    except OSError as exc:
        if staged is not None:
            try:
                staged.unlink(missing_ok=True)
            except OSError:
                pass
        raise UpdateError(f"업데이트 설치를 준비하지 못했습니다: {exc}\n다운로드 위치: {downloaded_exe}") from exc


# 경로는 코드에 삽입하지 않고 환경 변수로 넘겨 유니코드와 % 문자를 그대로 처리한다.
_WINDOWS_INSTALL = r"""
$ErrorActionPreference = 'Stop'
$staged = $env:KPC_UPDATE_FILE
$exe = $env:KPC_UPDATE_EXE
$backup = "$staged.bak"
try {
    $app = Get-Process -Id $env:KPC_UPDATE_PID -ErrorAction SilentlyContinue
    if ($app -and -not $app.WaitForExit(30000)) { throw '앱이 종료되지 않았습니다.' }
    for ($attempt = 1; ; $attempt++) {
        try {
            [IO.File]::Replace($staged, $exe, $backup)
            break
        } catch {
            $code = $_.Exception.GetBaseException().HResult -band 65535
            if ($attempt -ge 20 -or $code -notin (5, 32, 33)) { throw }
            Start-Sleep -Milliseconds 500
        }
    }
    try {
        Start-Process -FilePath $exe -WorkingDirectory ([IO.Path]::GetDirectoryName($exe))
    } catch {
        [IO.File]::Replace($backup, $exe, $staged)
        throw
    }
    Remove-Item -LiteralPath $backup -ErrorAction SilentlyContinue
} catch {
    Add-Type -AssemblyName System.Windows.Forms
    [void][Windows.Forms.MessageBox]::Show(
        "자동 업데이트에 실패했습니다.`n$($_.Exception.Message)`n`n다운로드 위치: $env:KPC_UPDATE_SOURCE",
        "KiCad Parts Collector")
    exit 1
} finally {
    if (Test-Path -LiteralPath $staged) {
        Remove-Item -LiteralPath $staged -ErrorAction SilentlyContinue
    }
}
exit 0
"""


def _release_asset(assets: list[dict], platform: str | None = None) -> ReleaseAsset | None:
    expected_names = tuple(name.lower() for name in release_asset_names(platform))
    selected = None
    for expected_name in expected_names:
        selected = next((asset for asset in assets if str(asset.get("name", "")).lower() == expected_name), None)
        if selected is not None:
            break
    if selected is None:
        selected = next((asset for asset in assets if _asset_matches_platform(str(asset.get("name", "")), platform)), None)
    if selected is None:
        return None

    return ReleaseAsset(
        name=str(selected.get("name", "")),
        url=str(selected.get("browser_download_url", "")),
        digest=str(selected.get("digest", "")),
        size=int(selected.get("size") or 0),
    )


def _asset_matches_platform(name: str, platform: str | None = None) -> bool:
    lower_name = name.lower()
    target = platform or sys.platform
    if target == "darwin":
        return lower_name.endswith((".dmg", ".app.zip"))
    if target == "win32":
        return lower_name.endswith(".exe")
    return lower_name.endswith((".tar.gz", ".zip"))


def _verify_digest(path: Path, digest: str) -> None:
    if not digest.startswith("sha256:"):
        return

    expected = digest.split(":", 1)[1].lower()
    with path.open("rb") as file:
        actual = hashlib.file_digest(file, "sha256").hexdigest()
    if actual != expected:
        raise UpdateError("다운로드한 업데이트 파일의 해시가 일치하지 않습니다.")


def _version_key(version: str) -> tuple[int, ...]:
    cleaned = version.strip().lstrip("vV")
    parts: list[int] = []
    for raw_part in cleaned.split("."):
        digits = ""
        for char in raw_part:
            if not char.isdigit():
                break
            digits += char
        parts.append(int(digits or "0"))

    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)
