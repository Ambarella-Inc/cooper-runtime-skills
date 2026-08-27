#!/usr/bin/env python3
"""Ambarella Model Garden manager: query, sync, and benchmark models from HuggingFace."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from huggingface_hub import HfApi, hf_hub_download

ORG = "Ambarella"
HF_OFFICIAL = "https://huggingface.co"
HF_MIRROR = "https://hf-mirror.com"
REMOTE_CACHE_TTL_SEC = 1800
UTC8 = timezone(timedelta(hours=8))

REMOTE_JSON = "remote.json"
LOCAL_JSON = "local.json"
QUERY_RESULT_JSON = "query_result.json"
SYNC_RESULT_JSON = "sync_result.json"
RESULT_SUCCESS = "success"
SYNC_RESULT_SUCCESS = RESULT_SUCCESS
QUERY_RESULT_SUCCESS = RESULT_SUCCESS

HF_UNREACHABLE_MSG = "Cannot reach HuggingFace on official site or mirror"
HF_UNREACHABLE_CACHE_WARNING = f"{HF_UNREACHABLE_MSG}; using cached remote.json"
HF_UNREACHABLE_NO_CACHE = f"{HF_UNREACHABLE_MSG}; no cached remote.json available"

LONGCLIP_MODEL = "LongCLIP"
LONGCLIP_AUX_FILES = (
    "longclip_base_patch16_token_embedding_weight.bin",
    "tokenizer.json",
)

RE_CV_TOTAL_MEM = re.compile(
    r"used size:\s*(0x[0-9a-fA-F]+).*?free size:\s*(0x[0-9a-fA-F]+)",
    re.DOTALL,
)
RE_TOTAL_MEM = re.compile(r"total memory size:\s*(\d+)")
RE_VP_TIME = re.compile(r"total_vp_time:\s*(\d+)\s*us")
RE_TOTAL_BW = re.compile(r"Total VP Margin BW:\s*(\d+)\s*MB/s")
RE_NET_BW = re.compile(r"Net \[0\] BW :\s*(\d+)\s*MB/s")

RE_IO_INPUT = re.compile(
    r"Input:\s*\d+\s+\[([^\]]+)\]\s+dim:\s*\(([^)]+)\).*?data_fmt:\s*\(([^)]+)\)"
)
RE_IO_OUTPUT = re.compile(
    r"Output:\s*\d+\s+\[([^\]]+)\]\s+dim:\s*\(([^)]+)\).*?data_fmt:\s*\(([^)]+)\)"
)


class RunStatus:
    """Tracks failures; any error logs with ERROR prefix and yields non-zero exit code."""

    def __init__(self) -> None:
        self.had_error = False

    def error(self, message: str) -> None:
        log(f"ERROR: {message}")
        self.had_error = True

    @property
    def exit_code(self) -> int:
        return 1 if self.had_error else 0


def log(msg: str) -> None:
    print(msg, flush=True)


def format_io_shape(dim_str: str) -> str:
    parts = [p.strip() for p in dim_str.split(",")]
    return "[" + ", ".join(parts) + "]"


def format_io_data_format(fmt_str: str) -> str:
    parts = [p.strip() for p in fmt_str.split(",")]
    return "(" + ", ".join(parts) + ")"


def parse_show_io_output(output: str) -> dict[str, list[dict[str, str]]]:
    inputs = [
        {
            "name": name,
            "shape": format_io_shape(dim),
            "data_format": format_io_data_format(data_fmt),
        }
        for name, dim, data_fmt in RE_IO_INPUT.findall(output)
    ]
    outputs = [
        {
            "name": name,
            "shape": format_io_shape(dim),
            "data_format": format_io_data_format(data_fmt),
        }
        for name, dim, data_fmt in RE_IO_OUTPUT.findall(output)
    ]
    return {"inputs": inputs, "outputs": outputs}


def summarize_cmd_failure(tool: str, target: Path, code: int, output: str) -> str:
    """Build a concise failure reason from command output."""
    lines = [ln.strip() for ln in output.strip().splitlines() if ln.strip()]
    detail = lines[-1] if lines else f"exit code {code}"
    return f"{tool} failed for {target}: {detail}"


def format_utc8(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(UTC8).isoformat(timespec="seconds")


def normalize_model_name(name: str) -> str:
    name = name.strip()
    if name.lower() == "all":
        return "all"
    if "/" in name:
        return name
    return f"{ORG}/{name}"


def short_model_name(full_name: str) -> str:
    return full_name.split("/", 1)[-1]


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=4, ensure_ascii=False)
        fh.write("\n")
    tmp.replace(path)


def sha256_file(path: Path) -> str:
    digest = hashlib.file_digest(path.open("rb"), "sha256")
    return digest.hexdigest()


def probe_endpoint(url: str, timeout: float = 10.0) -> bool:
    try:
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status < 500
    except (urllib.error.URLError, TimeoutError, OSError):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                return resp.status < 500
        except (urllib.error.URLError, TimeoutError, OSError):
            return False


def resolve_hf_endpoint(status: RunStatus) -> str | None:
    log(f"Checking HuggingFace connectivity at {HF_OFFICIAL} ...")
    if probe_endpoint(HF_OFFICIAL):
        log(f"Using HuggingFace endpoint: {HF_OFFICIAL}")
        return HF_OFFICIAL
    log(f"{HF_OFFICIAL} unreachable, falling back to mirror: {HF_MIRROR}")
    if probe_endpoint(HF_MIRROR):
        log(f"Using HuggingFace endpoint: {HF_MIRROR}")
        return HF_MIRROR
    status.error("Cannot reach HuggingFace on official site or mirror.")
    return None


def sibling_sha256(sibling: Any) -> str:
    lfs = getattr(sibling, "lfs", None)
    if lfs is not None and getattr(lfs, "sha256", None):
        return lfs.sha256
    blob_id = getattr(sibling, "blob_id", None)
    if blob_id:
        return blob_id
    return ""


def normalize_chipset(chipset: str) -> str:
    """Normalize --chipset: underscores in the argument become hyphens."""
    return chipset.replace("_", "-")


def archive_stem(filename: str) -> str:
    if filename.endswith(".tar.gz"):
        return filename[:-7]
    if filename.endswith(".tar"):
        return filename[:-4]
    raise ValueError(f"Not an archive filename: {filename}")


def build_query_result_field(
    catalog_warning: str | None,
    *,
    online: bool,
    model_name: str,
) -> str:
    if not online:
        msg = f"Model not found in remote catalog: {model_name}"
        return f"{catalog_warning}; {msg}" if catalog_warning else msg
    if catalog_warning:
        return catalog_warning
    return RESULT_SUCCESS


class FileSelector:
    def __init__(self, chipset: str) -> None:
        self.chipset = normalize_chipset(chipset)
        self.bin_pattern = f"{self.chipset}_*.bin"
        self.tar_gz_pattern = f"{self.chipset}_*.tar.gz"
        self.tar_pattern = f"{self.chipset}_*.tar"

    def matches_chipset_bin(self, filename: str) -> bool:
        return fnmatch.fnmatch(filename, self.bin_pattern)

    def is_chipset_archive(self, filename: str) -> bool:
        if filename.endswith(".tar.gz"):
            return fnmatch.fnmatch(filename, self.tar_gz_pattern)
        if filename.endswith(".tar"):
            return fnmatch.fnmatch(filename, self.tar_pattern)
        return False

    def is_longclip_aux(self, filename: str) -> bool:
        return filename in LONGCLIP_AUX_FILES

    def is_testable_bin(self, filename: str) -> bool:
        return self.matches_chipset_bin(filename) and not self.is_longclip_aux(filename)

    def select_remote_files(self, model_name: str, siblings: list[Any]) -> list[str]:
        short = short_model_name(model_name)
        names = [getattr(s, "rfilename", None) or getattr(s, "path", "") for s in siblings]
        names = [n for n in names if n]

        selected: list[str] = []
        for name in names:
            if self.matches_chipset_bin(name):
                selected.append(name)
            elif self.is_chipset_archive(name):
                selected.append(name)
            elif short == LONGCLIP_MODEL and self.is_longclip_aux(name):
                selected.append(name)
        return sorted(set(selected))


class RemoteCatalog:
    def __init__(self, output_dir: Path, endpoint: str | None, chipset: str) -> None:
        self.output_dir = output_dir
        self.endpoint = endpoint
        self.api = HfApi(endpoint=endpoint) if endpoint else None
        self.selector = FileSelector(chipset)
        self.path = output_dir / REMOTE_JSON

    def needs_refresh(self) -> bool:
        if not self.path.exists():
            return True
        age = datetime.now().timestamp() - self.path.stat().st_mtime
        return age > REMOTE_CACHE_TTL_SEC

    def refresh(self) -> list[dict[str, Any]]:
        log("Refreshing remote model catalog from HuggingFace ...")
        entries: list[dict[str, Any]] = []
        for model_info in self.api.list_models(author=ORG):
            repo_id = model_info.id
            info = self.api.model_info(repo_id, files_metadata=True)
            siblings = info.siblings or []
            files = self.selector.select_remote_files(repo_id, siblings)
            if not files:
                continue
            sibling_map = {
                (getattr(s, "rfilename", None) or getattr(s, "path", "")): s for s in siblings
            }
            file_entries = []
            for fpath in files:
                sibling = sibling_map.get(fpath)
                sha = sibling_sha256(sibling) if sibling else ""
                file_entries.append({"path": fpath, "sha256": sha})
            last_modified = format_utc8(info.last_modified) if info.last_modified else ""
            entries.append(
                {
                    "model_name": repo_id,
                    "last_modified": last_modified,
                    "files": file_entries,
                }
            )
        entries.sort(key=lambda e: e["model_name"])
        save_json(self.path, entries)
        log(f"Saved {len(entries)} models to {self.path}")
        return entries

    def load(self, status: RunStatus) -> tuple[list[dict[str, Any]], str | None]:
        if self.endpoint is None:
            return self._load_from_cache_only(status, HF_UNREACHABLE_CACHE_WARNING)

        if self.needs_refresh():
            try:
                return self.refresh(), None
            except Exception as exc:
                status.error(f"Failed to refresh remote catalog: {exc}")
                if self.path.exists():
                    log("Using cached remote.json after refresh failure.")
                    warning = f"Failed to refresh remote catalog: {exc}; using cached remote.json"
                    status.error(warning)
                    return load_json(self.path, []), warning
                raise
        return load_json(self.path, []), None

    def _load_from_cache_only(
        self, status: RunStatus, warning: str
    ) -> tuple[list[dict[str, Any]], str]:
        if not self.path.exists():
            status.error(HF_UNREACHABLE_NO_CACHE)
            raise FileNotFoundError(HF_UNREACHABLE_NO_CACHE)
        status.error(warning)
        log("Using cached remote.json because HuggingFace is unreachable.")
        return load_json(self.path, []), warning

    def get_entry(self, model_name: str, remote_data: list[dict[str, Any]]) -> dict[str, Any] | None:
        for entry in remote_data:
            if entry["model_name"] == model_name:
                return entry
        return None


class LocalRegistry:
    def __init__(self, output_dir: Path) -> None:
        self.output_dir = output_dir
        self.path = output_dir / LOCAL_JSON

    def load(self) -> dict[str, Any]:
        return load_json(self.path, {})

    def save(self, data: dict[str, Any]) -> None:
        save_json(self.path, data)

    def model_dir(self, model_name: str) -> Path:
        return self.output_dir / short_model_name(model_name)

    def rel_path(self, abs_path: Path) -> str:
        return abs_path.relative_to(self.output_dir).as_posix()


class BenchmarkRunner:
    def __init__(self, status: RunStatus) -> None:
        self.status = status
        self._total_cv_mem: int | None = None

    @staticmethod
    def _run(cmd: list[str]) -> tuple[int, str]:
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                check=False,
            )
            return proc.returncode, proc.stdout + proc.stderr
        except FileNotFoundError:
            return 127, ""

    def total_cv_memory_bytes(self) -> int | None:
        if self._total_cv_mem is not None:
            return self._total_cv_mem
        code, output = self._run(["test_cavalry_mem", "-g"])
        if code != 0:
            self.status.error("test_cavalry_mem -g failed or is not available.")
            return None
        match = RE_CV_TOTAL_MEM.search(output)
        if not match:
            self.status.error("Could not parse test_cavalry_mem output.")
            return None
        used = int(match.group(1), 16)
        free = int(match.group(2), 16)
        self._total_cv_mem = used + free
        return self._total_cv_mem

    def probe_io(self, bin_path: Path) -> tuple[dict[str, list[dict[str, str]]] | None, str | None]:
        if not bin_path.is_file():
            reason = f"IO probe target not found: {bin_path}"
            self.status.error(reason)
            return None, reason

        code, output = self._run(["test_nnctrl", "-b", str(bin_path), "--show-io"])
        if code != 0:
            reason = summarize_cmd_failure("test_nnctrl --show-io", bin_path, code, output)
            self.status.error(reason)
            return None, reason

        io_info = parse_show_io_output(output)
        if not io_info["inputs"] and not io_info["outputs"]:
            reason = f"Could not parse test_nnctrl --show-io output for {bin_path}"
            self.status.error(reason)
            return None, reason
        return io_info, None

    def benchmark_bin(self, bin_path: Path) -> tuple[dict[str, str] | None, str | None]:
        if not bin_path.is_file():
            reason = f"Benchmark target not found: {bin_path}"
            self.status.error(reason)
            return None, reason

        code_e, out_e = self._run(["test_nnctrl", "-b", str(bin_path), "--dummy", "-e"])
        if code_e != 0:
            reason = summarize_cmd_failure("test_nnctrl -e", bin_path, code_e, out_e)
            self.status.error(reason)
            return None, reason

        mem_match = RE_TOTAL_MEM.search(out_e)
        time_match = RE_VP_TIME.search(out_e)
        if not mem_match or not time_match:
            reason = f"Could not parse test_nnctrl -e output for {bin_path}"
            self.status.error(reason)
            return None, reason

        model_mem = int(mem_match.group(1))
        inference_us = time_match.group(1)

        total_mem = self.total_cv_memory_bytes()
        if total_mem:
            mem_mb = model_mem / (1024 * 1024)
            pct = model_mem / total_mem * 100
            cv_memory = f"{mem_mb:.2f} MB, {pct:.2f}%"
        else:
            mem_mb = model_mem / (1024 * 1024)
            cv_memory = f"{mem_mb:.2f} MB"

        metrics: dict[str, str] = {
            "inference_time_us": inference_us,
            "cv_memory": cv_memory,
        }

        code_w, out_w = self._run(["test_nnctrl", "-b", str(bin_path), "--dummy", "-w"])
        total_bw_match = RE_TOTAL_BW.search(out_w) if code_w == 0 else None
        net_bw_match = RE_NET_BW.search(out_w) if code_w == 0 else None
        if code_w != 0:
            reason = summarize_cmd_failure("test_nnctrl -w", bin_path, code_w, out_w)
            self.status.error(reason)
            return metrics, reason
        if not total_bw_match or not net_bw_match:
            reason = f"Could not parse test_nnctrl -w output for {bin_path}"
            self.status.error(reason)
            return metrics, reason

        total_bw = int(total_bw_match.group(1))
        net_bw = int(net_bw_match.group(1))
        pct = net_bw / total_bw * 100 if total_bw else 0
        metrics["dram_bandwidth"] = f"{net_bw} MB/s, {pct:.2f}%"
        return metrics, None


def extract_archive(archive_path: Path, status: RunStatus) -> Path:
    extract_dir = archive_path.parent / archive_stem(archive_path.name)
    if extract_dir.is_dir():
        shutil.rmtree(extract_dir)
    extract_dir.mkdir(parents=True, exist_ok=True)
    log(f"Extracting {archive_path} to {extract_dir}")
    try:
        subprocess.run(["tar", "-xf", str(archive_path), "-C", str(extract_dir)], check=True)
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        status.error(f"Failed to extract {archive_path}: {exc}")
        raise
    return extract_dir


def compute_extracted_dirs(
    files: list[dict[str, Any]],
    model_name: str,
    selector: FileSelector,
) -> list[str]:
    dirs: list[str] = []
    for file_entry in files:
        repo_path = repo_path_from_local(file_entry["path"], model_name)
        if not selector.is_chipset_archive(repo_path):
            continue
        local_rel = file_entry["path"]
        extract_rel = Path(local_rel).with_name(archive_stem(Path(local_rel).name)).as_posix()
        dirs.append(extract_rel)
    return sorted(set(dirs))


def extract_metadata_from_entry(entry: dict[str, Any] | None) -> dict[str, Any]:
    if not entry:
        return {}
    meta: dict[str, Any] = {}
    if "extracted_dirs" in entry:
        meta["extracted_dirs"] = entry["extracted_dirs"]
    return meta


def apply_extract_metadata(
    entry: dict[str, Any],
    files: list[dict[str, Any]],
    model_name: str,
    selector: FileSelector,
) -> None:
    entry.pop("extracted_path", None)
    entry.pop("extracted_dirs", None)
    dirs = compute_extracted_dirs(files, model_name, selector)
    if dirs:
        entry["extracted_dirs"] = dirs


def find_testable_bins(root: Path, selector: FileSelector) -> list[Path]:
    bins: list[Path] = []
    for path in root.rglob("*"):
        if path.is_file() and selector.is_testable_bin(path.name):
            bins.append(path)
    return sorted(bins)


def resolve_model_names(model_names: list[str], remote_data: list[dict[str, Any]]) -> list[str]:
    if len(model_names) == 1 and model_names[0].lower() == "all":
        return [e["model_name"] for e in remote_data]
    return [normalize_model_name(n) for n in model_names]


def build_result_files(local_entry: dict[str, Any]) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    for file_entry in local_entry.get("files", []):
        result: dict[str, Any] = {"path": file_entry["path"]}
        if "inputs" in file_entry:
            result["inputs"] = file_entry["inputs"]
        if "outputs" in file_entry:
            result["outputs"] = file_entry["outputs"]
        files.append(result)
    return files


def merge_io_into_files(
    files: list[dict[str, Any]],
    io_by_path: dict[str, dict[str, list[dict[str, str]]]],
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for file_entry in files:
        updated = dict(file_entry)
        io_info = io_by_path.get(file_entry["path"])
        if io_info:
            updated["inputs"] = io_info["inputs"]
            updated["outputs"] = io_info["outputs"]
        merged.append(updated)
    return merged


def build_remote_files(remote_entry: dict[str, Any]) -> list[dict[str, str]]:
    return [{"path": f["path"]} for f in remote_entry.get("files", [])]


def build_query_files(
    downloaded: bool,
    local_entry: dict[str, Any] | None,
    remote_entry: dict[str, Any] | None,
) -> list[dict[str, str]]:
    if downloaded and local_entry:
        return build_result_files(local_entry)
    if remote_entry:
        return build_remote_files(remote_entry)
    return []


def build_benchmarks(local_entry: dict[str, Any]) -> list[dict[str, str]]:
    return local_entry.get("benchmarks", [])


def mark_local_online_status(
    local_data: dict[str, Any],
    model_name: str,
    online: bool,
) -> dict[str, Any] | None:
    local_entry = local_data.get(model_name)
    if local_entry is None:
        return None
    updated = {**local_entry, "online": online}
    local_data[model_name] = updated
    return updated


def build_offline_query_result(
    model_name: str,
    local_entry: dict[str, Any] | None,
    catalog_warning: str | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "model_name": model_name,
        "online": False,
        "result": build_query_result_field(
            catalog_warning, online=False, model_name=model_name
        ),
        "last_modified": local_entry.get("last_modified", "") if local_entry else "",
        "downloaded": local_entry is not None,
        "latest": False,
        "files": build_query_files(local_entry is not None, local_entry, None),
        "benchmarks": build_benchmarks(local_entry) if local_entry else [],
        **extract_metadata_from_entry(local_entry),
    }
    return entry


def build_offline_sync_result(
    model_name: str,
    local_entry: dict[str, Any] | None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "model_name": model_name,
        "online": False,
        "result": f"Model not found in remote catalog: {model_name}",
        "last_modified": local_entry.get("last_modified", "") if local_entry else "",
        "files": build_result_files(local_entry) if local_entry else [],
        "benchmarks": build_benchmarks(local_entry) if local_entry else [],
        "added_files": [],
        "removed_files": [],
        **extract_metadata_from_entry(local_entry),
    }
    return entry


def repo_path_from_local(local_rel_path: str, model_name: str) -> str:
    prefix = f"{short_model_name(model_name)}/"
    if local_rel_path.startswith(prefix):
        return local_rel_path[len(prefix):]
    return Path(local_rel_path).name


def diff_model_files(
    remote_entry: dict[str, Any],
    local_entry: dict[str, Any] | None,
    model_name: str,
) -> tuple[set[str], set[str], set[str]]:
    remote_paths = {f["path"] for f in remote_entry.get("files", [])}
    if local_entry is None:
        return remote_paths, set(), set()

    local_paths = {
        repo_path_from_local(f["path"], model_name) for f in local_entry.get("files", [])
    }
    added = remote_paths - local_paths
    removed = local_paths - remote_paths
    unchanged = remote_paths & local_paths
    return added, removed, unchanged


def remove_local_files(
    model_name: str,
    removed_repo_paths: set[str],
    local_entry: dict[str, Any],
    output_dir: Path,
    selector: FileSelector,
    status: RunStatus,
) -> list[dict[str, str]]:
    removed_records: list[dict[str, str]] = []

    for file_entry in local_entry.get("files", []):
        local_rel = file_entry["path"]
        repo_path = repo_path_from_local(local_rel, model_name)
        if repo_path not in removed_repo_paths:
            continue

        abs_path = output_dir / local_rel
        try:
            if abs_path.is_file():
                abs_path.unlink()
                log(f"Removed local file {abs_path}")

            if selector.is_chipset_archive(repo_path):
                extract_dir = output_dir / Path(local_rel).with_name(
                    archive_stem(Path(local_rel).name)
                )
                if extract_dir.is_dir():
                    shutil.rmtree(extract_dir)
                    log(f"Removed extracted directory {extract_dir}")
        except OSError as exc:
            status.error(f"Failed to remove {abs_path}: {exc}")
            continue

        removed_records.append({"path": local_rel})

    return removed_records


def run_model_benchmarks(
    model_name: str,
    final_files: list[dict[str, Any]],
    local_registry: LocalRegistry,
    selector: FileSelector,
    output_dir: Path,
    benchmarker: BenchmarkRunner,
    status: RunStatus,
) -> tuple[list[dict[str, str]], dict[str, dict[str, list[dict[str, str]]]], str]:
    benchmarks: list[dict[str, str]] = []
    io_by_path: dict[str, dict[str, list[dict[str, str]]]] = {}
    failures: list[str] = []
    model_dir = local_registry.model_dir(model_name)

    has_archives = any(
        selector.is_chipset_archive(repo_path_from_local(f["path"], model_name))
        for f in final_files
    )
    search_root = model_dir
    testable_bins = find_testable_bins(search_root, selector)

    if has_archives and not testable_bins:
        return benchmarks, io_by_path, SYNC_RESULT_SUCCESS

    for bin_path in testable_bins:
        rel_path = local_registry.rel_path(bin_path)

        io_info, io_failure = benchmarker.probe_io(bin_path)
        if io_info:
            io_by_path[rel_path] = io_info
        if io_failure:
            failures.append(io_failure)

        metrics, failure = benchmarker.benchmark_bin(bin_path)
        if metrics:
            benchmarks.append(
                {
                    "path": rel_path,
                    **metrics,
                }
            )
        if failure:
            failures.append(failure)

    if not testable_bins or (len(benchmarks) == len(testable_bins) and not failures):
        return benchmarks, io_by_path, SYNC_RESULT_SUCCESS

    if failures:
        unique_failures = list(dict.fromkeys(failures))
        result = "; ".join(unique_failures)
    else:
        result = (
            f"Benchmark incomplete for {model_name}: "
            f"{len(benchmarks)}/{len(testable_bins)} files succeeded"
        )
    status.error(result)
    return benchmarks, io_by_path, result


def query_models(
    model_names: list[str],
    remote_data: list[dict[str, Any]],
    local_registry: LocalRegistry,
    output_dir: Path,
    status: RunStatus,
    catalog_warning: str | None = None,
) -> list[dict[str, Any]]:
    local_data = local_registry.load()
    results: list[dict[str, Any]] = []

    for model_name in model_names:
        remote_entry = next((e for e in remote_data if e["model_name"] == model_name), None)
        if remote_entry is None:
            status.error(f"Model not found in remote catalog: {model_name}")
            local_entry = mark_local_online_status(local_data, model_name, online=False)
            results.append(
                build_offline_query_result(model_name, local_entry, catalog_warning)
            )
            continue

        local_entry = local_data.get(model_name)
        downloaded = local_entry is not None
        latest = (
            downloaded
            and local_entry.get("last_modified") == remote_entry["last_modified"]
        )
        if downloaded:
            mark_local_online_status(local_data, model_name, online=True)

        entry: dict[str, Any] = {
            "model_name": model_name,
            "online": True,
            "result": build_query_result_field(
                catalog_warning, online=True, model_name=model_name
            ),
            "last_modified": remote_entry["last_modified"],
            "downloaded": downloaded,
            "latest": latest,
            "files": build_query_files(downloaded, local_entry, remote_entry),
            "benchmarks": build_benchmarks(local_entry) if local_entry else [],
            **extract_metadata_from_entry(local_entry),
        }
        results.append(entry)

    local_registry.save(local_data)
    save_json(output_dir / QUERY_RESULT_JSON, results)
    log(f"Wrote query results to {output_dir / QUERY_RESULT_JSON}")
    return results


def query_models_unreachable(
    model_names: list[str],
    local_registry: LocalRegistry,
    output_dir: Path,
    reason: str,
) -> list[dict[str, Any]]:
    """Write query_result when the remote catalog is completely unavailable."""
    local_data = local_registry.load()
    results: list[dict[str, Any]] = []
    for model_name in model_names:
        local_entry = local_data.get(model_name)
        entry: dict[str, Any] = {
            "model_name": model_name,
            "online": False,
            "result": reason,
            "last_modified": local_entry.get("last_modified", "") if local_entry else "",
            "downloaded": local_entry is not None,
            "latest": False,
            "files": build_result_files(local_entry) if local_entry else [],
            "benchmarks": build_benchmarks(local_entry) if local_entry else [],
            **extract_metadata_from_entry(local_entry),
        }
        results.append(entry)
    save_json(output_dir / QUERY_RESULT_JSON, results)
    log(f"Wrote query results to {output_dir / QUERY_RESULT_JSON}")
    return results


def download_model_files(
    model_name: str,
    remote_entry: dict[str, Any],
    endpoint: str,
    local_registry: LocalRegistry,
    selector: FileSelector,
    status: RunStatus,
    repo_paths: set[str] | None = None,
) -> list[dict[str, str]]:
    model_dir = local_registry.model_dir(model_name)
    model_dir.mkdir(parents=True, exist_ok=True)
    downloaded_files: list[dict[str, str]] = []

    file_entries = remote_entry["files"]
    if repo_paths is not None:
        file_entries = [f for f in file_entries if f["path"] in repo_paths]

    for file_entry in file_entries:
        repo_path = file_entry["path"]
        log(f"Downloading {model_name}/{repo_path} ...")
        local_file = hf_hub_download(
            repo_id=model_name,
            filename=repo_path,
            local_dir=str(model_dir),
            local_dir_use_symlinks=False,
            endpoint=endpoint,
        )
        local_path = Path(local_file)
        downloaded_files.append(
            {
                "path": local_registry.rel_path(local_path),
                "sha256": sha256_file(local_path),
            }
        )

        if selector.is_chipset_archive(repo_path):
            extract_archive(local_path, status)

    return downloaded_files


def sync_models(
    model_names: list[str],
    remote_data: list[dict[str, Any]],
    local_registry: LocalRegistry,
    selector: FileSelector,
    endpoint: str,
    output_dir: Path,
    status: RunStatus,
) -> list[dict[str, Any]]:
    local_data = local_registry.load()
    benchmarker = BenchmarkRunner(status)
    results: list[dict[str, Any]] = []

    for model_name in model_names:
        remote_entry = next((e for e in remote_data if e["model_name"] == model_name), None)
        if remote_entry is None:
            status.error(f"Model not found in remote catalog: {model_name}")
            local_entry = mark_local_online_status(local_data, model_name, online=False)
            results.append(build_offline_sync_result(model_name, local_entry))
            continue

        local_entry = local_data.get(model_name)
        is_first_download = local_entry is None
        added_repo, removed_repo, unchanged_repo = diff_model_files(
            remote_entry, local_entry, model_name
        )
        files_changed = bool(added_repo or removed_repo)
        is_up_to_date = (
            local_entry is not None
            and not files_changed
            and local_entry.get("last_modified") == remote_entry["last_modified"]
        )

        if is_up_to_date:
            log(f"Model {model_name} is already up to date.")
            mark_local_online_status(local_data, model_name, online=True)
            results.append(
                {
                    "model_name": model_name,
                    "online": True,
                    "result": SYNC_RESULT_SUCCESS,
                    "last_modified": local_entry["last_modified"],
                    "files": build_result_files(local_entry),
                    "benchmarks": build_benchmarks(local_entry),
                    "added_files": [],
                    "removed_files": [],
                    **extract_metadata_from_entry(local_entry),
                }
            )
            continue

        if local_entry is not None and not files_changed:
            mark_local_online_status(local_data, model_name, online=True)
            updated_entry = {
                **local_entry,
                "online": True,
                "last_modified": remote_entry["last_modified"],
            }
            local_data[model_name] = updated_entry
            results.append(
                {
                    "model_name": model_name,
                    "online": True,
                    "result": SYNC_RESULT_SUCCESS,
                    "last_modified": remote_entry["last_modified"],
                    "files": build_result_files(updated_entry),
                    "benchmarks": build_benchmarks(updated_entry),
                    "added_files": [],
                    "removed_files": [],
                    **extract_metadata_from_entry(updated_entry),
                }
            )
            log(f"Updated metadata for {model_name} (no file changes).")
            continue

        removed_files: list[dict[str, str]] = []
        if local_entry and removed_repo:
            removed_files = remove_local_files(
                model_name, removed_repo, local_entry, output_dir, selector, status
            )

        try:
            download_paths = added_repo if local_entry is not None else None
            added_file_entries = download_model_files(
                model_name,
                remote_entry,
                endpoint,
                local_registry,
                selector,
                status,
                repo_paths=download_paths,
            )
        except Exception as exc:
            status.error(f"Failed to download {model_name}: {exc}")
            results.append(
                {
                    "model_name": model_name,
                    "online": True,
                    "result": f"Failed to download {model_name}: {exc}",
                    "last_modified": remote_entry["last_modified"],
                    "files": build_result_files(local_entry) if local_entry else [],
                    "benchmarks": build_benchmarks(local_entry) if local_entry else [],
                    "added_files": [],
                    "removed_files": removed_files,
                }
            )
            continue

        final_files: list[dict[str, str]] = []
        if local_entry:
            for file_entry in local_entry["files"]:
                if repo_path_from_local(file_entry["path"], model_name) in unchanged_repo:
                    final_files.append(file_entry)
        final_files.extend(added_file_entries)

        benchmarks, io_by_path, sync_result = run_model_benchmarks(
            model_name,
            final_files,
            local_registry,
            selector,
            output_dir,
            benchmarker,
            status,
        )
        final_files = merge_io_into_files(final_files, io_by_path)

        new_entry: dict[str, Any] = {
            "online": True,
            "last_modified": remote_entry["last_modified"],
            "files": final_files,
            "benchmarks": benchmarks,
        }
        apply_extract_metadata(new_entry, final_files, model_name, selector)

        local_data[model_name] = new_entry

        result_entry: dict[str, Any] = {
            "model_name": model_name,
            "online": True,
            "result": sync_result,
            "last_modified": remote_entry["last_modified"],
            "files": build_result_files(new_entry),
            "benchmarks": benchmarks,
            "added_files": (
                []
                if is_first_download
                else build_result_files({"files": added_file_entries})
            ),
            "removed_files": removed_files,
            **extract_metadata_from_entry(new_entry),
        }
        results.append(result_entry)
        if sync_result == SYNC_RESULT_SUCCESS:
            log(f"Synced {model_name} successfully.")
        else:
            status.error(f"Sync completed with errors for {model_name}.")

    local_registry.save(local_data)
    save_json(output_dir / SYNC_RESULT_JSON, results)
    log(f"Wrote sync results to {output_dir / SYNC_RESULT_JSON}")
    return results


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Manage Ambarella Model Garden models: query HuggingFace and local "
            "metadata, sync models, and benchmark inference performance."
        )
    )
    parser.add_argument(
        "--chipset",
        required=True,
        help=(
            "Chip prefix for file selection (e.g. cv72, n1-655). "
            "Typically pass \"$AMBARELLA_ARCH\". Underscores are normalized to hyphens."
        ),
    )
    parser.add_argument(
        "--model_names",
        nargs="+",
        default=[],
        help='One or more model names without the Ambarella/ prefix, or "all".',
    )
    parser.add_argument(
        "--query",
        action="store_true",
        help="Query remote and local model information.",
    )
    parser.add_argument(
        "--sync",
        action="store_true",
        help="Sync models from HuggingFace and run benchmarks.",
    )
    parser.add_argument(
        "--output_dir",
        required=True,
        help="Directory for model storage and JSON metadata files.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    status = RunStatus()
    try:
        return _main(args := parse_args(argv), status)
    except Exception as exc:
        status.error(f"Unhandled error: {exc}")
        return status.exit_code


def _main(args: argparse.Namespace, status: RunStatus) -> int:
    if not args.query and not args.sync:
        status.error("At least one of --query or --sync is required.")
        return status.exit_code

    if not args.model_names:
        status.error('--model_names is required (use "all" for every model in remote catalog).')
        return status.exit_code

    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    chipset = normalize_chipset(args.chipset)

    endpoint = resolve_hf_endpoint(status)
    if endpoint is None and not args.query:
        return status.exit_code
    if endpoint is None and args.sync:
        status.error(f"{HF_UNREACHABLE_MSG}; cannot sync without network.")

    catalog = RemoteCatalog(output_dir, endpoint, chipset)
    catalog_warning: str | None = None
    remote_data: list[dict[str, Any]] = []

    try:
        remote_data, catalog_warning = catalog.load(status)
    except FileNotFoundError:
        if not args.query:
            return status.exit_code
        if len(args.model_names) == 1 and args.model_names[0].lower() == "all":
            status.error(f'{HF_UNREACHABLE_NO_CACHE}; cannot resolve "all".')
            return status.exit_code
        unreachable_names = [normalize_model_name(n) for n in args.model_names]
        local_registry = LocalRegistry(output_dir)
        query_models_unreachable(
            unreachable_names, local_registry, output_dir, HF_UNREACHABLE_NO_CACHE
        )
        return status.exit_code

    model_names = resolve_model_names(args.model_names, remote_data)
    local_registry = LocalRegistry(output_dir)

    if args.query:
        query_models(
            model_names,
            remote_data,
            local_registry,
            output_dir,
            status,
            catalog_warning=catalog_warning,
        )

    if args.sync:
        if endpoint is None:
            return status.exit_code
        selector = FileSelector(chipset)
        sync_models(
            model_names,
            remote_data,
            local_registry,
            selector,
            endpoint,
            output_dir,
            status,
        )

    if not status.had_error:
        log(f"Output dir: {output_dir}")

    return status.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
