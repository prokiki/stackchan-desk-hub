#!/usr/bin/env python3
"""Generate and sign one-tap Apple `.shortcut` files for StackChan Hub Siri integration.

Reads `VISION_HOST`, `REST_BRIDGE_PORT`, and `STACKCHAN_SIRI_TOKEN` from `.env`,
builds binary shortcut plists, and signs them via `shortcuts sign --mode anyone`
(locally if iCloud is signed in, or via SSH to Mac mini M5 `user@192.168.1.101`).
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
OUT_DIR = BASE_DIR / "shortcuts_signed"
SIGN_SSH_HOST = os.getenv("SHORTCUTS_SIGN_SSH", "").strip()


def _tok_str(attachment: dict[str, Any]) -> dict[str, Any]:
    return {
        "Value": {
            "attachmentsByRange": {"{0, 1}": attachment},
            "string": "\ufffc",
        },
        "WFSerializationType": "WFTextTokenString",
    }


def _tok_attach(attachment: dict[str, Any]) -> dict[str, Any]:
    return {
        "Value": attachment,
        "WFSerializationType": "WFTextTokenAttachment",
    }


def _action_out(action_uuid: str, name: str) -> dict[str, Any]:
    return {
        "OutputName": name,
        "OutputUUID": action_uuid,
        "Type": "ActionOutput",
    }


def _var_ref(var_name: str) -> dict[str, Any]:
    return {
        "Type": "Variable",
        "VariableName": var_name,
    }


def _base_workflow(actions: list[dict[str, Any]], color: int, glyph: int) -> dict[str, Any]:
    return {
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowClientVersion": "2605.0.5",
        "WFWorkflowIcon": {
            "WFWorkflowIconStartColor": color,
            "WFWorkflowIconGlyphNumber": glyph,
        },
        "WFWorkflowTypes": ["NCWidget", "WatchKit"],
        "WFWorkflowImportQuestions": [],
        "WFWorkflowInputContentItemClasses": ["WFStringContentItem"],
        "WFWorkflowActions": actions,
    }


def build_scene_shortcut(url: str, *, color: int, glyph: int) -> dict[str, Any]:
    """Zero-input 1-sentence Siri shortcut: GET scene URL -> Get Text -> Speak/Show Result."""
    u_resp = str(uuid.uuid4()).upper()
    u_txt = str(uuid.uuid4()).upper()
    actions = [
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl",
            "WFWorkflowActionParameters": {
                "UUID": u_resp,
                "WFURL": url,
                "WFHTTPMethod": "GET",
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.detect.text",
            "WFWorkflowActionParameters": {
                "UUID": u_txt,
                "WFInput": _tok_attach(_action_out(u_resp, "URL 的内容")),
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.showresult",
            "WFWorkflowActionParameters": {
                "Text": _tok_str(_action_out(u_txt, "文本")),
            },
        },
    ]
    return _base_workflow(actions, color=color, glyph=glyph)


def build_chat_shortcut(siri_loop_url: str, *, color: int, glyph: int) -> dict[str, Any]:
    """Multi-turn continuous Siri conversation shortcut ('找小智').

    Turn 1: Siri asks '小智在听' -> sends POST JSON {"q": input} -> Get Text ->
    Show Result (speaks via Siri + displays text card) -> Ask '还要问什么？' for follow-up!
    Saying '好了 / 拜拜 / 没事了' returns '__DONE__' from Hub and exits cleanly.
    """
    u_ask0 = str(uuid.uuid4()).upper()
    u_resp = str(uuid.uuid4()).upper()
    u_txt = str(uuid.uuid4()).upper()
    u_ask_next = str(uuid.uuid4()).upper()
    g_loop = str(uuid.uuid4()).upper()
    g_has_q = str(uuid.uuid4()).upper()
    g_done = str(uuid.uuid4()).upper()

    actions: list[dict[str, Any]] = [
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.ask",
            "WFWorkflowActionParameters": {
                "UUID": u_ask0,
                "WFAskActionPrompt": "小智在听",
                "WFInputType": "Text",
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.setvariable",
            "WFWorkflowActionParameters": {
                "WFVariableName": "q",
                "WFInput": _tok_attach(_action_out(u_ask0, "提供的输入")),
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.repeat.count",
            "WFWorkflowActionParameters": {
                "GroupingIdentifier": g_loop,
                "WFControlFlowMode": 0,
                "WFRepeatCount": 6,
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.conditional",
            "WFWorkflowActionParameters": {
                "GroupingIdentifier": g_has_q,
                "WFControlFlowMode": 0,
                "WFCondition": 100,  # Has Any Value
                "WFInput": {
                    "Type": "Variable",
                    "Variable": _tok_attach(_var_ref("q")),
                },
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl",
            "WFWorkflowActionParameters": {
                "UUID": u_resp,
                "WFURL": siri_loop_url,
                "WFHTTPMethod": "POST",
                "WFHTTPBodyType": "JSON",
                "WFJSONValues": {
                    "Value": {
                        "WFDictionaryFieldValueItems": [
                            {
                                "WFItemType": 0,
                                "WFKey": {
                                    "Value": {"string": "q"},
                                    "WFSerializationType": "WFTextTokenString",
                                },
                                "WFValue": _tok_str(_var_ref("q")),
                            }
                        ]
                    },
                    "WFSerializationType": "WFDictionaryFieldValue",
                },
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.detect.text",
            "WFWorkflowActionParameters": {
                "UUID": u_txt,
                "WFInput": _tok_attach(_action_out(u_resp, "URL 的内容")),
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.conditional",
            "WFWorkflowActionParameters": {
                "GroupingIdentifier": g_done,
                "WFControlFlowMode": 0,
                "WFCondition": 4,  # Equals
                "WFConditionalActionString": "__DONE__",
                "WFInput": {
                    "Type": "Variable",
                    "Variable": _tok_attach(_action_out(u_txt, "文本")),
                },
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.showresult",
            "WFWorkflowActionParameters": {
                "Text": "好哒，有事随时叫我。",
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.exit",
            "WFWorkflowActionParameters": {},
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.conditional",
            "WFWorkflowActionParameters": {
                "GroupingIdentifier": g_done,
                "WFControlFlowMode": 2,
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.showresult",
            "WFWorkflowActionParameters": {
                "Text": _tok_str(_action_out(u_txt, "文本")),
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.ask",
            "WFWorkflowActionParameters": {
                "UUID": u_ask_next,
                "WFAskActionPrompt": "还要问什么？说好了退出",
                "WFInputType": "Text",
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.setvariable",
            "WFWorkflowActionParameters": {
                "WFVariableName": "q",
                "WFInput": _tok_attach(_action_out(u_ask_next, "提供的输入")),
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.conditional",
            "WFWorkflowActionParameters": {
                "GroupingIdentifier": g_has_q,
                "WFControlFlowMode": 1,  # Else
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.exit",
            "WFWorkflowActionParameters": {},
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.conditional",
            "WFWorkflowActionParameters": {
                "GroupingIdentifier": g_has_q,
                "WFControlFlowMode": 2,
            },
        },
        {
            "WFWorkflowActionIdentifier": "is.workflow.actions.repeat.count",
            "WFWorkflowActionParameters": {
                "GroupingIdentifier": g_loop,
                "WFControlFlowMode": 2,
            },
        },
    ]
    return _base_workflow(actions, color=color, glyph=glyph)


def sign_shortcut_bytes(unsigned_bytes: bytes, out_path: Path) -> None:
    """Sign shortcut bytes via local `shortcuts sign` or fallback to SSH signing host."""
    with tempfile.TemporaryDirectory() as d:
        inp = Path(d) / "in.shortcut"
        out = Path(d) / "out.shortcut"
        inp.write_bytes(unsigned_bytes)

        r = subprocess.run(
            ["shortcuts", "sign", "--mode", "anyone", "--input", str(inp), "--output", str(out)],
            capture_output=True,
            text=True,
        )
        if r.returncode == 0 and out.is_file() and out.stat().st_size > 0:
            out_path.write_bytes(out.read_bytes())
            return

    if not SIGN_SSH_HOST:
        raise RuntimeError(f"Local shortcuts sign failed and no SHORTCUTS_SIGN_SSH configured: {r.stderr}")

    remote_script = (
        "tmp=$(mktemp -d) && cat > \"$tmp/in.shortcut\" && "
        "shortcuts sign --mode anyone --input \"$tmp/in.shortcut\" --output \"$tmp/out.shortcut\" >/dev/null && "
        "cat \"$tmp/out.shortcut\" && rm -rf \"$tmp\""
    )
    rs = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", SIGN_SSH_HOST, remote_script],
        input=unsigned_bytes,
        capture_output=True,
    )
    if rs.returncode != 0 or not rs.stdout:
        raise RuntimeError(f"Remote shortcuts sign on {SIGN_SSH_HOST} failed: {rs.stderr.decode(errors='ignore')}")
    out_path.write_bytes(rs.stdout)


def main() -> None:
    load_dotenv(BASE_DIR / ".env")
    host = os.getenv("VISION_HOST", "192.168.1.100").strip()
    port = os.getenv("REST_BRIDGE_PORT", "8768").strip()
    token = os.getenv("STACKCHAN_SIRI_TOKEN", "").strip()
    tok_q = f"token={token}" if token else ""
    base = f"http://{host}:{port}"

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    specs: list[tuple[str, dict[str, Any]]] = [
        (
            "chat",
            build_chat_shortcut(
                f"{base}/api/siri?{tok_q}&loop=1&speak_on=siri" if tok_q else f"{base}/api/siri?loop=1&speak_on=siri",
                color=4282601983,  # Blue
                glyph=59771,       # Chat bubble
            ),
        ),
        (
            "cluster",
            build_scene_shortcut(
                f"{base}/api/siri/scene/cluster?{tok_q}" if tok_q else f"{base}/api/siri/scene/cluster",
                color=4292093695,  # Teal/Cyan
                glyph=59446,       # Server/CPU
            ),
        ),
        (
            "goodnight",
            build_scene_shortcut(
                f"{base}/api/siri/scene/goodnight?{tok_q}" if tok_q else f"{base}/api/siri/scene/goodnight",
                color=2071128575,  # Deep Indigo
                glyph=59819,       # Moon
            ),
        ),
        (
            "english",
            build_scene_shortcut(
                f"{base}/api/siri/scene/english?{tok_q}" if tok_q else f"{base}/api/siri/scene/english",
                color=4274264319,  # Emerald
                glyph=59722,       # Book/Language
            ),
        ),
        (
            "focus",
            build_scene_shortcut(
                f"{base}/api/siri/scene/focus?{tok_q}" if tok_q else f"{base}/api/siri/scene/focus",
                color=4271458815,  # Amber/Orange
                glyph=59655,       # Target/Bolt
            ),
        ),
    ]

    for slug, wf in specs:
        raw = plistlib.dumps(wf, fmt=plistlib.FMT_BINARY)
        out_path = OUT_DIR / f"{slug}.shortcut"
        sign_shortcut_bytes(raw, out_path)
        print(f"Signed {slug}.shortcut -> {out_path} ({out_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
