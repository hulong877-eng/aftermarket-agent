from shared.errors import AppError, Code


def test_http_mapping():
    assert AppError(Code.INVALID_ARGUMENT).http_status == 400
    assert AppError(Code.UNAUTHORIZED).http_status == 401
    assert AppError(Code.FORBIDDEN).http_status == 403
    assert AppError(Code.NOT_FOUND).http_status == 404
    assert AppError(Code.IDEMPOTENCY_CONFLICT).http_status == 409
    assert AppError(Code.RATE_LIMITED).http_status == 429
    assert AppError(Code.UPSTREAM_UNAVAILABLE).http_status == 503
    assert AppError(Code.TIMEOUT).http_status == 504


def test_message_defaults_to_name():
    err = AppError(Code.NOT_FOUND)
    assert err.message == "NOT_FOUND"
    assert "40401" in str(err)
