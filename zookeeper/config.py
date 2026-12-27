import os
import tempfile
from datetime import datetime
from io import StringIO
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import yaml
from ruamel.yaml import YAML
from ruamel.yaml.constructor import RoundTripConstructor

from channel_schedule import validate_schedule


class ConfigConstructor(RoundTripConstructor):
    def check_mapping_key(self, node, key_node, mapping, key, value):
        # Comparing only the first and last values misses A, B, A duplicates.
        if key in mapping:
            if isinstance(value, (dict, list)) or mapping[key] != value or type(mapping[key]) is not type(value):
                raise ValueError(f"Conflicting YAML key on line {key_node.start_mark.line + 1}.")
            return False
        return super().check_mapping_key(node, key_node, mapping, key, value)



def codec():
    parser = YAML()
    parser.Constructor = ConfigConstructor
    parser.preserve_quotes = True
    parser.indent(mapping=2, sequence=4, offset=2)
    parser.width = 4096
    return parser


def load(text):
    data = codec().load(text)
    if data != yaml.safe_load(text):
        raise ValueError("Conflicting duplicate keys or ambiguous YAML values. Check the file before editing.")
    if not isinstance(data, dict) or not isinstance(data.get("server"), dict) or not isinstance(data.get("channels"), list):
        raise ValueError("Expected server settings and a channels list.")
    if any(not isinstance(c, dict) for c in data["channels"]):
        raise ValueError("Expected a mapping for each channel.")
    return data


def render(data):
    out = StringIO()
    codec().dump(data, out)
    text = out.getvalue()
    if yaml.safe_load(text) != data:
        raise ValueError("Doodah would interpret some values differently. Check YAML quoting.")
    return text


def web_url(value):
    parts = urlsplit(value)
    return parts.scheme in ("http", "https") and parts.hostname and not any(c.isspace() for c in value)


def validate(data):
    server = data["server"]
    if not server.get("host") or not server.get("bind") or not 1 <= int(server["port"]) <= 65535:
        raise ValueError("Enter a bind address, host and port (1–65535).")
    if not isinstance(server.get("automatic_recovery", False), bool):
        raise ValueError("Set server.automatic_recovery to true or false without quotes.")
    seen = set()
    for c in data["channels"]:
        number = c.get("number")
        if (not isinstance(number, int) or isinstance(number, bool)
                or not 1 <= number < 10**18):
            raise ValueError("Use a positive, unquoted channel number of up to 18 digits.")
        if number in seen:
            raise ValueError(f"Channel number {number} must be positive and unique.")
        seen.add(number)
        if not isinstance(c.get("enabled", True), bool):
            raise ValueError(f"Set enabled for channel {number} to true or false without quotes.")
        if not c.get("name") or c.get("source") not in ("youtube", "ozolio", "hls") or not web_url(c.get("url", "")):
            raise ValueError(f"Check the name, source and HTTP(S) URL for channel {number}.")
        if c.get("server") and not web_url(c["server"]):
            raise ValueError("Invalid relay server URL.")
        if c.get("timezone"):
            ZoneInfo(c["timezone"])
        validate_schedule(c)
        logo = c.get("logo") or ""
        if not web_url(logo) and (urlsplit(logo).scheme or Path(logo).is_absolute() or ".." in Path(logo).parts):
            raise ValueError("Use an HTTP(S) logo or a filename under assets/logos.")


def save(path, original, text):
    validate(load(text))
    if path.is_symlink():
        raise ValueError("Open the target file directly before saving.")
    if (path.read_bytes() if path.exists() else None) != original:
        raise ValueError("File changed outside Zookeeper. Reopen it before saving.")
    if original is not None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = path.with_name(path.name + ".backup-" + stamp)
        with os.fdopen(os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(original)
            f.flush()
            os.fsync(f.fileno())
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(text.encode())
            f.flush()
            os.fsync(f.fileno())
            f.close()
            if original is not None:
                temp.chmod(path.stat().st_mode & 0o777)
                if path.is_symlink() or path.read_bytes() != original:
                    raise ValueError("File changed during save. Reopen it before saving.")
                os.replace(temp, path)
            else:
                # Publish a complete new file only if the name is still free.
                os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)
