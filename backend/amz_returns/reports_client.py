from __future__ import annotations

import asyncio
import csv
import gzip
import io
import json
import re
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import quote, urlsplit

import httpx

from .transport import (
    SpApiTransport,
    TokenInvalidator,
    TokenProvider,
)

_CHARSET = re.compile(r"charset=([^;\s]+)", re.IGNORECASE)


class ReportProcessingError(Exception):
    """Safe report lifecycle or decoding error."""


class ReportDownloadUnavailable(ReportProcessingError):
    """Transient download failure; safe to retry the read in a later tick."""


class ReportNotPrepared(ReportProcessingError):
    """The seller has not prepared the repository-only report."""


class ReportNoData(ReportProcessingError):
    """The requested report completed without downloadable data."""

    def __init__(self, report_id: str) -> None:
        self.report_id = report_id
        super().__init__("该月份没有可下载的 Amazon 报表数据")


class ReportsClient:
    def __init__(
        self,
        transport: SpApiTransport,
        http: httpx.AsyncClient,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        poll_interval_seconds: float = 2.0,
        max_polls: int = 20,
        max_document_bytes: int = 20 * 1024 * 1024,
    ) -> None:
        if max_polls < 1 or max_document_bytes < 1:
            raise ValueError("report limits must be positive")
        self._transport = transport
        self._http = http
        self._sleep = sleep
        self._poll_interval_seconds = poll_interval_seconds
        self._max_polls = max_polls
        self._max_document_bytes = max_document_bytes

    async def create_report(
        self,
        *,
        endpoint: str,
        marketplace_id: str,
        report_type: str,
        data_start_time: datetime | None = None,
        data_end_time: datetime | None = None,
        token_provider: TokenProvider,
        invalidate_token: TokenInvalidator,
    ) -> str:
        body: dict[str, Any] = {
            "reportType": report_type,
            "marketplaceIds": [marketplace_id],
        }
        if data_start_time is not None:
            body["dataStartTime"] = _iso8601_utc(data_start_time)
        if data_end_time is not None:
            body["dataEndTime"] = _iso8601_utc(data_end_time)
        response = await self._transport.request(
            "POST",
            endpoint=endpoint,
            path="/reports/2021-06-30/reports",
            token_provider=token_provider,
            invalidate_token=invalidate_token,
            operation="createReport",
            json=body,
        )
        payload = _mapping_json(response, "createReport")
        report_id = payload.get("reportId")
        if not isinstance(report_id, str) or not report_id:
            raise ReportProcessingError("createReport returned no report ID")
        return report_id

    async def wait_for_report(
        self,
        *,
        endpoint: str,
        report_id: str,
        token_provider: TokenProvider,
        invalidate_token: TokenInvalidator,
    ) -> Mapping[str, Any]:
        for poll in range(self._max_polls):
            report = await self.get_report(
                endpoint=endpoint,
                report_id=report_id,
                token_provider=token_provider,
                invalidate_token=invalidate_token,
            )
            status = report.get("processingStatus")
            if status == "DONE":
                return report
            if status == "CANCELLED":
                raise ReportNoData(report_id)
            if status == "FATAL":
                raise ReportProcessingError(f"report processing ended with {status}")
            if status not in {"IN_QUEUE", "IN_PROGRESS"}:
                raise ReportProcessingError("report returned an unknown status")
            if poll + 1 < self._max_polls:
                await self._sleep(self._poll_interval_seconds)
        raise ReportProcessingError("report processing timeout")

    async def get_report(
        self,
        *,
        endpoint: str,
        report_id: str,
        token_provider: TokenProvider,
        invalidate_token: TokenInvalidator,
    ) -> Mapping[str, Any]:
        response = await self._transport.request(
            "GET",
            endpoint=endpoint,
            path=f"/reports/2021-06-30/reports/{quote(report_id, safe='')}",
            token_provider=token_provider,
            invalidate_token=invalidate_token,
            operation="getReport",
        )
        return _mapping_json(response, "getReport")

    async def list_reports(
        self,
        *,
        endpoint: str,
        report_type: str,
        token_provider: TokenProvider,
        invalidate_token: TokenInvalidator,
    ) -> tuple[Mapping[str, Any], ...]:
        response = await self._transport.request(
            "GET",
            endpoint=endpoint,
            path="/reports/2021-06-30/reports",
            token_provider=token_provider,
            invalidate_token=invalidate_token,
            operation="getReports",
            params={
                "reportTypes": report_type,
                "processingStatuses": "DONE",
                "pageSize": 100,
            },
        )
        payload = _mapping_json(response, "getReports")
        reports = payload.get("reports")
        if not isinstance(reports, list):
            raise ReportProcessingError("getReports returned malformed reports")
        return tuple(report for report in reports if isinstance(report, Mapping))

    async def latest_completed_report(
        self,
        *,
        endpoint: str,
        report_type: str,
        token_provider: TokenProvider,
        invalidate_token: TokenInvalidator,
    ) -> Mapping[str, Any]:
        reports = await self.list_reports(
            endpoint=endpoint,
            report_type=report_type,
            token_provider=token_provider,
            invalidate_token=invalidate_token,
        )
        if not reports:
            raise ReportNotPrepared("financial holds report is not prepared")
        return max(
            reports,
            key=lambda report: str(
                report.get("processingEndTime") or report.get("createdTime") or ""
            ),
        )

    async def download_document(
        self,
        *,
        endpoint: str,
        document_id: str,
        document_format: Literal["json", "csv", "text"],
        token_provider: TokenProvider,
        invalidate_token: TokenInvalidator,
    ) -> Any:
        response = await self._transport.request(
            "GET",
            endpoint=endpoint,
            path=(f"/reports/2021-06-30/documents/{quote(document_id, safe='')}"),
            token_provider=token_provider,
            invalidate_token=invalidate_token,
            operation="getReportDocument",
        )
        metadata = _mapping_json(response, "getReportDocument")
        url = metadata.get("url")
        if not isinstance(url, str):
            raise ReportProcessingError("report document returned no download URL")
        _validate_download_url(url)
        try:
            download = await self._http.get(url)
        except (httpx.TimeoutException, httpx.NetworkError):
            raise ReportDownloadUnavailable("report document download failed") from None
        if download.status_code == 429 or download.status_code >= 500:
            raise ReportDownloadUnavailable("report document temporarily unavailable")
        if not 200 <= download.status_code < 300:
            raise ReportProcessingError("report document download failed")
        body = _bounded_body(
            download.content,
            compression=metadata.get("compressionAlgorithm"),
            limit=self._max_document_bytes,
        )
        encoding = _response_encoding(download.headers.get("Content-Type"))
        try:
            text = body.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            raise ReportProcessingError(
                "report document text decoding failed"
            ) from None
        try:
            if document_format == "text":
                return text
            if document_format == "json":
                return json.loads(text)
            try:
                dialect = csv.Sniffer().sniff(text[:4096], delimiters=",\t")
            except csv.Error:
                dialect = csv.excel
            reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), dialect=dialect)
            required = {"return-date", "order-id", "asin", "quantity", "reason", "customer-comments"}
            if not required.issubset(set(reader.fieldnames or [])):
                raise ReportProcessingError("退货报告缺少必要字段")
            return list(reader)
        except (json.JSONDecodeError, csv.Error):
            raise ReportProcessingError("report document parsing failed") from None


def _mapping_json(response: httpx.Response, operation: str) -> Mapping[str, Any]:
    try:
        payload = response.json()
    except ValueError:
        raise ReportProcessingError(f"{operation} returned malformed JSON") from None
    if not isinstance(payload, Mapping):
        raise ReportProcessingError(f"{operation} returned malformed JSON")
    return payload


def _validate_download_url(url: str) -> None:
    try:
        parsed = urlsplit(url)
        _ = parsed.port
    except ValueError:
        raise ReportProcessingError("report document URL is invalid") from None
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ReportProcessingError("report document URL must be HTTPS")


def _bounded_body(value: bytes, *, compression: Any, limit: int) -> bytes:
    if len(value) > limit:
        raise ReportProcessingError("report document exceeded size limit")
    if compression is None:
        return value
    if compression != "GZIP":
        raise ReportProcessingError("report document compression is unsupported")
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(value)) as stream:
            decoded = stream.read(limit + 1)
    except (OSError, EOFError):
        raise ReportProcessingError("report document decompression failed") from None
    if len(decoded) > limit:
        raise ReportProcessingError("report document exceeded size limit")
    return decoded


def _response_encoding(content_type: str | None) -> str:
    if content_type:
        match = _CHARSET.search(content_type)
        if match:
            encoding = match.group(1).strip("\"'")
            if encoding.lower().replace("_", "-") == "windows-31j":
                return "cp932"
            return encoding
    return "utf-8-sig"


def _iso8601_utc(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("report date/time must include a timezone")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
