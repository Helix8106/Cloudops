"""Read-only server audit collectors used by the CloudOps agent.

Every collector runs commands without changing system state. Each section is
independent: a failure in one section returns {"ok": False, "note": ...}
without breaking the rest of the audit.
"""

import json
import platform
import re
import shutil
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil


def _run(args, timeout):
    kwargs = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "stdin": subprocess.DEVNULL,
    }
    if platform.system() == "Windows":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(args, **kwargs)


def _safe(fn):
    try:
        result = fn()
        return result if isinstance(result, dict) else {"ok": False, "note": "Invalid audit section"}
    except Exception as exc:
        return {"ok": False, "note": f"{type(exc).__name__}: {exc}"[:200]}


def _first_line(text):
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line[:200]
    return ""


# ---- OS ----

def _os():
    name = ""
    if platform.system() == "Linux":
        try:
            text = Path("/etc/os-release").read_text(encoding="utf-8", errors="replace")
            for line in text.splitlines():
                if line.startswith("PRETTY_NAME="):
                    name = line.split("=", 1)[1].strip().strip('"')
                    break
        except OSError:
            pass
    if not name:
        name = f"{platform.system()} {platform.release()}".strip()
    try:
        uptime = max(0, int(time.time() - psutil.boot_time()))
    except Exception:
        uptime = 0
    return {
        "ok": True,
        "name": name[:120],
        "system": platform.system()[:40],
        "release": platform.release()[:120],
        "arch": platform.machine()[:40],
        "uptime": uptime,
    }


# ---- OS updates ----

def _linux_updates():
    if shutil.which("apt"):
        proc = _run(["apt", "list", "--upgradable"], 15)
        packages = []
        for line in proc.stdout.splitlines():
            if "upgradable from:" not in line:
                continue
            parts = line.split()
            if not parts:
                continue
            name = parts[0].split("/", 1)[0]
            version = parts[1] if len(parts) > 1 else ""
            packages.append(f"{name} {version}".strip())
        if proc.returncode != 0 and not packages:
            return {"ok": False, "source": "apt", "count": 0, "packages": [],
                    "note": _first_line(proc.stderr) or "apt failed"}
        return {"ok": True, "source": "apt", "count": len(packages),
                "packages": packages[:100], "note": ""}

    if shutil.which("dnf") or shutil.which("yum"):
        cmd = "dnf" if shutil.which("dnf") else "yum"
        proc = _run([cmd, "-q", "check-update"], 20)
        packages = []
        for line in proc.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 3 and "." in parts[0] and not line.strip().endswith(":"):
                packages.append(f"{parts[0]} {parts[1]}")
        if proc.returncode in (0, 100):
            return {"ok": True, "source": cmd, "count": len(packages),
                    "packages": packages[:100], "note": ""}
        if packages:
            return {"ok": True, "source": cmd, "count": len(packages),
                    "packages": packages[:100], "note": ""}
        return {"ok": False, "source": cmd, "count": 0, "packages": [],
                "note": _first_line(proc.stderr) or f"{cmd} check-update failed"}

    if shutil.which("zypper"):
        proc = _run(["zypper", "--non-interactive", "--quiet", "list-updates"], 20)
        packages = []
        for line in proc.stdout.splitlines():
            if not line.lstrip().startswith("v"):
                continue
            parts = [p.strip() for p in line.split("|")]
            if len(parts) >= 5:
                packages.append(f"{parts[2]} {parts[4]}".strip())
        if proc.returncode != 0 and not packages:
            return {"ok": False, "source": "zypper", "count": 0, "packages": [],
                    "note": _first_line(proc.stderr) or "zypper failed"}
        return {"ok": True, "source": "zypper", "count": len(packages),
                "packages": packages[:100], "note": ""}

    if shutil.which("pacman"):
        proc = _run(["pacman", "-Qu"], 15)
        packages = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        if proc.returncode not in (0, 1) and not packages:
            return {"ok": False, "source": "pacman", "count": 0, "packages": [],
                    "note": _first_line(proc.stderr) or "pacman failed"}
        return {"ok": True, "source": "pacman", "count": len(packages),
                "packages": packages[:100], "note": ""}

    if shutil.which("apk"):
        proc = _run(["apk", "version", "-l", "<"], 15)
        packages = [line.strip() for line in proc.stdout.splitlines()
                    if "<" in line and not line.strip().lower().startswith("installed")]
        if proc.returncode != 0 and not packages:
            return {"ok": False, "source": "apk", "count": 0, "packages": [],
                    "note": _first_line(proc.stderr) or "apk failed"}
        return {"ok": True, "source": "apk", "count": len(packages),
                "packages": packages[:100], "note": ""}

    return {"ok": False, "source": "none", "count": 0, "packages": [],
            "note": "No supported package manager found"}


def _windows_updates():
    if not shutil.which("winget"):
        return {"ok": False, "source": "winget", "count": 0, "packages": [],
                "note": "winget not found; update check unavailable"}
    proc = _run(
        ["winget", "upgrade", "--include-unknown", "--disable-interactivity",
         "--accept-source-agreements"], 25)
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", (proc.stdout or "") + "\n" + (proc.stderr or ""))
    lines = [line.rstrip() for line in text.splitlines()]
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^\s*-{5,}\s*$", line):
            start = i + 1
            break
    packages = []
    if start is not None:
        for line in lines[start:]:
            stripped = line.strip()
            if not stripped:
                break
            if re.match(r"^\d+\s+\S+.*available", stripped, re.I):
                break
            cols = [c.strip() for c in re.split(r"\s{2,}", stripped) if c.strip()]
            if len(cols) >= 3:
                packages.append(" ".join(cols[:2])[:120])
    low = text.lower()
    if start is None:
        if ("no installed package found" in low or "no applicable update found" in low
                or "no updates available" in low or "no newer package versions" in low):
            return {"ok": True, "source": "winget", "count": 0, "packages": [], "note": ""}
        if proc.returncode != 0:
            return {"ok": False, "source": "winget", "count": 0, "packages": [],
                    "note": _first_line(proc.stderr or proc.stdout) or "winget failed"}
    return {"ok": True, "source": "winget", "count": len(packages),
            "packages": packages[:100], "note": ""}


def _updates():
    if platform.system() == "Windows":
        return _windows_updates()
    return _linux_updates()


# ---- firewall ----

def _linux_firewall():
    if shutil.which("systemctl"):
        proc = _run(["systemctl", "is-active", "firewalld"], 5)
        if (proc.stdout or "").strip() == "active":
            return {"ok": True, "active": True, "provider": "firewalld",
                    "detail": "firewalld is active", "profiles": []}

    if shutil.which("ufw"):
        proc = _run(["ufw", "status"], 5)
        out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        if re.search(r"Status:\s*active", out, re.I):
            detail = "Status: active"
            return {"ok": True, "active": True, "provider": "ufw",
                    "detail": detail, "profiles": []}
        if re.search(r"Status:\s*inactive", out, re.I):
            return {"ok": True, "active": False, "provider": "ufw",
                    "detail": "Status: inactive", "profiles": []}
        try:
            conf = Path("/etc/ufw/ufw.conf").read_text(encoding="utf-8", errors="replace")
        except OSError:
            conf = ""
        if re.search(r"^\s*ENABLED\s*=\s*\"?yes\"?", conf, re.I | re.M):
            return {"ok": True, "active": True, "provider": "ufw",
                    "detail": "Enabled in /etc/ufw/ufw.conf (live status needs root)",
                    "profiles": []}
        if re.search(r"^\s*ENABLED\s*=\s*\"?no\"?", conf, re.I | re.M):
            return {"ok": True, "active": False, "provider": "ufw",
                    "detail": "Disabled in /etc/ufw/ufw.conf", "profiles": []}
        return {"ok": False, "active": None, "provider": "ufw",
                "detail": "Could not read ufw status (needs root)", "profiles": []}

    if shutil.which("nft"):
        proc = _run(["nft", "list", "ruleset"], 5)
        if proc.returncode == 0:
            has_rules = bool((proc.stdout or "").strip())
            return {"ok": True, "active": has_rules, "provider": "nftables",
                    "detail": "Rules present" if has_rules else "No nftables rules",
                    "profiles": []}
        return {"ok": False, "active": None, "provider": "nftables",
                "detail": "Could not read nftables rules (needs root)", "profiles": []}

    return {"ok": True, "active": None, "provider": "unknown",
            "detail": "No supported firewall detected", "profiles": []}


def _windows_firewall():
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "Get-NetFirewallProfile | Select-Object Name,Enabled | ConvertTo-Json -Compress")
    proc = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], 12)
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return {"ok": False, "active": None, "provider": "Windows Firewall",
                "detail": _first_line(proc.stderr) or "Could not read firewall profiles",
                "profiles": []}
    data = json.loads(proc.stdout)
    if isinstance(data, dict):
        data = [data]
    profiles = [{"name": str(p.get("Name", "")), "enabled": bool(p.get("Enabled"))}
                for p in data if isinstance(p, dict)]
    active = all(p["enabled"] for p in profiles) if profiles else None
    detail = ", ".join(f"{p['name']}: {'On' if p['enabled'] else 'Off'}" for p in profiles)
    return {"ok": True, "active": active, "provider": "Windows Firewall",
            "detail": detail or "No firewall profiles found", "profiles": profiles}


def _firewall():
    if platform.system() == "Windows":
        return _windows_firewall()
    return _linux_firewall()


# ---- services ----

def _linux_services():
    if not shutil.which("systemctl"):
        return {"ok": False, "manager": "none", "running_count": 0, "running": [],
                "failed_count": 0, "failed": [], "note": "systemctl not found"}
    running = _run(["systemctl", "list-units", "--type=service", "--state=running",
                    "--no-legend", "--no-pager", "--plain"], 8)
    failed = _run(["systemctl", "list-units", "--type=service", "--state=failed",
                   "--no-legend", "--no-pager", "--plain"], 8)
    combined_err = f"{running.stderr or ''}\n{failed.stderr or ''}"
    if "not been booted with systemd" in combined_err.lower():
        return {"ok": False, "manager": "systemd", "running_count": 0, "running": [],
                "failed_count": 0, "failed": [], "note": "systemd is not running on this host"}
    if running.returncode != 0 and not (running.stdout or "").strip():
        return {"ok": False, "manager": "systemd", "running_count": 0, "running": [],
                "failed_count": 0, "failed": [],
                "note": _first_line(running.stderr) or "systemctl failed"}

    def names(proc):
        result = []
        for line in (proc.stdout or "").splitlines():
            parts = line.replace("●", " ").split()
            if parts and not parts[0].startswith("LOAD"):
                result.append(parts[0])
        return result

    run_names = names(running)
    fail_names = names(failed)
    return {"ok": True, "manager": "systemd", "running_count": len(run_names),
            "running": run_names[:80], "failed_count": len(fail_names),
            "failed": fail_names[:20], "note": ""}


def _windows_services():
    if not hasattr(psutil, "win_service_iter"):
        return {"ok": False, "manager": "windows", "running_count": 0, "running": [],
                "failed_count": 0, "failed": [], "note": "Service listing unavailable"}
    running, stopped_auto = [], []
    for service in psutil.win_service_iter():
        try:
            info = service.as_dict()
        except Exception:
            continue
        name = str(info.get("name") or "")
        status = str(info.get("status") or "")
        start = str(info.get("start_type") or "")
        if status == "running":
            running.append(name)
        elif status == "stopped" and start == "automatic":
            stopped_auto.append(name)
    return {"ok": True, "manager": "windows", "running_count": len(running),
            "running": sorted(running)[:80], "failed_count": len(stopped_auto),
            "failed": sorted(stopped_auto)[:20],
            "note": "Stopped automatic services may use trigger-start"}


def _services():
    if platform.system() == "Windows":
        return _windows_services()
    return _linux_services()


# ---- docker ----

def _docker():
    if not shutil.which("docker"):
        return {"ok": True, "available": False, "running": 0, "stopped": 0,
                "containers": [], "note": "Docker is not installed"}
    proc = _run(["docker", "ps", "-a", "--format", "{{json .}}"], 8)
    if proc.returncode != 0:
        return {"ok": False, "available": True, "running": 0, "stopped": 0,
                "containers": [], "note": _first_line(proc.stderr or proc.stdout)
                or "docker ps failed"}
    containers = []
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        name = str(item.get("Names") or "")[:80]
        image = str(item.get("Image") or "")[:100]
        status = str(item.get("Status") or "")[:100]
        state = str(item.get("State") or "").lower()
        if not state:
            low = status.lower()
            state = "running" if low.startswith("up") else low.split()[0] if low else "unknown"
        containers.append({"name": name, "image": image, "state": state, "status": status})
    running = sum(1 for c in containers if c["state"] == "running")
    return {"ok": True, "available": True, "running": running,
            "stopped": len(containers) - running, "total": len(containers),
            "containers": containers[:50], "note": ""}


# ---- logs ----

def _linux_logs():
    if shutil.which("journalctl"):
        proc = _run(["journalctl", "-p", "err", "-n", "12", "--no-pager", "-o", "short-iso"], 8)
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        limited = ("insufficient permissions" in (out + err).lower()
                   or "not seeing messages" in (out + err).lower()
                   or "no journal files were found" in (out + err).lower())
        if proc.returncode == 0 and not limited:
            lines = []
            for line in out.splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("-- "):
                    continue
                lines.append(stripped[:300])
            lines = lines[-12:]
            return {"ok": True, "source": "journalctl (priority err)",
                    "lines": lines, "note": "" if lines else "No recent errors"}
    for path in ("/var/log/syslog", "/var/log/messages", "/var/log/system.log"):
        try:
            with open(path, "rb") as handle:
                handle.seek(0, 2)
                size = handle.tell()
                handle.seek(max(0, size - 65536))
                text = handle.read().decode("utf-8", "replace")
        except OSError:
            continue
        lines = []
        for line in text.splitlines():
            if re.search(r"(?i)\b(error|err|crit|critical|fail|failed|panic|emerg|alert)\b", line):
                lines.append(line.strip()[:300])
        lines = lines[-12:]
        return {"ok": True, "source": path, "lines": lines,
                "note": "" if lines else "No recent errors"}
    return {"ok": False, "source": "none", "lines": [],
            "note": "No readable system logs (needs systemd-journal/adm group or root)"}


def _windows_logs():
    script = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
        "$ev = @(Get-WinEvent -FilterHashtable @{LogName='System'; Level=1,2; "
        "StartTime=(Get-Date).AddHours(-24)} -MaxEvents 12 -ErrorAction SilentlyContinue); "
        "$out = @($ev | ForEach-Object { [pscustomobject]@{ t = $_.TimeCreated.ToString('yyyy-MM-dd HH:mm'); "
        "s = $_.ProviderName; m = ($_.Message -replace '\\s+',' ') } }); "
        "ConvertTo-Json -InputObject $out -Compress"
    )
    proc = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], 15)
    if proc.returncode != 0:
        return {"ok": False, "source": "Windows System event log", "lines": [],
                "note": _first_line(proc.stderr) or "Get-WinEvent failed"}
    text = (proc.stdout or "").strip() or "[]"
    items = json.loads(text)
    if isinstance(items, dict):
        items = [items]
    lines = []
    for item in items[:12] if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        stamp = str(item.get("t") or "").strip()
        source = str(item.get("s") or "").strip()
        message = " ".join(str(item.get("m") or "").split())
        line = f"{stamp} [{source}] {message}".strip()
        if line:
            lines.append(line[:300])
    return {"ok": True, "source": "Windows System event log (errors, 24h)",
            "lines": lines, "note": "" if lines else "No recent errors"}


def _logs():
    if platform.system() == "Windows":
        return _windows_logs()
    return _linux_logs()


COLLECTORS = (
    ("os", _os),
    ("updates", _updates),
    ("firewall", _firewall),
    ("services", _services),
    ("docker", _docker),
    ("logs", _logs),
)


def collect():
    """Collect all read-only audit sections in parallel."""
    sections = {}
    with ThreadPoolExecutor(max_workers=len(COLLECTORS)) as pool:
        futures = {name: pool.submit(_safe, fn) for name, fn in COLLECTORS}
        for name, future in futures.items():
            sections[name] = future.result()
    return {"server": socket.gethostname(), "collected_at": time.time(), **sections}
