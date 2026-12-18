"""The real printers behind Cura's printer connections, one class per kind, all with the same methods:

- MoonrakerPrinter: Klipper printers set up in Cura's MoonrakerConnection plugin.
- OctoPrintPrinter: printers set up in Cura's OctoPrint Connection plugin.

Every method does network calls only (no Cura imports), so call them from a worker thread, never Cura's main thread.

status()          -> one dict in the same shape for every kind (state, file, progress, temperatures, ...)
upload(...)       -> sends G-code and optionally starts it
control(action)   -> pause / resume / cancel
follow_job()      -> what Follow print compares with the plate: the job's objects (name, footprint) and height
follow_position() -> where the print is now: {"z": mm} (Moonraker: the toolhead's Z; OctoPrint: the height of
                     the layer at its position in the file, plus that layer's number in "layer")

States are normalised to: standby, printing, paused, complete, cancelled, error, offline.
"""
import base64
import bisect
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

TIMEOUT = 8
BUSY = ("printing", "paused")


def fmt_secs(s: float) -> str:
    s = int(max(0, s or 0))
    return f"{s // 3600} h {s % 3600 // 60:02d} min"


def _multipart(fields: Dict[str, str], file_field: str, file_name: str, data: bytes):
    boundary = "----AIPrintAssistant" + os.urandom(8).hex()
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
             for k, v in fields.items()]
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{file_name}"\r\n'
                 f'Content-Type: application/octet-stream\r\n\r\n'.encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def query_path(path: str, params: Optional[Dict[str, Any]] = None) -> str:
    """'/printer/objects/query' + {"extruder": "temperature,target", "webhooks": None} -> a path with its query
    string. A value of None or "" gives a bare key (Moonraker's object queries); lists are joined with commas."""
    path = "/" + str(path or "").strip().lstrip("/")
    if not params:
        return path
    parts = []
    for key, value in params.items():
        if value is None or value == "":
            parts.append(urllib.parse.quote(str(key), safe=""))
            continue
        if isinstance(value, bool):
            value = "true" if value else "false"
        elif isinstance(value, (list, tuple)):
            value = ",".join(str(v) for v in value)
        elif isinstance(value, (dict,)):
            value = json.dumps(value)
        parts.append(urllib.parse.quote(str(key), safe="") + "=" + urllib.parse.quote(str(value), safe=",/"))
    return path + ("&" if "?" in path else "?") + "&".join(parts)


class Printer:
    kind = ""

    def __init__(self, name: str, url: str, headers: Dict[str, str]):
        self.name = name
        self.url = url.rstrip("/")
        self.headers = headers

    @property
    def host(self) -> str:
        return urllib.parse.urlparse(self.url).hostname or self.url

    def _request(self, path: str, body: Optional[bytes] = None, content_type: str = "application/json",
                 timeout: float = TIMEOUT, raw: bool = False, method: str = ""):
        headers = dict(self.headers)
        if body is not None:
            headers["Content-Type"] = content_type
        req = urllib.request.Request(self.url + path, data=body, headers=headers,
                                     method=method or ("POST" if body is not None else "GET"))
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
        if raw:
            return data
        return json.loads(data.decode("utf-8")) if data.strip() else {}

    unwrap = ""  # the key a kind wraps its JSON replies in (Moonraker: "result")

    def api(self, method: str, path: str, params: Optional[Dict[str, Any]] = None,
            body: Optional[Any] = None, timeout: float = 60) -> Dict[str, Any]:
        """Any HTTP endpoint of the printer's server: {"http_status", "result"}, {"http_status", "text"} or
        {"http_status", "error"}. JSON replies are parsed (and unwrapped); anything else (a downloaded file, a log)
        comes back as text."""
        url_path = query_path(path, params)
        data = json.dumps(body).encode("utf-8") if body is not None else (b"{}" if method != "GET" else None)
        try:
            raw = self._request(url_path, data, timeout=timeout, raw=True, method=method)
            status = 200
        except urllib.error.HTTPError as e:
            raw, status = e.read() or b"", e.code
        text = raw.decode("utf-8", "replace")
        try:
            parsed = json.loads(text) if text.strip() else {}
        except ValueError:
            return {"http_status": status, "text": text} if status < 400 else {"http_status": status, "error": text}
        # An error is an HTTP error, or a reply that is only an error (OctoPrint's /api/job has an "error" field too).
        if status >= 400 or (isinstance(parsed, dict) and parsed.get("error") and
                             set(parsed) <= {"error", "code", "message"}):
            err = parsed.get("error", parsed) if isinstance(parsed, dict) else parsed
            if isinstance(err, dict):
                err = err.get("message") or err
            return {"http_status": status, "error": err}
        if self.unwrap and isinstance(parsed, dict) and self.unwrap in parsed:
            parsed = parsed[self.unwrap]
        return {"http_status": status, "result": parsed}

    def ready_for_new_print(self, status: Dict[str, Any]) -> bool:
        return bool(status.get("reachable")) and status.get("ready", False) and status.get("state") not in BUSY

    # implemented by each kind
    def status(self) -> Dict[str, Any]:
        raise NotImplementedError

    def upload(self, file_name: str, data: bytes, start: bool) -> Dict[str, Any]:
        raise NotImplementedError

    def control(self, action: str) -> None:
        raise NotImplementedError

    def follow_job(self) -> Dict[str, Any]:
        raise NotImplementedError

    def follow_position(self) -> Dict[str, Any]:
        raise NotImplementedError


# ---- Moonraker (Klipper) ---------------------------------------------------------------------------------------------

class MoonrakerPrinter(Printer):
    kind = "moonraker"
    unwrap = "result"

    def __init__(self, name: str, url: str, api_key: str = ""):
        super().__init__(name, url, {"X-Api-Key": api_key} if api_key else {})

    def _query(self, objects: str) -> Dict[str, Any]:
        return self._request("/printer/objects/query?" + objects)["result"]["status"]

    def _metadata(self, file_name: str) -> Dict[str, Any]:
        return self._request("/server/files/metadata?filename=" + urllib.parse.quote(file_name)).get("result", {})

    def status(self) -> Dict[str, Any]:
        base = {"kind": "Klipper (Moonraker)", "host": self.host}
        try:
            st = self._query("webhooks&print_stats&display_status&virtual_sdcard"
                             "&extruder=temperature,target&heater_bed=temperature,target")
        except Exception as e:
            return dict(base, reachable=False, state="offline", error=str(e))
        ps, ds, vs = st.get("print_stats", {}), st.get("display_status", {}), st.get("virtual_sdcard", {})
        progress = ds.get("progress") or vs.get("progress") or 0
        info = ps.get("info") or {}
        klipper = st.get("webhooks", {}).get("state")
        state = ps.get("state") or "standby"
        if klipper != "ready":
            state = "error" if klipper in ("error", "shutdown") else "offline"
        out = dict(base, reachable=True, ready=klipper == "ready", firmware=f"Klipper {klipper}", state=state,
                   file=ps.get("filename") or None, progress_pct=round(progress * 100, 1),
                   layer=f'{info.get("current_layer")}/{info.get("total_layer")}' if info.get("total_layer") else None,
                   printing_for=fmt_secs(ps.get("print_duration", 0)) if ps.get("filename") else None,
                   filament_used_m=round((ps.get("filament_used") or 0) / 1000, 2),
                   nozzle_c={"now": round(st.get("extruder", {}).get("temperature", 0), 1),
                             "target": st.get("extruder", {}).get("target")},
                   bed_c={"now": round(st.get("heater_bed", {}).get("temperature", 0), 1),
                          "target": st.get("heater_bed", {}).get("target")},
                   message=ds.get("message") or ps.get("message") or None)
        if ps.get("filename"):
            # The slicer's own estimate (from the file's metadata) is far better early on than extrapolating progress.
            try:
                est = self._metadata(ps["filename"]).get("estimated_time")
            except Exception:
                est = None
            if est:
                out["slicer_estimate"] = fmt_secs(est)
            if state in BUSY:
                if est:
                    out["time_left_estimate"] = fmt_secs(est * (1 - progress))
                elif progress > 0.05:
                    d = ps.get("print_duration", 0)
                    out["time_left_estimate"] = fmt_secs(d / progress - d)
        return out

    def upload(self, file_name: str, data: bytes, start: bool) -> Dict[str, Any]:
        body, ctype = _multipart({"root": "gcodes", "print": "true" if start else "false"}, "file", file_name, data)
        result = self._request("/server/files/upload", body, ctype, timeout=180)
        return {"print_started": bool(result.get("print_started"))}

    def control(self, action: str) -> None:
        self._request(f"/printer/print/{action}", b"{}")

    def follow_job(self) -> Dict[str, Any]:
        st = self._query("print_stats=state,filename&exclude_object=objects")
        ps = st.get("print_stats", {})
        file_name = ps.get("filename") or ""
        height = None
        if file_name:
            try:
                height = self._metadata(file_name).get("object_height")
            except Exception:
                pass
        return {"state": ps.get("state"), "file": file_name, "height": height,
                "objects": (st.get("exclude_object") or {}).get("objects") or []}

    def follow_position(self) -> Dict[str, Any]:
        st = self._query("print_stats=state,filename&gcode_move=gcode_position")
        ps = st.get("print_stats", {})
        return {"state": ps.get("state"), "file": ps.get("filename") or "",
                "z": float(st["gcode_move"]["gcode_position"][2])}


# ---- OctoPrint -------------------------------------------------------------------------------------------------------

OCTOPRINT_BUSY_FLAGS = ("printing", "pausing", "cancelling", "finishing", "resuming")


class OctoPrintPrinter(Printer):
    kind = "octoprint"

    def __init__(self, name: str, url: str, api_key: str = "", basic_auth: str = ""):
        headers = {"X-Api-Key": api_key} if api_key else {}
        if basic_auth:
            headers["Authorization"] = "Basic " + base64.b64encode(basic_auth.encode()).decode()
        super().__init__(name, url, headers)
        self._job_cache: Dict[str, Any] = {}  # file path -> parsed layer offsets etc. (for Follow print)

    def _printer_state(self) -> Dict[str, Any]:
        """OctoPrint answers 409 while it isn't connected to the printer."""
        try:
            return self._request("/api/printer?exclude=sd")
        except urllib.error.HTTPError as e:
            if e.code == 409:
                return {}
            raise

    @staticmethod
    def _state(flags: Dict[str, Any], connected: bool, completion) -> str:
        if not connected:
            return "offline"
        if flags.get("error") or flags.get("closedOrError"):
            return "error"
        if flags.get("paused"):
            return "paused"
        if any(flags.get(f) for f in OCTOPRINT_BUSY_FLAGS):
            return "printing"
        if completion is not None and completion >= 100:
            return "complete"
        return "standby"

    def status(self) -> Dict[str, Any]:
        base = {"kind": "OctoPrint", "host": self.host}
        try:
            job = self._request("/api/job")
            printer = self._printer_state()
        except Exception as e:
            return dict(base, reachable=False, state="offline", error=str(e))
        flags = (printer.get("state") or {}).get("flags") or {}
        progress = job.get("progress") or {}
        completion = progress.get("completion")
        state = self._state(flags, bool(printer), completion)
        f = (job.get("job") or {}).get("file") or {}
        temps = printer.get("temperature") or {}
        tool, bed = temps.get("tool0") or {}, temps.get("bed") or {}
        out = dict(base, reachable=True, ready=bool(flags.get("ready")) and bool(printer),
                   firmware=f"OctoPrint: {job.get('state')}", state=state, file=f.get("path") or f.get("name"),
                   progress_pct=round(completion or 0, 1), layer=None,
                   printing_for=fmt_secs(progress.get("printTime")) if progress.get("printTime") else None,
                   nozzle_c={"now": tool.get("actual"), "target": tool.get("target")},
                   bed_c={"now": bed.get("actual"), "target": bed.get("target")},
                   message=job.get("error") or None)
        est = (job.get("job") or {}).get("estimatedPrintTime")
        if est:
            out["slicer_estimate"] = fmt_secs(est)
        if state in BUSY and progress.get("printTimeLeft") is not None:
            out["time_left_estimate"] = fmt_secs(progress["printTimeLeft"])
        if not printer:
            out["message"] = "OctoPrint isn't connected to the printer"
        return out

    def upload(self, file_name: str, data: bytes, start: bool) -> Dict[str, Any]:
        fields = {"select": "true", "print": "true"} if start else {}
        body, ctype = _multipart(fields, "file", file_name, data)
        result = self._request("/api/files/local", body, ctype, timeout=180)
        return {"print_started": bool(result.get("effectivePrint")) if start else False}

    def control(self, action: str) -> None:
        command = {"pause": {"command": "pause", "action": "pause"},
                   "resume": {"command": "pause", "action": "resume"},
                   "cancel": {"command": "cancel"}}[action]
        self._request("/api/job", json.dumps(command).encode())

    def _job_file(self) -> Dict[str, Any]:
        job = self._request("/api/job")
        printer = self._printer_state()
        flags = (printer.get("state") or {}).get("flags") or {}
        f = (job.get("job") or {}).get("file") or {}
        return {"state": self._state(flags, bool(printer), (job.get("progress") or {}).get("completion")),
                "file": f.get("path") or "", "origin": f.get("origin"),
                "filepos": (job.get("progress") or {}).get("filepos")}

    def follow_job(self) -> Dict[str, Any]:
        job = self._job_file()
        out = {"state": job["state"], "file": job["file"], "objects": [], "height": None}
        if not job["file"] or job["state"] not in BUSY:
            return out
        if job["origin"] != "local":
            raise RuntimeError("the print runs from the printer's SD card, which OctoPrint can't follow by layer")
        parsed = self._job_cache.get(job["file"])
        if parsed is None:
            data = self._request("/downloads/files/local/" + urllib.parse.quote(job["file"]), timeout=120, raw=True)
            parsed = parse_cura_gcode(data)
            self._job_cache = {job["file"]: parsed}
        if not parsed["layer_offsets"]:
            raise RuntimeError("the print file has no ;LAYER: markers (not sliced by Cura?)")
        return dict(out, objects=parsed["objects"], height=parsed["height"])

    def follow_position(self) -> Dict[str, Any]:
        job = self._job_file()
        parsed = self._job_cache.get(job["file"])
        out = {"state": job["state"], "file": job["file"]}
        if parsed and job["filepos"] is not None:
            # how many layers have started at this point in the file (1 = the first layer), and that layer's height
            n = max(1, bisect.bisect_right(parsed["layer_offsets"], job["filepos"]))
            out["layer"] = n
            out["z"] = parsed["layer_z"][n - 1]
        return out


# ---- reading a Cura G-code file --------------------------------------------------------------------------------------

_MOVE = re.compile(rb"^G[01]\b")
_PARAM = re.compile(rb"([XYZE])(-?\d+(?:\.\d+)?)")


def parse_cura_gcode(data: bytes) -> Dict[str, Any]:
    """From a G-code file sliced by Cura: the byte offset where each layer starts (;LAYER:n) and its height, each object's
    footprint (the X/Y extent of its extruding moves, from Cura's ;MESH:name sections) and the print's height
    (Cura's ;MAXZ: header, else the highest extruding move)."""
    offsets: List[int] = []
    layer_z: List[Optional[float]] = []
    bounds: Dict[str, List[float]] = {}
    mesh = None
    x = y = z = 0.0
    e = 0.0
    relative_e = False
    max_z = None
    header_max_z = None
    pos = 0
    for line in data.split(b"\n"):
        start = pos
        pos += len(line) + 1
        if line.startswith(b";"):
            if line.startswith(b";LAYER:"):
                offsets.append(start)
                layer_z.append(None)
            elif line.startswith(b";MESH:"):
                name = line[6:].strip().decode("utf-8", "replace")
                mesh = None if name == "NONMESH" else name
            elif line.startswith(b";MAXZ:"):
                try:
                    header_max_z = float(line[6:].strip())
                except ValueError:
                    pass
            continue
        if line.startswith(b"M83"):
            relative_e = True
        elif line.startswith(b"M82"):
            relative_e = False
        elif line.startswith(b"G92"):
            for k, v in _PARAM.findall(line.split(b";")[0]):
                if k == b"E":
                    e = float(v)
        elif _MOVE.match(line):
            nx, ny, nz, extruding = x, y, z, False
            for k, v in _PARAM.findall(line.split(b";")[0]):
                f = float(v)
                if k == b"X":
                    nx = f
                elif k == b"Y":
                    ny = f
                elif k == b"Z":
                    nz = f
                else:
                    extruding = f > 0 if relative_e else f > e
                    e = e + f if relative_e else f
            if extruding and offsets and (nx != x or ny != y):
                max_z = nz if max_z is None else max(max_z, nz)
                if layer_z[-1] is None:
                    layer_z[-1] = nz
                if mesh:
                    b = bounds.setdefault(mesh, [nx, ny, nx, ny])
                    b[0], b[1] = min(b[0], x, nx), min(b[1], y, ny)
                    b[2], b[3] = max(b[2], x, nx), max(b[3], y, ny)
            x, y, z = nx, ny, nz
    objects = [{"name": n, "polygon": [[b[0], b[1]], [b[0], b[3]], [b[2], b[3]], [b[2], b[1]]]}
               for n, b in bounds.items()]
    last = 0.0
    for i, h in enumerate(layer_z):  # a layer that extrudes nothing keeps the height below it
        last = layer_z[i] = h if h is not None else last
    return {"layer_offsets": offsets, "layer_z": layer_z, "objects": objects, "height": header_max_z or max_z}
