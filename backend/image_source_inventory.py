"""Manual image-reference inventory; import and extraction perform no I/O.

CLI prints a fixed SELECT plan or extracts already-exported JSONL on stdin.
Only read_page() executes SQL, against an explicitly supplied engine. No app,
configuration, ORM, workers, network, image files or migration code is imported.
"""
from __future__ import annotations

import argparse
import hashlib
from html.parser import HTMLParser
import json
from pathlib import PurePosixPath
import re
import sys
from urllib.parse import urlsplit


_FS_FIELDS = ("main_images", "image_link", "content_images", "content_images_bed", "keyword_screenshot", "keyword_screenshot2")


SOURCES = {
    "listing_master": ("business", "listing_product_master", "id", "listing_sku_scope", {"main_image_url": "asset", "source_json": "fs_snapshot"}),
    "fs_data": ("business", "fs_data", "id", "listing_sku_scope", dict.fromkeys(_FS_FIELDS, "attachments")),
    "fs_uploads": ("business", "fs_image_uploads", "id", "listing_sku_scope", {"source_url": "asset", "imgbed_url": "asset", "file_token": "file_token"}),
    "fs_cache": ("business", "fs_image_cache", "id", "listing_image_login", {"source_url": "asset", "file_token": "file_token", "file_size": "database_blob"}),
    "additional_deliveries": ("main", "listing_artwork_additional_deliveries", "id", "additional_request_scope", {"image_urls": "assets"}),
    "additional_requests": ("main", "listing_artwork_additional_requests", "id", "additional_request_scope", {"products": "product_snapshots"}),
    "prompt_history": ("main", "prompt_gen_history", "id", "authenticated_team", {"image_path": "asset"}),
    "prompt_mega": ("main", "prompt_gen_mega_history", "id", "authenticated_team", {"image_path": "asset"}),
    "prompt_drawdev": ("main", "prompt_gen_drawdev_history", "id", "authenticated_team", {"image_path": "asset", "input_images_json": "images", "input_snapshot_json": "snapshot", "images_json": "images"}),
    "prompt_jobs": ("main", "prompt_gen_jobs", "id", "job_owner_or_admin", {"input_snapshot_json": "snapshot", "events_json": "events"}),
    "prompt_bed_map": ("main", "prompt_gen_image_bed_map", "id", "inherit_input_owners", {"local_path": "asset", "bed_url": "asset"}),
    "product_ops_sets": ("main", "product_ops_ai_image_sets", "id", "listing_menu_developer_scope", {"input_snapshot_json": "snapshot", "images_json": "images"}),
    "announcements": ("main", "announcements", "id", "announcement_published_login", {"content": "markdown"}),
    "workflows": ("main", "workflow_nodes", "id", "authenticated_active_workflow", {"content_markdown": "markdown_html"}),
    "tool_icons": ("main", "tools", "id", "tool_department_user_acl", {"icon": "icon"}),
    "dashboard_icons": ("main", "dashboards", "id", "retired_dashboard_acl", {"icon": "icon"}),
    "bookmark_icons": ("main", "user_links", "id", "owner_only", {"icon": "icon"}),
    "menu_icons": ("main", "menu_settings", "menu_key", "menu_department_user_acl", {"icon": "icon"}),
    "route_icons": ("main", "menu_route_icons", "route", "inherit_route_menu_acl", {"icon": "icon"}),
    "messages": ("main", "messages", "id", "message_published_recipients", {"content": "message_images"}),
    "avatar_identities": ("main", "users", "id", "self_or_admin_avatar_api", {}),
    "music_receipts": ("main", "jukebox_requests", "id", "jukebox_tool_acl", {"receipt": "music_receipt"}),
    "exam_questions": ("main", "exam_questions", "id", "exam_admin_or_attempt_token", {"title_image_url": "asset", "option_images": "option_images"}),
    "exam_attempts": ("main", "exam_attempts", "id", "exam_attempt_owner_token_or_grader", {"content_snapshot": "exam_snapshot"}),
    "brand_reports": ("main", "brand_records", "id", "authenticated_team_static_report", {"report_image_path": "asset"}),
    "product_catalog": ("business", "productList", "id", "consumer_menu_product_scope", {"pic_url": "asset"}),
}

UNPAGED_SOURCES = {
    "listing_offers": {"database": "business", "table": "listing", "field": "small_image_url", "reason": "primary_key_metadata_not_verified"},
    "avatars": {"reason": "URL_only_in_contact_API_and_24h_process_cache;users_has_no_avatar_column"},
    "music_live": {"reason": "QQ_Netease_search_queue_and_guest_gateway_are_upstream_data_not_Portal_tables"},
    "image_search": {"reason": "authenticated_image_id_BFF;no_Portal_result_image_table_or_persistent_cache"},
    "static_assets": {"reason": "FBA_reference_figures_logos_login_badminton_are_repository_or_generated_static_files"},
    "artwork_archives": {"reason": "private_artwork_uploads_manifests_and_archives_require_separate_controlled_file_inventory"},
}

_CONTEXT = {
    "listing_master": ("sku",), "fs_data": ("sku",), "fs_uploads": ("sku",), "fs_cache": ("sku", "cache_key", "image_md5"),
    "additional_deliveries": ("request_id", "status", "fingerprints"), "additional_requests": ("creator_uid", "designer_uid", "member_skus"),
    "prompt_history": ("uploader_id",), "prompt_mega": ("uploader_id",), "prompt_drawdev": ("uploader_id",),
    "prompt_jobs": ("requested_by_id", "job_type", "status"), "product_ops_sets": ("sku", "drawdev_history_id"),
    "announcements": ("is_active", "publish_at"), "workflows": ("is_active", "guide_type"),
    "bookmark_icons": ("user_id",), "messages": ("recipient_type", "recipient_ids", "is_active", "publish_at"),
    "avatar_identities": ("is_active",), "music_receipts": ("user_id", "song_id"),
    "exam_questions": ("paper_id",), "exam_attempts": ("user_id", "paper_id"), "brand_reports": ("user_id",),
}


def query_plan(source, *, after=None, limit=100):
    if source not in SOURCES:
        raise ValueError("source_not_pageable_or_unknown")
    database, table, key, _, fields = SOURCES[source]
    string_key = key != "id"
    after = ("" if string_key else 0) if after is None else after
    if (type(limit) is not int or not 1 <= limit <= 500
            or (string_key and (not isinstance(after, str) or len(after) > 200))
            or (not string_key and (type(after) is not int or after < 0))):
        raise ValueError("invalid_keyset_or_limit")
    columns = list(dict.fromkeys([key, *fields, *_CONTEXT.get(source, ())]))
    return {"database": database, "key": key,
            "sql": f"SELECT /*+ MAX_EXECUTION_TIME(3000) */ {', '.join(columns)} FROM {table} WHERE {key}>:after ORDER BY {key} LIMIT :limit",
            "params": {"after": after, "limit": limit}}


def read_page(engine, source, *, after=None, limit=100):
    """Caller chooses main/business read-only engine; no implicit connections."""
    from sqlalchemy import text
    plan = query_plan(source, after=after, limit=limit)
    with engine.connect() as connection:
        rows = [dict(row) for row in connection.execute(text(plan["sql"]), plan["params"]).mappings()]
    return rows, rows[-1][plan["key"]] if rows else plan["params"]["after"]


def _markdown_images(content, *, html=False):
    
    lines, fence = [], None
    for line in content.splitlines():
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if marker:
            token = marker[1]
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = None
            continue
        if fence is None and not line.startswith(("    ", "\t")):
            lines.append(line)
    content = re.sub(r"(`+).*?\1", "", "\n".join(lines))
    definitions = {" ".join(match[1].lower().split()): match[2] or match[3]
                   for match in re.finditer(r'^ {0,3}\[([^\]]+)\]:\s*(?:<([^>]+)>|(\S+))', content, re.M)}
    result = []
    for match in re.finditer(r"(?<!\\)!\[([^\]\n]*)\]", content):
        end = match.end()
        if content[end:end + 1] == "(":
            start = end + 1
            while start < len(content) and content[start].isspace():
                start += 1
            if content[start:start + 1] == "<":
                closing = content.find(">", start + 1)
                if closing != -1:
                    result.append(content[start + 1:closing])
                continue
            depth, closing = 0, start
            while closing < len(content):
                char = content[closing]
                if char == "\\":
                    closing += 2
                    continue
                if char == "(":
                    depth += 1
                elif char == ")":
                    if depth == 0:
                        break
                    depth -= 1
                elif char.isspace() and depth == 0:
                    break
                closing += 1
            if closing < len(content):
                result.append(re.sub(r"\\([()])", r"\1", content[start:closing]))
        else:
            reference = re.match(r"\[([^\]]*)\]", content[end:])
            label = reference[1] if reference and reference[1] else match[1]
            target = definitions.get(" ".join(label.lower().split()))
            if target:
                result.append(target)
    if html:
        class Images(HTMLParser):
            def handle_starttag(self, tag, attrs):
                if tag.lower() == "img":
                    result.extend(value for key, value in attrs if key.lower() == "src" and value)
        Images().feed(content)
    return result


def extract_references(source, row):
    """Pure extraction: no existence/hash/ACL verification and no downloads."""
    query_plan(source)
    database, table, key, access, fields = SOURCES[source]
    identity = row.get(key)
    if (key == "id" and (type(identity) is not int or identity <= 0)) or (key != "id" and (not isinstance(identity, str) or not identity)):
        raise ValueError("invalid_row_identity")
    references, issues = [], []
    scope = {name: row[name] for name in _CONTEXT.get(source, ()) if name in row}

    def location(field, pointer):
        return {"database": database, "table": table, "id": identity, "field": field, "path": pointer}

    def issue(field, pointer, reason):
        issues.append({**location(field, pointer), "reason": reason})

    def asset(value, field, pointer="", *, ref_type=None):
        if value is None or value == "":
            return
        if not isinstance(value, str):
            issue(field, pointer, "reference_not_string")
            return
        value = value.strip()
        item = {**location(field, pointer), "access": access, "scope": scope, "availability": "not_checked"}
        if ref_type:
            references.append({**item, "ref_type": ref_type, "source_url": value, "source_kind": "identifier"})
            return
        if value.startswith("data:image/"):
            references.append({**item, "ref_type": "inline_image", "source_url": None, "source_kind": "database_inline",
                               "encoded_length": len(value), "encoded_sha256": hashlib.sha256(value.encode()).hexdigest()})
            return
        try:
            parsed = urlsplit(value)
            if parsed.scheme in {"http", "https"} and parsed.hostname and not (parsed.username or parsed.password):
                _ = parsed.port
                references.append({**item, "ref_type": "url", "source_url": value, "source_kind": "external"})
                return
        except ValueError:
            pass
        if (value.startswith(("/static/", "/api/", "static/", "artwork_uploads/"))
                and "\\" not in value and ".." not in PurePosixPath(value).parts and not value.startswith("//")):
            references.append({**item, "ref_type": "local_reference", "source_url": value, "source_kind": "portal_local"})
        else:
            issue(field, pointer, "unsupported_reference")

    def decoded(value, field, pointer):
        for _ in range(2):
            if not isinstance(value, str) or not value.strip().startswith(("[", "{", '"')):
                return value
            try:
                value = json.loads(value)
            except ValueError:
                issue(field, pointer, "invalid_json")
                return None
        return value

    def visit(value, mode, field, pointer=""):
        if value is None or value == "":
            return
        if mode in {"asset", "file_token"}:
            asset(value, field, pointer, ref_type="feishu_file_token" if mode == "file_token" else None)
            return
        if mode == "icon":
            if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]+[/:][a-zA-Z0-9_-]+", value):
                references.append({**location(field, pointer), "ref_type": "offline_icon_token", "source_url": value,
                                   "source_kind": "repository_icon", "access": access, "scope": scope, "availability": "not_checked"})
            else:
                asset(value, field, pointer)
            return
        if mode in {"markdown", "markdown_html", "message_images"}:
            if not isinstance(value, str):
                issue(field, pointer, "text_not_string")
                return
            targets = (re.findall(r"^\s*\[img\]\s*(\S+)", value, re.M) if mode == "message_images"
                       else _markdown_images(value, html=mode == "markdown_html"))
            for index, target in enumerate(targets):
                asset(target, field, f"{pointer}/image/{index}")
            return
        if mode == "database_blob":
            references.append({**location("image_blob", pointer), "ref_type": "database_blob", "source_url": None,
                               "source_kind": "database_bytes", "access": access, "scope": scope,
                               "declared_bytes": value, "availability": "not_checked"})
            return
        value = decoded(value, field, pointer)
        if value is None:
            return
        if mode in {"assets", "images", "product_snapshots", "events"}:
            if not isinstance(value, list):
                issue(field, pointer, "expected_array")
                return
            for index, item in enumerate(value):
                path = f"{pointer}/{index}"
                if mode == "assets":
                    asset(item, field, path)
                elif not isinstance(item, dict):
                    issue(field, path, "expected_image_object")
                elif mode == "events" and item.get("type") != "image":
                    continue
                else:
                    keys = ("imageUrl",) if mode == "product_snapshots" else ("path", "bed_url", "url")
                    for name in keys:
                        asset(item.get(name), field, path + "/" + name)
            return
        if mode == "attachments":
            if isinstance(value, list):
                for index, item in enumerate(value):
                    visit(item, mode, field, f"{pointer}/{index}")
            elif isinstance(value, dict):
                matched = False
                for name in ("url", "tmp_url", "file_url", "src", "text"):
                    if value.get(name):
                        visit(value[name], mode, field, pointer + "/" + name)
                        matched = True
                if value.get("file_token"):
                    asset(value["file_token"], field, pointer + "/file_token", ref_type="feishu_file_token")
                    matched = True
                if not matched:
                    issue(field, pointer, "unknown_attachment_shape")
            elif isinstance(value, str):
                for index, target in enumerate(value.splitlines()):
                    asset(target.strip().strip(","), field, f"{pointer}/{index}")
            else:
                issue(field, pointer, "unknown_attachment_shape")
            return
        if not isinstance(value, dict):
            issue(field, pointer, "expected_object")
            return
        if mode == "fs_snapshot":
            for name in _FS_FIELDS:
                visit(value.get(name), "attachments", field, pointer + "/" + name)
        elif mode == "snapshot":
            visit(value.get("images"), "images", field, pointer + "/images")
        elif mode == "music_receipt":
            request = value.get("request") or {}
            song = request.get("song") if isinstance(request, dict) else None
            if isinstance(song, dict):
                asset(song.get("cover"), field, pointer + "/request/song/cover")
        elif mode == "option_images":
            for name, target in value.items():
                asset(target, field, pointer + "/" + str(name).replace("~", "~0").replace("/", "~1"))
        elif mode == "exam_snapshot":
            questions = value.get("questions") or {}
            if not isinstance(questions, dict):
                issue(field, pointer + "/questions", "expected_object")
            else:
                for name, question in questions.items():
                    if isinstance(question, dict):
                        path = pointer + "/questions/" + str(name)
                        asset(question.get("title_image_url"), field, path + "/title_image_url")
                        visit(question.get("option_images"), "option_images", field, path + "/option_images")

    for field, mode in fields.items():
        visit(row.get(field), mode, field)
    if source == "avatar_identities":
        references.append({**location("id", ""), "ref_type": "avatar_identity", "source_url": None,
                           "source_kind": "live_contact_api", "access": access, "scope": scope, "availability": "not_checked"})
    return {"source": source, "table": table, "id": identity, "references": references, "issues": issues}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=sorted(SOURCES), required=True)
    parser.add_argument("--after", help="id来源为非负整数；菜单/路由来源为字符串")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--jsonl-stdin", action="store_true", help="仅提取已导出的JSONL，不连接数据库")
    args = parser.parse_args(argv)
    after = args.after if SOURCES[args.source][2] != "id" else int(args.after) if args.after is not None else None
    plan = query_plan(args.source, after=after, limit=args.limit)
    if args.jsonl_stdin:
        for number, line in enumerate(sys.stdin):
            if number >= args.limit:
                raise ValueError("jsonl_row_limit_exceeded")
            print(json.dumps(extract_references(args.source, json.loads(line)), ensure_ascii=False, default=str))
    else:
        print(json.dumps(plan, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
