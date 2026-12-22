import base64
import concurrent.futures as cf
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import extract

MIN_SPEED = float(os.environ.get("MIN_SPEED_MBPS", "2")) * 1000000
SPEED_CANDIDATES = int(os.environ.get("SPEED_CANDIDATES", "300"))
MAX_KEEP = int(os.environ.get("MAX_KEEP", "200"))
DL_BYTES = int(os.environ.get("DL_BYTES", "3000000"))
INSTANCES = int(os.environ.get("INSTANCES", "8"))
UDP_PROTOS = ("hysteria2", "hy2", "hysteria", "tuic")


def log(msg):
    print(msg, flush=True)


def host_port(link):
    host = extract.node_host(link)
    if not host:
        return None, None
    try:
        rest = link.split("://", 1)[1]
        if link.startswith("vmess://"):
            data = extract._vmess_json(link)
            if data:
                return str(data.get("add") or host), int(data.get("port") or 0) or None
        authority = rest.split("/")[0].split("?")[0].split("#")[0]
        if "@" in authority:
            authority = authority.rsplit("@", 1)[1]
        if authority.startswith("["):
            port = authority.rsplit("]:", 1)[1]
        else:
            port = authority.rsplit(":", 1)[1]
        return host, int(port)
    except Exception:
        return host, None


def tcp_ok(item):
    link, host, port = item
    proto = link.split("://", 1)[0].lower()
    if proto in UDP_PROTOS:
        return True
    if not host or not port:
        return False
    try:
        with socket.create_connection((host, port), timeout=3):
            return True
    except Exception:
        return False


def proxies_section(clash_text):
    lines = clash_text.splitlines()
    out = []
    inside = False
    for line in lines:
        if line.startswith("proxies:"):
            inside = True
            continue
        if inside and line.startswith("proxy-groups:"):
            break
        if inside and line.startswith("  - {"):
            out.append(line)
    return out


def build_config(proxy_lines, names, mixed_port, ctrl_port):
    names_json = json.dumps(names, ensure_ascii=False)
    return "\n".join([
        "mixed-port: %d" % mixed_port,
        "allow-lan: false",
        "mode: global",
        "log-level: silent",
        "external-controller: 127.0.0.1:%d" % ctrl_port,
        "",
        "proxies:",
    ] + proxy_lines + [
        "",
        "proxy-groups:",
        '  - {name: "PROXY", type: select, proxies: %s}' % names_json,
        "",
    ])


def api(ctrl_port, method, path, body=None, timeout=10):
    req = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (ctrl_port, path),
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return json.loads(raw) if raw else {}


def sanitize(proxy_lines, names):
    lines = list(proxy_lines)
    kept = list(names)
    for _ in range(300):
        with open("mihomo-check.yaml", "w", encoding="utf-8") as f:
            f.write(build_config(lines, kept, 17890, 19090))
        proc = subprocess.run(["./mihomo", "-t", "-f", "mihomo-check.yaml"],
                              capture_output=True, text=True, timeout=60)
        if proc.returncode == 0:
            return lines, kept
        m = re.search(r"proxy (\d+):", proc.stdout + proc.stderr)
        if not m:
            log("mihomo config check failed: %s" % (proc.stdout + proc.stderr)[-500:])
            raise RuntimeError("mihomo config invalid")
        idx = int(m.group(1))
        if idx >= len(lines):
            raise RuntimeError("mihomo config invalid at %d" % idx)
        del lines[idx]
        del kept[idx]
    raise RuntimeError("too many invalid proxies")


def wait_ready(ctrl_port, proc):
    for _ in range(60):
        if proc.poll() is not None:
            raise RuntimeError("mihomo exited %s" % proc.returncode)
        try:
            api(ctrl_port, "GET", "/version", timeout=2)
            return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("mihomo not ready on %d" % ctrl_port)


def delay_of(args):
    ctrl_port, name = args
    try:
        q = urllib.parse.urlencode({
            "timeout": 5000,
            "url": "http://www.gstatic.com/generate_204",
        })
        data = api(ctrl_port, "GET",
                   "/proxies/%s/delay?%s" % (urllib.parse.quote(name, safe=""), q),
                   timeout=8)
        return name, int(data.get("delay") or 0)
    except Exception:
        return name, 0


def speed_of(args):
    idx, name, mixed_port, ctrl_port = args
    try:
        api(ctrl_port, "PUT", "/proxies/PROXY", {"name": name}, timeout=5)
    except Exception:
        return name, 0.0
    url = "https://speed.cloudflare.com/__down?bytes=%d" % DL_BYTES
    cmd = [
        "curl", "-s", "-o", "/dev/null",
        "-x", "http://127.0.0.1:%d" % mixed_port,
        "--connect-timeout", "5", "--max-time", "20",
        "-w", "%{size_download} %{time_total} %{http_code}",
        url,
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout
        size_s, time_s, code_s = out.split()
        size, elapsed, code = float(size_s), float(time_s), int(code_s)
        if code != 200 or size < DL_BYTES * 0.9 or elapsed <= 0:
            return name, 0.0
        return name, size / elapsed
    except Exception:
        return name, 0.0


def main():
    links = []
    seen = set()
    with open("links.txt", encoding="utf-8", errors="ignore") as f:
        for line in f:
            link = line.strip()
            if "://" not in link:
                continue
            host, port = host_port(link)
            key = (link.split("://", 1)[0].lower(), host, port)
            if not host or key in seen:
                continue
            seen.add(key)
            links.append((link, host, port))
    log("deduped: %d" % len(links))

    with cf.ThreadPoolExecutor(max_workers=800) as ex:
        alive = [item for item, ok in zip(links, ex.map(tcp_ok, links)) if ok]
    log("tcp alive: %d" % len(alive))

    renamed = []
    orig_names = {}
    for i, (link, host, port) in enumerate(alive):
        name = "N%05d" % i
        orig_names[name] = extract.node_name(link) or name
        renamed.append((name, extract.set_node_name(link, name)))

    clash_text = extract.to_clash([link for _, link in renamed])
    proxy_lines = proxies_section(clash_text)
    kept_names = []
    for line in proxy_lines:
        m = re.search(r'\{name: "((?:[^"\\]|\\.)*)"', line)
        if m:
            kept_names.append(json.loads('"%s"' % m.group(1)))
    link_by_name = dict(renamed)
    log("clash convertible: %d" % len(kept_names))
    proxy_lines, kept_names = sanitize(proxy_lines, kept_names)
    log("mihomo valid: %d" % len(kept_names))

    procs = []
    try:
        for i in range(INSTANCES):
            mixed_port = 17890 + i
            ctrl_port = 19090 + i
            cfg = "mihomo-%d.yaml" % i
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(build_config(proxy_lines, kept_names, mixed_port, ctrl_port))
            proc = subprocess.Popen(
                ["./mihomo", "-f", cfg],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            procs.append(proc)
            wait_ready(ctrl_port, proc)
        log("mihomo instances ready: %d" % INSTANCES)

        delays = {}
        with cf.ThreadPoolExecutor(max_workers=100) as ex:
            jobs = [(19090, name) for name in kept_names]
            for name, delay in ex.map(delay_of, jobs):
                if delay > 0:
                    delays[name] = delay
        log("delay ok: %d" % len(delays))

        candidates = sorted(delays, key=lambda n: delays[n])[:SPEED_CANDIDATES]
        log("speed candidates: %d" % len(candidates))

        speeds = {}
        jobs = [
            (i, name, 17890 + i % INSTANCES, 19090 + i % INSTANCES)
            for i, name in enumerate(candidates)
        ]
        with cf.ThreadPoolExecutor(max_workers=INSTANCES) as ex:
            for name, speed in ex.map(speed_of, jobs):
                if speed >= MIN_SPEED:
                    speeds[name] = speed
        log("speed >= %.1f MB/s: %d" % (MIN_SPEED / 1000000, len(speeds)))
    finally:
        for proc in procs:
            proc.terminate()

    ranked = sorted(speeds, key=lambda n: -speeds[n])[:MAX_KEEP]
    final_links = []
    used = {}
    for name in ranked:
        label = "%s | %.1fMB/s" % (orig_names.get(name, name), speeds[name] / 1000000)
        used[label] = used.get(label, 0) + 1
        if used[label] > 1:
            label = "%s #%d" % (label, used[label])
        final_links.append(extract.set_node_name(link_by_name[name], label))

    clash_out = extract.to_clash(final_links)
    out_lines = []
    skipping = False
    for line in clash_out.splitlines():
        if line.startswith('  - {name: "AUTO"'):
            skipping = True
        if skipping:
            if "interval:" in line:
                skipping = False
            continue
        out_lines.append(line)
    with open("clash-fast.yaml", "w", encoding="utf-8") as f:
        f.write("\n".join(out_lines) + "\n")

    b64 = base64.b64encode(("\n".join(final_links) + "\n").encode()).decode()
    with open("sub-fast.txt", "w", encoding="utf-8") as f:
        f.write(b64 + "\n")

    log("final kept: %d" % len(final_links))
    for name in ranked[:10]:
        log("  %.1f MB/s  %s" % (speeds[name] / 1000000, orig_names.get(name, name)))
    return 0 if final_links else 1


if __name__ == "__main__":
    sys.exit(main())
