from collections.abc import Iterable as _Iterable
from collections.abc import Mapping as _Mapping
from typing import ClassVar as _ClassVar

from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from google.protobuf.internal import containers as _containers

DESCRIPTOR: _descriptor.FileDescriptor

class SearchRequest(_message.Message):
    __slots__ = ("tenant_id", "query", "top_k", "with_citation")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    QUERY_FIELD_NUMBER: _ClassVar[int]
    TOP_K_FIELD_NUMBER: _ClassVar[int]
    WITH_CITATION_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    query: str
    top_k: int
    with_citation: bool
    def __init__(self, tenant_id: str | None = ..., query: str | None = ..., top_k: int | None = ..., with_citation: bool | None = ...) -> None: ...

class Chunk(_message.Message):
    __slots__ = ("chunk_id", "document_id", "source", "content", "score")
    CHUNK_ID_FIELD_NUMBER: _ClassVar[int]
    DOCUMENT_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    CONTENT_FIELD_NUMBER: _ClassVar[int]
    SCORE_FIELD_NUMBER: _ClassVar[int]
    chunk_id: str
    document_id: str
    source: str
    content: str
    score: float
    def __init__(self, chunk_id: str | None = ..., document_id: str | None = ..., source: str | None = ..., content: str | None = ..., score: float | None = ...) -> None: ...

class SearchResponse(_message.Message):
    __slots__ = ("chunks", "trace_id")
    CHUNKS_FIELD_NUMBER: _ClassVar[int]
    TRACE_ID_FIELD_NUMBER: _ClassVar[int]
    chunks: _containers.RepeatedCompositeFieldContainer[Chunk]
    trace_id: str
    def __init__(self, chunks: _Iterable[Chunk | _Mapping] | None = ..., trace_id: str | None = ...) -> None: ...

class IngestRequest(_message.Message):
    __slots__ = ("tenant_id", "title", "source", "content", "mime_type")
    TENANT_ID_FIELD_NUMBER: _ClassVar[int]
    TITLE_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    CONTENT_FIELD_NUMBER: _ClassVar[int]
    MIME_TYPE_FIELD_NUMBER: _ClassVar[int]
    tenant_id: str
    title: str
    source: str
    content: bytes
    mime_type: str
    def __init__(self, tenant_id: str | None = ..., title: str | None = ..., source: str | None = ..., content: bytes | None = ..., mime_type: str | None = ...) -> None: ...

class IngestResponse(_message.Message):
    __slots__ = ("job_id", "status")
    JOB_ID_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    job_id: str
    status: str
    def __init__(self, job_id: str | None = ..., status: str | None = ...) -> None: ...

class HealthRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class HealthResponse(_message.Message):
    __slots__ = ("status", "version")
    STATUS_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    status: str
    version: str
    def __init__(self, status: str | None = ..., version: str | None = ...) -> None: ...
