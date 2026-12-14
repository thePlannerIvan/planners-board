#!/usr/bin/env python3
"""Unified deep-module CLI entry for planners-board."""
import argparse
import json
import os
from pathlib import Path
import sys
import uuid

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from board_store import StoreError, commit as store_commit, ensure as store_ensure, get_page
from board_wait import wait_for_board_event
from check_svg import check_pages
from export_deck import export_deck
from intake import init_project, sync_upstream
from review_surface import open_review as review_open
from slot_ops import compile_slot as slot_compile
from template_extract import extract_template_visuals as theme_extract
from template_ops import (
    apply_theme as theme_apply,
    audit_done as theme_audit_done,
    list_themes as theme_list,
    pack_theme as theme_pack,
    verify_command as theme_verify,
)


def _add_project_args(subparser):
    subparser.add_argument("project", nargs="?", help="Project root directory")
    subparser.add_argument(
        "--root",
        "--project",
        dest="root_flag",
        help="Project root directory (alternative to positional)",
    )


def _resolve_project(args, *, required=True):
    pos = getattr(args, "project", None)
    flag = getattr(args, "root_flag", None)
    if pos and flag and Path(pos).expanduser().resolve() != Path(flag).expanduser().resolve():
        raise StoreError("invalid_project", "Pass either positional project or --root, not two different paths")
    value = pos or flag
    if required and not value:
        raise StoreError("missing_project", "Project root directory is required (pass positional project or --root)")
    return value


def _cmd_init(args):
    return init_project(
        _resolve_project(args),
        source=args.source,
        title=args.title,
        width=args.width,
        height=args.height,
        copy_confirmed=args.copy_confirmed,
        mode=args.mode,
    )


def _cmd_state(args):
    return store_commit(_resolve_project(args), {"op": "state"})


def _cmd_get(args):
    cmd = {"op": "get", "page_key": args.page_key}
    if args.revision:
        cmd["revision"] = args.revision
    return store_commit(_resolve_project(args), cmd)


def _cmd_commit(args):
    op_id = args.operation_id or ("op_" + uuid.uuid4().hex)
    cmd = {"op": "commit_working", "operation_id": op_id}
    if args.page_key:
        cmd["page_key"] = args.page_key
    if args.task_id:
        cmd["task_id"] = args.task_id
    if args.notes is not None:
        cmd["notes"] = args.notes
    if args.layout_id is not None:
        cmd["layout_id"] = args.layout_id
    return store_commit(_resolve_project(args), cmd)


def _cmd_add_page(args):
    project_dir = _resolve_project(args)
    op_id = args.operation_id or ("op_" + uuid.uuid4().hex)
    base_order = store_ensure(project_dir)["order"] if args.base_order is None else list(args.base_order)
    cmd = {
        "op": "add_page",
        "operation_id": op_id,
        "base_order": base_order,
        "page": {
            "page_key": args.page_key,
            "title": args.title or args.page_key,
            "content": args.content,
            "notes": args.notes,
            "mode": args.mode,
            "source_assets": list(args.source_assets),
            "copy_confirmed": bool(args.copy_confirmed),
        },
    }
    if args.candidate:
        cmd["candidate"] = args.candidate
    if args.before_page_key:
        cmd["before_page_key"] = args.before_page_key
    if args.layout_id:
        cmd["layout_id"] = args.layout_id
    return store_commit(project_dir, cmd)


def _cmd_delete_page(args):
    project_dir = _resolve_project(args)
    op_id = args.operation_id or ("op_" + uuid.uuid4().hex)
    base_order = store_ensure(project_dir)["order"] if args.base_order is None else list(args.base_order)
    base_rev = get_page(project_dir, args.page_key)["revision"] if args.base_revision is None else args.base_revision
    return store_commit(
        project_dir,
        {
            "op": "delete_page",
            "operation_id": op_id,
            "page_key": args.page_key,
            "base_revision": base_rev,
            "base_order": base_order,
        },
    )


def _cmd_update_copy(args):
    if not args.confirmed_by_user:
        raise StoreError("confirmation_required", "update-copy requires explicit --confirmed-by-user")
    replacements = []
    for item in args.replace:
        if "=" not in item:
            raise StoreError("invalid_command", "Each --replace must be OLD=NEW")
        old_val, new_val = item.split("=", 1)
        replacements.append({"old": old_val, "new": new_val})
    op_id = args.operation_id or ("op_" + uuid.uuid4().hex)
    cmd = {
        "op": "update_copy",
        "operation_id": op_id,
        "page_key": args.page_key,
        "confirmed_by_user": True,
    }
    if args.title is not None:
        cmd["title"] = args.title
    if args.content is not None:
        cmd["content"] = args.content
    if replacements:
        cmd["replacements"] = replacements
    if args.clear_human_edit:
        cmd["clear_human_edits"] = list(args.clear_human_edit)
    return store_commit(_resolve_project(args), cmd)


def _cmd_asset_add(args):
    root_flag = getattr(args, "root_flag", None)
    first = args.target_or_file
    second = args.file_arg
    if root_flag:
        if second is not None:
            raise StoreError("invalid_project", "Pass either positional project or --root, not both with two positional arguments")
        project_dir = root_flag
        file_path = first
    else:
        if not second:
            raise StoreError("invalid_command", "Usage: asset add <project> <file> (or --root <project> <file>)")
        project_dir = first
        file_path = second
    resolved_file = file_path
    if not file_path.startswith(("http://", "https://", "data:", "file:", "javascript:")):
        candidate = Path(file_path).expanduser()
        if not candidate.is_absolute() and candidate.exists():
            resolved_file = str(candidate.resolve())
    op_id = args.operation_id or ("op_" + uuid.uuid4().hex)
    cmd = {
        "op": "add_asset",
        "operation_id": op_id,
        "file": resolved_file,
    }
    if args.asset_id is not None:
        cmd["asset_id"] = args.asset_id
    if args.alt is not None:
        cmd["alt"] = args.alt
    if args.pages:
        cmd["pages"] = list(args.pages)
    return store_commit(project_dir, cmd)


def _cmd_asset_list(args):
    return store_commit(_resolve_project(args), {"op": "list_assets"})


def _cmd_resolve(args):
    project_dir = _resolve_project(args)
    op_id = args.operation_id or ("op_" + uuid.uuid4().hex)
    results = {}
    if args.results:
        parsed = json.loads(args.results)
        if not isinstance(parsed, dict):
            raise StoreError("invalid_result", "--results must be a JSON object")
        results.update(parsed)
    for item in args.result:
        if "=" not in item:
            raise StoreError("invalid_result", "Each --result must be page_key=revision")
        key, rev = item.split("=", 1)
        results[key.strip()] = rev.strip()
    return store_commit(
        project_dir,
        {
            "op": "resolve",
            "operation_id": op_id,
            "task_id": args.task_id,
            "results": results,
            "note": args.note,
            "audit_done": bool(args.audit_done),
        },
    )


def build_parser():
    parser = argparse.ArgumentParser(
        prog="board.py",
        description="Unified deep-module CLI for Planner's Board (N >= 1 visual canvas).",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_init = sub.add_parser("init", help="Initialize a board project (N >= 1) from source or title")
    _add_project_args(p_init)
    p_init.add_argument("--source", help="Source by-page.md, pages.json, or image folder")
    p_init.add_argument("--title", help="Quick single-page title when --source is omitted")
    p_init.add_argument("--width", type=int, default=1920, help="Canvas width in SVG pixels (default: 1920)")
    p_init.add_argument("--height", type=int, default=1080, help="Canvas height in SVG pixels (default: 1080)")
    p_init.add_argument("--copy-confirmed", action="store_true", help="Lock source copy as confirmed for Text Guard & copy_audit from round 1")
    p_init.add_argument("--mode", choices=("讲", "读"), default=None, help="Default density mode for initialized pages (讲 or 读)")
    p_init.set_defaults(handler=_cmd_init)

    p_state = sub.add_parser("state", help="Read store state, page order, and pending tasks")
    _add_project_args(p_state)
    p_state.set_defaults(handler=_cmd_state)

    p_get = sub.add_parser("get", help="Get page SVG, inline_svg, ledgers, and revision history")
    _add_project_args(p_get)
    p_get.add_argument("--page", "--page-key", dest="page_key", required=True, help="Page key (e.g. p01)")
    p_get.add_argument("--revision", help="Specific revision ID to inspect")
    p_get.set_defaults(handler=_cmd_get)

    p_commit = sub.add_parser("commit", help="Commit direct working SVG changes (slides/<page>.svg) with Text/Asset Guards")
    _add_project_args(p_commit)
    p_commit.add_argument("--page", "--page-key", dest="page_key", help="Target page key (defaults to all dirty pages)")
    p_commit.add_argument("--task-id", help="Pending feedback task ID authorizing rewrite_elements")
    p_commit.add_argument("--notes", help="Updated speaker notes")
    p_commit.add_argument("--layout-id", help="Optional layout reference key")
    p_commit.add_argument("--operation-id", help="Idempotent operation ID")
    p_commit.set_defaults(handler=_cmd_commit)

    p_add = sub.add_parser("add-page", help="Add a new page to the board")
    _add_project_args(p_add)
    p_add.add_argument("--page", "--page-key", dest="page_key", required=True, help="New unique page key")
    p_add.add_argument("--file", "--candidate", dest="candidate", help="SVG file path (defaults to slides/<page>.svg)")
    p_add.add_argument("--title", help="Page title")
    p_add.add_argument("--content", default="", help="Page copy text")
    p_add.add_argument("--notes", default="", help="Speaker notes")
    p_add.add_argument("--mode", choices=("讲", "读"), default=None, help="Slide density mode (defaults to active theme --density-default)")
    p_add.add_argument("--source-assets", nargs="*", default=[], help="Referenced source asset IDs")
    p_add.add_argument("--copy-confirmed", action="store_true", help="Lock baseline copy with Text Guard")
    p_add.add_argument("--before", "--before-page-key", dest="before_page_key", help="Insert before existing page")
    p_add.add_argument("--layout-id", help="Optional layout reference key")
    p_add.add_argument("--base-order", nargs="*", default=None, help="Expected current order")
    p_add.add_argument("--operation-id", help="Idempotent operation ID")
    p_add.set_defaults(handler=_cmd_add_page)

    p_del = sub.add_parser("delete-page", help="Delete a page from the board (cannot delete last page)")
    _add_project_args(p_del)
    p_del.add_argument("--page", "--page-key", dest="page_key", required=True, help="Page key to delete")
    p_del.add_argument("--base-revision", default=None, help="Expected current revision")
    p_del.add_argument("--base-order", nargs="*", default=None, help="Expected current order")
    p_del.add_argument("--operation-id", help="Idempotent operation ID")
    p_del.set_defaults(handler=_cmd_delete_page)

    p_uc = sub.add_parser("update-copy", help="Update confirmed baseline page copy after explicit user confirmation")
    _add_project_args(p_uc)
    p_uc.add_argument("--page", "--page-key", dest="page_key", required=True, help="Target page key (e.g. p01)")
    p_uc.add_argument("--confirmed-by-user", action="store_true", help="Required explicit user confirmation")
    p_uc.add_argument("--title", help="Updated page title")
    p_uc.add_argument("--content", help="Updated full page content")
    p_uc.add_argument("--replace", action="append", default=[], help="Exact line-first replacement OLD=NEW")
    p_uc.add_argument("--clear-human-edit", action="append", default=[], help="Element ID whose browser edit lock was explicitly superseded")
    p_uc.add_argument("--operation-id", help="Idempotent operation ID")
    p_uc.set_defaults(handler=_cmd_update_copy)

    p_sync = sub.add_parser("sync-upstream", help="Re-validate and rebind revised upstream by-page.md and fact-audit.json")
    _add_project_args(p_sync)
    p_sync.add_argument("--source", help="Optional path to revised by-page.md (defaults to bound upstream source_path)")
    p_sync.set_defaults(handler=lambda args: sync_upstream(_resolve_project(args), source=args.source))

    p_asset = sub.add_parser("asset", help="Register post-init images and inspect dimensions/aspect bounds")
    asset_sub = p_asset.add_subparsers(dest="asset_cmd", required=True)

    p_asset_add = asset_sub.add_parser("add", help="Add or replace a project source image and inspect dimensions")
    p_asset_add.add_argument("target_or_file", help="Project root directory (or image file when --root is passed)")
    p_asset_add.add_argument("file_arg", nargs="?", help="Image file path when positional project is first")
    p_asset_add.add_argument("--root", "--project", dest="root_flag", help="Project root directory (alternative to positional)")
    p_asset_add.add_argument("--id", dest="asset_id", help="Explicit asset ID (replaces existing entry if matched)")
    p_asset_add.add_argument("--alt", help="Optional alt description")
    p_asset_add.add_argument("--page", "--page-key", dest="pages", action="append", default=[], help="Bind asset ID to target page source_assets")
    p_asset_add.add_argument("--operation-id", help="Idempotent operation ID")
    p_asset_add.set_defaults(handler=_cmd_asset_add)

    p_asset_list = asset_sub.add_parser("list", help="List registered assets with pixel size and safe slice/meet bounds")
    _add_project_args(p_asset_list)
    p_asset_list.set_defaults(handler=_cmd_asset_list)

    p_res = sub.add_parser("resolve", help="Resolve a pending feedback task")
    _add_project_args(p_res)
    p_res.add_argument("--task-id", required=True, help="Pending feedback task ID")
    p_res.add_argument("--note", required=True, help="Resolution summary note")
    p_res.add_argument("--results", help="Optional JSON mapping {page_key: revision} (missing task pages default to head)")
    p_res.add_argument("--result", action="append", default=[], help="Optional page result mapping page_key=revision (missing task pages default to head)")
    p_res.add_argument("--audit-done", action="store_true", help="Explicitly clear pending Deferred Visual Audit after inspecting reskinned pages")
    p_res.add_argument("--operation-id", help="Idempotent operation ID")
    p_res.set_defaults(handler=_cmd_resolve)

    p_theme = sub.add_parser("theme", help="Manage Surface Grammar themes, extraction, verification, and reskin audit")
    theme_sub = p_theme.add_subparsers(dest="theme_cmd", required=True)

    p_theme_list = theme_sub.add_parser("list", help="List Surface Grammar themes and shared Golden Layouts")
    p_theme_list.add_argument("--library-dir", help="Override themes directory")
    p_theme_list.add_argument("--layouts-dir", help="Override shared layouts directory")
    p_theme_list.set_defaults(handler=lambda args: theme_list(library_dir=args.library_dir, layouts_dir=args.layouts_dir))

    p_theme_apply = theme_sub.add_parser("apply", help="Validate and apply a Surface Grammar theme into a project")
    _add_project_args(p_theme_apply)
    p_theme_apply.add_argument("--theme-id", dest="theme_id", required=True, help="Theme ID to apply")
    p_theme_apply.add_argument("--library-dir", help="Override themes directory")
    p_theme_apply.set_defaults(
        handler=lambda args: theme_apply(
            _resolve_project(args),
            args.theme_id,
            library_dir=args.library_dir,
        )
    )

    p_theme_extract = theme_sub.add_parser("extract", help="Extract contact_sheet.png and color/font facts from PPTX, PDF, or images")
    p_theme_extract.add_argument("source", help="Source PPTX, PDF, or image directory")
    p_theme_extract.add_argument("--project", "--root", dest="project", required=True, help="Target project directory")
    p_theme_extract.add_argument("--dpi", type=int, default=144, help="PDF/PPTX render DPI (default: 144)")
    p_theme_extract.add_argument("--max-pages", type=int, default=0, help="Optional page cap (0 = all)")
    p_theme_extract.set_defaults(
        handler=lambda args: theme_extract(
            args.source,
            args.project,
            dpi=args.dpi,
            max_pages=args.max_pages,
        )
    )

    p_theme_pack = theme_sub.add_parser("pack", help="Validate and pack a pure Surface Grammar theme into assets/themes/")
    p_theme_pack.add_argument("dir", help="Authored theme directory containing tokens.css and SPEC.md")
    p_theme_pack.add_argument("--theme-id", dest="theme_id", help="Target theme ID (defaults to --theme-name or directory name)")
    p_theme_pack.add_argument("--replace", action="store_true", help="Overwrite an existing theme")
    p_theme_pack.add_argument("--library-dir", help="Override themes directory")
    p_theme_pack.set_defaults(
        handler=lambda args: theme_pack(
            args.dir,
            theme_id=args.theme_id,
            replace=args.replace,
            library_dir=args.library_dir,
        )
    )

    p_theme_verify = theme_sub.add_parser("verify", help="Verify Surface Grammar themes, manifest hashes, and shared Golden Layouts")
    p_theme_verify.add_argument("theme_dir", nargs="?", help="Optional theme directory or theme ID (defaults to all built-in themes + shared layouts)")
    p_theme_verify.add_argument("--library-dir", help="Override themes directory")
    p_theme_verify.add_argument("--layouts-dir", help="Override shared layouts directory")
    p_theme_verify.add_argument("--no-manifest", action="store_true", help="Skip manifest.json verification (pre-pack check)")
    p_theme_verify.set_defaults(
        handler=lambda args: theme_verify(
            args.theme_dir,
            library_dir=args.library_dir,
            layouts_dir=args.layouts_dir,
            require_manifest=not args.no_manifest,
        )
    )

    p_theme_audit_done = theme_sub.add_parser("audit-done", help="Explicitly clear pending Deferred Visual Audit after reskin inspection")
    _add_project_args(p_theme_audit_done)
    p_theme_audit_done.add_argument("--note", help="Optional visual audit completion note")
    p_theme_audit_done.set_defaults(
        handler=lambda args: theme_audit_done(
            _resolve_project(args),
            note=args.note,
        )
    )

    p_slot = sub.add_parser("slot", help="Compile diagram/chart visual slots into SVG fragments or slides")
    slot_sub = p_slot.add_subparsers(dest="engine", required=True)
    for engine_name, engine_help in (
        ("diagram", "Compile anchored or ELK diagram slot"),
        ("chart", "Compile Vega-Lite chart slot"),
    ):
        p_eng = slot_sub.add_parser(engine_name, help=engine_help)
        _add_project_args(p_eng)
        p_eng.add_argument("--spec", required=True, help="Slot spec JSON path")
        p_eng.add_argument("--theme", help="Optional tokens.css path or built-in theme ID")
        p_eng.add_argument("--page", "--page-key", dest="page_key", help="Target page key in slides/<page>.svg")
        p_eng.add_argument("--mode", choices=("读", "讲"), help="Readability density mode (读=12px, 讲=14px)")
        p_eng.add_argument("--force", action="store_true", help="Override dirty-slot local modification guard")
        p_eng.add_argument("--out", help="Optional output path for standalone SVG fragment")
        p_eng.set_defaults(
            handler=lambda args, eng=engine_name: slot_compile(
                eng,
                args.spec,
                project_dir=_resolve_project(args, required=False),
                theme=args.theme,
                page_key=args.page_key,
                mode=args.mode,
                force=args.force,
                out_path=args.out,
            )
        )

    p_check = sub.add_parser("check", help="Auto-commit working SVGs, run Text/Asset Guards and layout gate, and render PNGs/overview")
    _add_project_args(p_check)
    p_check.add_argument("--pages", nargs="+", help="Optional space-separated page keys to check (defaults to all)")
    p_check.add_argument("--summary", action="store_true", help="Output compact summary JSON")
    p_check.add_argument("--task-id", help="Optional pending feedback task ID authorizing rewrite_elements")
    p_check.add_argument("--lint-only", action="store_true", help="Read-only Text/Asset Guard and layout gate check safe for parallel subagents (no commit or preview render)")
    p_check.set_defaults(
        handler=lambda args: check_pages(
            _resolve_project(args),
            pages=args.pages,
            summary=args.summary,
            task_id=args.task_id,
            lint_only=args.lint_only,
        )
    )

    p_review = sub.add_parser("review", help="Build and open Workbench HTML (or write surface for DSH sidebar)")
    _add_project_args(p_review)
    p_review.add_argument("--surface-only", action="store_true", help="Write Workbench HTML & review-surface.json without starting local host")
    p_review.add_argument("--port", type=int, default=0, help="Local host port (default: 0 = auto)")
    p_review.add_argument("--no-open", action="store_true", help="Do not open browser automatically")
    p_review.set_defaults(
        handler=lambda args: review_open(
            _resolve_project(args),
            surface_only=args.surface_only,
            port=args.port,
            open_browser=not args.no_open,
        )
    )

    p_export = sub.add_parser("export", help="Export frozen snapshot to PPTX/PDF on explicit request")
    _add_project_args(p_export)
    p_export.add_argument("--snapshot", help="Frozen snapshot.json path (freezes current state if omitted)")
    p_export.add_argument(
        "--format",
        choices=("pptx", "pdf", "both"),
        default="pptx",
        help="Output format: pptx (default), pdf (Chromium vector print), or both",
    )
    p_export.set_defaults(handler=lambda args: export_deck(_resolve_project(args), snapshot_path=args.snapshot, fmt=args.format))

    p_wait = sub.add_parser("wait", help="Mount exclusive Session Lease and wait for Workbench task/export wakeup")
    _add_project_args(p_wait)
    p_wait.add_argument("--session", help="Session ID (defaults to ANTIGRAVITY_CONVERSATION_ID or generated ID)")
    p_wait.add_argument("--token", "--bind-token", dest="bind_token", help="Optional explicit lease bind token")
    p_wait.add_argument("--timeout", type=float, default=None, help="Optional timeout in milliseconds")
    p_wait.add_argument("--poll", type=float, default=150, help="Poll interval in milliseconds (default: 150)")
    p_wait.add_argument("--ttl", type=float, default=10000, help="Lease TTL in milliseconds (default: 10000)")
    p_wait.add_argument("--runtime", help="Optional runtime identifier (antigravity/local)")
    p_wait.add_argument(
        "--after",
        action="append",
        default=[],
        help="Optional cursor filter ('now' to ignore pre-existing events, or already-seen task/snapshot ID)",
    )
    def _wait_handler(args):
        env_sid = (os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip() or None
        return wait_for_board_event(
            _resolve_project(args),
            session_id=args.session or env_sid,
            bind_token=args.bind_token,
            timeout_ms=args.timeout,
            poll_ms=args.poll,
            ttl_ms=args.ttl,
            runtime=args.runtime or ("antigravity" if env_sid else "local"),
            after=args.after or None,
        )

    p_wait.set_defaults(handler=_wait_handler)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = args.handler(args)
    except (StoreError, OSError, ValueError, json.JSONDecodeError) as error:
        result = {
            "ok": False,
            "code": getattr(error, "code", "error"),
            "error": str(error),
            **getattr(error, "details", {}),
        }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
